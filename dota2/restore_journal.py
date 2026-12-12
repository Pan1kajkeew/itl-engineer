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
import uuid
from pathlib import Path
from typing import Callable, Mapping

JOURNAL_VERSION = 1
VALID_STATES = {
    "PREPARING", "PREPARED", "COMMITTING",
    "ROLLBACK_REQUIRED", "COMMITTED",
}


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


def _read_journal(path: Path) -> dict:
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        document = envelope["document"]
        supplied = envelope["sha256"]
        payload = json.dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    except Exception as exc:
        raise RuntimeError("Restore journal is unreadable") from exc
    if not isinstance(document, dict) or supplied != _sha256_bytes(payload):
        raise RuntimeError("Restore journal checksum validation failed")
    if document.get("version") != JOURNAL_VERSION:
        raise RuntimeError("Unsupported restore journal version")
    if document.get("state") not in VALID_STATES:
        raise RuntimeError("Unknown restore journal state")
    if not isinstance(document.get("transaction_id"), str) or not document["transaction_id"]:
        raise RuntimeError("Restore journal transaction_id is invalid")
    if not isinstance(document.get("generation_id"), str) or not document["generation_id"]:
        raise RuntimeError("Restore journal generation_id is invalid")
    if not isinstance(document.get("entries"), list):
        raise RuntimeError("Restore journal entries are invalid")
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


def recover_pending_restore(journal_path: Path | str) -> str:
    """Recover or clean an interrupted restore before any runtime file is used."""
    path = Path(journal_path)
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
    state = document["state"]
    entries = document["entries"]

    if state in {"PREPARING", "PREPARED"}:
        # No live target is changed before COMMITTING is durably recorded.
        _cleanup_entries(entries)
        result = "DISCARDED_UNCOMMITTED_RESTORE"
    elif state in {"COMMITTING", "ROLLBACK_REQUIRED"}:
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
    recover_pending_restore(journal)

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
