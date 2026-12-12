"""Crash-recoverable multi-file runtime-state restore transactions.

The canonical SQLite database remains the only writable application database.
This module uses adjacent staging/backup files and a checksummed durable journal;
it does not create a second SQLite store.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import uuid
from pathlib import Path
from typing import Callable, Mapping

JOURNAL_VERSION = 1
VALID_STATES = {
    "PREPARING", "PREPARED", "COMMITTING",
    "ROLLBACK_REQUIRED", "COMMITTED",
}


def _reject_symlink_components(path: Path | str, *, label: str = "restore path") -> None:
    """Reject symlinks in every existing component, including the leaf.

    This closes pre-existing symlink redirection for restore targets, journals,
    staging files and backups. It does not eliminate hostile concurrent path
    replacement; production callers must also protect runtime directories with
    filesystem permissions and quiesce competing writers.
    """
    absolute = Path(os.path.abspath(os.fspath(path)))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            # Descendants cannot exist below a missing component.
            break
        if stat.S_ISLNK(mode):
            raise RuntimeError(f"Symlink component is not permitted in {label}: {current}")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_directory(directory: Path) -> None:
    """Persist directory-entry changes where the platform supports it."""
    if os.name != "posix":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(str(directory), flags)
    except OSError as exc:
        import errno
        unsupported = {
            errno.EINVAL,
            getattr(errno, "ENOTSUP", errno.EINVAL),
            getattr(errno, "EACCES", errno.EACCES) if os.name != "posix" else errno.EINVAL,
        }
        if exc.errno not in unsupported:
            raise
        return
    try:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            # Ignore only explicit "not supported" errors; surface I/O failures.
            import errno
            unsupported = {
                errno.EINVAL,
                getattr(errno, "ENOTSUP", errno.EINVAL),
                getattr(errno, "EBADF", errno.EBADF),
            }
            if exc.errno not in unsupported:
                raise
    finally:
        os.close(descriptor)


def _durable_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    with destination.open("rb") as handle:
        os.fsync(handle.fileno())
    _fsync_directory(destination.parent)


def _write_journal(path: Path, document: dict) -> None:
    payload = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    envelope = json.dumps(
        {"document": document, "sha256": _sha256_bytes(payload)},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    temporary = path.with_name(path.name + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    with temporary.open("wb") as handle:
        handle.write(envelope)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    _fsync_directory(path.parent)


def _journal_json_object(pairs):
    """Reject duplicate keys so journal bytes have one unambiguous meaning."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate restore journal key: {key!r}")
        result[key] = value
    return result


def _validate_journal_document(document: dict) -> None:
    required = {
        "version", "transaction_id", "generation_id", "state",
        "database", "entries",
    }
    if set(document) != required:
        raise RuntimeError("Restore journal document fields are invalid")
    if (
        isinstance(document["version"], bool)
        or not isinstance(document["version"], int)
        or document["version"] != JOURNAL_VERSION
    ):
        raise RuntimeError("Unsupported restore journal version")
    if not isinstance(document["state"], str) or document["state"] not in VALID_STATES:
        raise RuntimeError("Unknown restore journal state")
    transaction_id = document["transaction_id"]
    generation_id = document["generation_id"]
    if (
        not isinstance(transaction_id, str)
        or len(transaction_id) != 32
        or any(char not in "0123456789abcdef" for char in transaction_id)
    ):
        raise RuntimeError("Restore journal transaction_id is invalid")
    if not isinstance(generation_id, str) or not generation_id.strip():
        raise RuntimeError("Restore journal generation_id is invalid")
    database = document["database"]
    if database is not None and (not isinstance(database, str) or not database):
        raise RuntimeError("Restore journal database path is invalid")
    entries = document["entries"]
    if not isinstance(entries, list) or not entries:
        raise RuntimeError("Restore journal entries are invalid")

    seen_targets = set()
    database_entries = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {
            "name", "role", "action", "target", "staged", "backup",
            "existed", "old_sha256", "new_sha256", "status",
        }:
            raise RuntimeError("Restore journal participant fields are invalid")
        name, role, action = entry["name"], entry["role"], entry["action"]
        target_text = entry["target"]
        if not isinstance(name, str) or not name:
            raise RuntimeError("Restore journal participant name is invalid")
        if not isinstance(role, str) or role not in {"database", "runtime_file", "sqlite_sidecar"}:
            raise RuntimeError("Restore journal participant role is invalid")
        if not isinstance(action, str) or action not in {"replace", "remove"}:
            raise RuntimeError("Restore journal participant action is invalid")
        if (role == "sqlite_sidecar") != (action == "remove"):
            raise RuntimeError("Restore journal sidecar action is invalid")
        if role == "database" and action != "replace":
            raise RuntimeError("Restore journal database action is invalid")
        if role == "runtime_file" and action != "replace":
            raise RuntimeError("Restore journal runtime action is invalid")
        if not isinstance(target_text, str) or not target_text:
            raise RuntimeError("Restore journal target path is invalid")
        target = Path(target_text)
        target_key = os.path.normcase(os.path.abspath(target_text))
        if target_key in seen_targets:
            raise RuntimeError("Restore journal contains duplicate target paths")
        seen_targets.add(target_key)

        existed = entry["existed"]
        if not isinstance(existed, bool):
            raise RuntimeError("Restore journal existed flag is invalid")
        status = entry["status"]
        if not isinstance(status, str) or status not in {
            "PENDING", "STAGED", "BACKED_UP", "READY", "REMOVED",
            "INSTALLED", "ROLLED_BACK",
        }:
            raise RuntimeError("Restore journal participant status is invalid")

        staged_text, backup_text = entry["staged"], entry["backup"]
        if action == "replace":
            expected_stage = target.with_name(
                target.name + f".restore.{transaction_id}.stage"
            )
            if not isinstance(staged_text, str) or Path(staged_text) != expected_stage:
                raise RuntimeError("Restore journal staging path is invalid")
            new_hash = entry["new_sha256"]
            if not isinstance(new_hash, str) or len(new_hash) != 64 or any(
                char not in "0123456789abcdef" for char in new_hash
            ):
                raise RuntimeError("Restore journal new SHA-256 is invalid")
        elif staged_text is not None or entry["new_sha256"] is not None:
            raise RuntimeError("Restore journal removal participant metadata is invalid")
        if existed:
            expected_backup = target.with_name(
                target.name + f".restore.{transaction_id}.backup"
            )
            if not isinstance(backup_text, str) or Path(backup_text) != expected_backup:
                raise RuntimeError("Restore journal backup path is invalid")
            old_hash = entry["old_sha256"]
            if not isinstance(old_hash, str) or len(old_hash) != 64 or any(
                char not in "0123456789abcdef" for char in old_hash
            ):
                raise RuntimeError("Restore journal old SHA-256 is invalid")
        elif backup_text is not None or entry["old_sha256"] is not None:
            raise RuntimeError("Restore journal unexpected backup metadata")
        if role == "database":
            database_entries.append(target_text)

    if len(database_entries) > 1:
        raise RuntimeError("Restore journal contains multiple database participants")
    if database is None and database_entries:
        raise RuntimeError("Restore journal database participant is undeclared")
    if database is not None and database_entries != [database]:
        raise RuntimeError("Restore journal database participant does not match declaration")
    if database is not None:
        expected_sidecars = {database + "-wal", database + "-shm"}
        actual_sidecars = {
            entry["target"] for entry in entries if entry["role"] == "sqlite_sidecar"
        }
        if actual_sidecars != expected_sidecars:
            raise RuntimeError("Restore journal SQLite sidecar participants are incomplete")

    state = document["state"]
    for entry in entries:
        status = entry["status"]
        if entry["action"] == "replace" and status == "REMOVED":
            raise RuntimeError("Restore journal replacement participant has removal status")
        if entry["action"] == "remove" and status in {"STAGED", "INSTALLED"}:
            raise RuntimeError("Restore journal removal participant has replacement status")
        if state == "PREPARING" and status in {"INSTALLED", "REMOVED", "ROLLED_BACK"}:
            raise RuntimeError("PREPARING journal contains a live-install progress status")
        if state == "PREPARED" and status != "READY":
            raise RuntimeError("PREPARED journal contains an incomplete participant")
        if state == "COMMITTING" and status not in {"READY", "INSTALLED", "REMOVED"}:
            raise RuntimeError("COMMITTING journal contains an invalid participant status")
        if state == "ROLLBACK_REQUIRED" and status not in {
            "READY", "INSTALLED", "REMOVED", "ROLLED_BACK",
        }:
            raise RuntimeError("ROLLBACK_REQUIRED journal contains an invalid participant status")
        if state == "COMMITTED":
            expected_status = "INSTALLED" if entry["action"] == "replace" else "REMOVED"
            if status != expected_status:
                raise RuntimeError("COMMITTED journal contains an incomplete participant")


def _read_journal(path: Path) -> dict:
    try:
        envelope = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_journal_json_object,
        )
        if not isinstance(envelope, dict) or set(envelope) != {"document", "sha256"}:
            raise ValueError("Invalid journal envelope")
        document = envelope["document"]
        supplied = envelope["sha256"]
        payload = json.dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    except Exception as exc:
        raise RuntimeError("Restore journal is unreadable") from exc
    if not isinstance(document, dict) or not isinstance(supplied, str) or supplied != _sha256_bytes(payload):
        raise RuntimeError("Restore journal checksum validation failed")
    _validate_journal_document(document)
    return document


def _entry_paths(entry: dict) -> tuple[Path, Path | None, Path | None]:
    target = Path(entry["target"])
    staged = Path(entry["staged"]) if entry.get("staged") else None
    backup = Path(entry["backup"]) if entry.get("backup") else None
    return target, staged, backup


def _cleanup_entries(entries: list[dict]) -> None:
    parents = set()
    for entry in entries:
        target, staged, backup = _entry_paths(entry)
        parents.add(target.parent)
        for candidate in (staged, backup):
            if candidate is not None:
                candidate.unlink(missing_ok=True)
                parents.add(candidate.parent)
    for parent in parents:
        _fsync_directory(parent)


def _rollback_entries(entries: list[dict], journal_path: Path, document: dict) -> None:
    """Idempotently restore the previous generation using durable backups."""
    # Restore the previous database before reattaching its WAL/SHM sidecars.
    ordered = (
        [e for e in entries if e["role"] == "database"]
        + [e for e in entries if e["role"] == "runtime_file"]
        + [e for e in entries if e["role"] == "sqlite_sidecar"]
    )
    for entry in ordered:
        target, staged, backup = _entry_paths(entry)
        existed = bool(entry["existed"])
        old_hash = entry.get("old_sha256")
        new_hash = entry.get("new_sha256")
        target.parent.mkdir(parents=True, exist_ok=True)

        if existed:
            if backup is not None and backup.is_file():
                if _sha256_file(backup) != old_hash:
                    raise RuntimeError(
                        f"Restore backup checksum mismatch: {backup.name}"
                    )
                os.replace(backup, target)
                _fsync_directory(target.parent)
            elif target.is_file() and _sha256_file(target) == old_hash:
                # A previous recovery attempt may already have restored it.
                pass
            else:
                raise RuntimeError(
                    f"Cannot prove previous runtime file is recoverable: {target.name}"
                )
        elif target.exists():
            if new_hash is None or not target.is_file():
                raise RuntimeError(
                    f"Unexpected file blocks restore rollback: {target.name}"
                )
            if _sha256_file(target) != new_hash:
                raise RuntimeError(
                    f"Unexpected content blocks restore rollback: {target.name}"
                )
            target.unlink()
            _fsync_directory(target.parent)

        entry["status"] = "ROLLED_BACK"
        _write_journal(journal_path, document)

    _cleanup_entries(entries)


def recover_pending_restore(
    journal_path: Path | str,
    *,
    allowed_targets: set[Path | str] | None = None,
) -> str:
    """Recover an interrupted restore, optionally restricting its target set.

    Production callers must provide the destinations permitted by the active
    runtime configuration. The journal checksum detects accidental corruption;
    it is not an authentication mechanism, so journal paths are not trusted
    merely because their envelope checksum is valid.
    """
    path = Path(journal_path)
    _reject_symlink_components(path, label="restore journal path")
    if not path.exists():
        # A crash while writing the atomic journal temp cannot have changed
        # any target because the PREPARING journal is the first transaction step.
        # The runtime directory may not exist on a first run.
        try:
            path.with_name(path.name + ".tmp").unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        return "NO_PENDING_RESTORE"

    document = _read_journal(path)
    # Validate all mutation paths before cleanup or rollback starts.
    for entry in document["entries"]:
        target, staged, backup = _entry_paths(entry)
        _reject_symlink_components(target, label="restore target")
        if staged is not None:
            _reject_symlink_components(staged, label="restore staging path")
        if backup is not None:
            _reject_symlink_components(backup, label="restore backup path")
    if allowed_targets is not None:
        permitted = {
            os.path.normcase(os.path.abspath(os.fspath(target)))
            for target in allowed_targets
        }
        unexpected = sorted({
            os.path.normcase(os.path.abspath(entry["target"]))
            for entry in document["entries"]
        } - permitted)
        if unexpected:
            raise RuntimeError(
                "Restore journal contains target outside the trusted destination set"
            )
    state = document["state"]
    entries = document["entries"]

    if state in {"PREPARING", "PREPARED"}:
        # No live target is changed before COMMITTING is durably recorded.
        _cleanup_entries(entries)
        result = "DISCARDED_UNCOMMITTED_RESTORE"
    elif state in {"COMMITTING", "ROLLBACK_REQUIRED"}:
        # Persist the rollback phase before changing any target. If recovery
        # itself crashes, the next process must accept per-entry ROLLED_BACK
        # progress and continue idempotently rather than treating it as a
        # malformed COMMITTING transaction.
        if state == "COMMITTING":
            document["state"] = "ROLLBACK_REQUIRED"
            _write_journal(path, document)
        _rollback_entries(entries, path, document)
        result = "ROLLED_BACK_INTERRUPTED_RESTORE"
    elif state == "COMMITTED":
        # The new generation was verified before COMMITTED was fsynced.
        _cleanup_entries(entries)
        result = "FINALIZED_COMMITTED_RESTORE"
    else:  # Defensive even though _read_journal validates state.
        raise RuntimeError("Unsupported restore journal state")

    path.unlink(missing_ok=True)
    path.with_name(path.name + ".tmp").unlink(missing_ok=True)
    _fsync_directory(path.parent)
    return result


def atomic_restore_files(
    restored_files: Mapping[str, bytes],
    destinations: Mapping[str, Path | str],
    *,
    database_name: str = "dota2.sqlite3",
    journal_path: Path | str | None = None,
    generation_id: str | None = None,
    post_install_validator: Callable[[], None] | None = None,
) -> str:
    """Install files as one crash-recoverable generation.

    When database_name is provided, callers must quiesce SQLite users. The
    database WAL/SHM are transaction participants and are backed up/removed
    before installing the replacement database. Set database_name=None for
    independent non-SQLite artifact generations; no database or sidecars are
    touched in that mode.
    """
    if not restored_files:
        raise RuntimeError("Restore transaction requires at least one file")
    missing_destinations = set(restored_files) - set(destinations)
    if missing_destinations:
        raise RuntimeError(
            "Restore transaction has no destination for: "
            + ", ".join(sorted(missing_destinations))
        )
    if database_name is not None and (
        database_name not in destinations or database_name not in restored_files
    ):
        raise RuntimeError("Restore transaction requires the canonical SQLite member")

    database_target = Path(destinations[database_name]) if database_name is not None else None
    if journal_path is not None:
        journal = Path(journal_path)
    elif database_target is not None:
        journal = database_target.with_name(database_target.name + ".restore-journal.json")
    else:
        first_target = Path(destinations[next(iter(restored_files))])
        journal = first_target.with_name(".dota2ty-file-restore-journal.json")
    # Reject aliases before creating directories, staging files, or reading
    # existing targets. Two archive members must never share one live path.
    def _normalized_target(value: Path | str) -> str:
        return os.path.normcase(os.path.abspath(os.fspath(value)))

    _reject_symlink_components(journal, label="restore journal path")
    for name in restored_files:
        _reject_symlink_components(destinations[name], label=f"restore destination {name!r}")
    destination_keys = {
        name: _normalized_target(destinations[name]) for name in restored_files
    }
    if len(set(destination_keys.values())) != len(destination_keys):
        raise RuntimeError("Restore destinations must be unique")

    allowed_targets = {Path(value) for value in destinations.values()}
    sidecar_targets: set[Path] = set()
    if database_target is not None:
        sidecar_targets = {
            Path(str(database_target) + "-wal"),
            Path(str(database_target) + "-shm"),
        }
        sidecar_keys = {_normalized_target(value) for value in sidecar_targets}
        if sidecar_keys & set(destination_keys.values()):
            raise RuntimeError("Restore destination collides with a SQLite sidecar")
        allowed_targets.update(sidecar_targets)

    journal_key = _normalized_target(journal)
    if journal_key in set(destination_keys.values()) | {
        _normalized_target(value) for value in sidecar_targets
    }:
        raise RuntimeError("Restore journal path collides with a runtime destination")

    recover_pending_restore(journal, allowed_targets=allowed_targets)

    transaction_id = uuid.uuid4().hex
    generation_id = uuid.uuid4().hex if generation_id is None else generation_id
    if not isinstance(generation_id, str) or not generation_id.strip():
        raise RuntimeError("Restore generation_id must be a non-empty string")
    entries: list[dict] = []

    for name, payload in restored_files.items():
        target = Path(destinations[name])
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(
            target.name + f".restore.{transaction_id}.stage"
        )
        backup = target.with_name(
            target.name + f".restore.{transaction_id}.backup"
        )
        existed = target.is_file()
        entries.append({
            "name": name,
            "role": "database" if name == database_name else "runtime_file",
            "action": "replace",
            "target": str(target),
            "staged": str(staged),
            "backup": str(backup) if existed else None,
            "existed": existed,
            "old_sha256": _sha256_file(target) if existed else None,
            "new_sha256": _sha256_bytes(payload),
            "status": "PENDING",
        })

    # The old WAL/SHM belong to the previous DB generation and must never be
    # replayed against the replacement database.
    if database_target is not None:
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(database_target) + suffix)
            existed = sidecar.is_file()
            backup = sidecar.with_name(
                sidecar.name + f".restore.{transaction_id}.backup"
            )
            entries.append({
                "name": sidecar.name,
                "role": "sqlite_sidecar",
                "action": "remove",
                "target": str(sidecar),
                "staged": None,
                "backup": str(backup) if existed else None,
                "existed": existed,
                "old_sha256": _sha256_file(sidecar) if existed else None,
                "new_sha256": None,
                "status": "PENDING",
            })

    document = {
        "version": JOURNAL_VERSION,
        "transaction_id": transaction_id,
        "generation_id": generation_id,
        "state": "PREPARING",
        "database": str(database_target) if database_target is not None else None,
        "entries": entries,
    }
    _write_journal(journal, document)

    try:
        # Stage every new file and durably copy every old participant before
        # the journal advances to PREPARED.
        for entry in entries:
            target, staged, backup = _entry_paths(entry)
            if entry["action"] == "replace":
                payload = restored_files[entry["name"]]
                with staged.open("wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                _fsync_directory(staged.parent)
                entry["status"] = "STAGED"
                _write_journal(journal, document)
            if entry["existed"]:
                if backup is None:
                    raise RuntimeError("Restore journal omitted an expected backup path")
                _durable_copy(target, backup)
                entry["status"] = "BACKED_UP"
                _write_journal(journal, document)
            else:
                entry["status"] = "READY"
                _write_journal(journal, document)
            entry["status"] = "READY"
            _write_journal(journal, document)

        document["state"] = "PREPARED"
        _write_journal(journal, document)
        document["state"] = "COMMITTING"
        _write_journal(journal, document)

        # Remove old sidecars first, install all ordinary files next, and
        # install SQLite last so no new DB is exposed before its companions.
        ordered = (
            [e for e in entries if e["role"] == "sqlite_sidecar"]
            + [e for e in entries if e["role"] == "runtime_file"]
            + [e for e in entries if e["role"] == "database"]
        )
        for entry in ordered:
            target, staged, _backup = _entry_paths(entry)
            if entry["action"] == "remove":
                target.unlink(missing_ok=True)
                entry["status"] = "REMOVED"
            else:
                os.replace(staged, target)
                entry["status"] = "INSTALLED"
            _fsync_directory(target.parent)
            _write_journal(journal, document)

        for entry in entries:
            target, _staged, _backup = _entry_paths(entry)
            if entry["action"] == "replace":
                if not target.is_file() or _sha256_file(target) != entry["new_sha256"]:
                    raise RuntimeError(
                        f"Restored runtime file failed post-install hash: {target.name}"
                    )
            elif target.exists():
                raise RuntimeError(
                    f"SQLite sidecar remained after restore: {target.name}"
                )

        # The caller's semantic verification runs while durable backups still
        # exist and before COMMITTED becomes irreversible.
        if post_install_validator is not None:
            post_install_validator()

        document["state"] = "COMMITTED"
        _write_journal(journal, document)
        _cleanup_entries(entries)
        journal.unlink(missing_ok=True)
        journal.with_name(journal.name + ".tmp").unlink(missing_ok=True)
        _fsync_directory(journal.parent)
        return generation_id
    except Exception:
        # Before COMMITTING, no live target has changed: discard incomplete
        # staging/backups. After COMMITTING, preserve backups and roll back.
        # Once COMMITTED is durable, cleanup is forward-only and must never
        # turn into rollback even if deleting a backup fails.
        if document["state"] in {"PREPARING", "PREPARED"}:
            recover_pending_restore(journal)
        elif document["state"] == "COMMITTED":
            raise
        else:
            try:
                document["state"] = "ROLLBACK_REQUIRED"
                _write_journal(journal, document)
            except Exception:
                pass
            recover_pending_restore(journal)
        raise
