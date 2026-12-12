from __future__ import annotations

import base64
import gzip
import io
import json
import os
import shutil
import stat
import tempfile
import time
import unicodedata
import uuid
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .checkpoints import due_game_checkpoints, pre_match_checkpoint
from .collector import SnapshotCollector
from .fixtures import read_fixtures
from .live import tracked_live_games
from .live_engine import assess_live_game
from .providers.opendota import fetch_live
from .quality import parse_time
from .store import SCHEMA_VERSION, Store
from .checkpoint_manifest import (
    MANIFEST_MEMBER, build_checkpoint_manifest, validate_checkpoint_manifest,
)
from .restore_journal import (
    atomic_restore_files as _journal_atomic_restore_files,
    recover_pending_restore,
)
from .forecast_audit import audit_map_forecast
from .historical_calibration import (
    HISTORY_FILENAME, MODEL_FILENAME, REPORT_FILENAME,
)
from .series_model import (
    HISTORY_FILENAME as SERIES_PLAYER_HISTORY_FILENAME,
    MODEL_FILENAME as SERIES_MODEL_FILENAME,
    REPORT_FILENAME as SERIES_REPORT_FILENAME,
)
from .access import authorized_chat_ids, admin_chat_ids as authorized_admin_chat_ids
from .telegram_bot import (
    BOT_TOKEN,
    _handle_callback,
    _handle_message,
    send_document,
    send_message,
    telegram_call,
    telegram_http_error_info,
    telegram_error_is_retryable,
)

REPOSITORY = os.getenv("GITHUB_REPOSITORY", "").strip()
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
STATE_KEY = os.getenv("DOTA2_STATE_KEY", "").strip()
STATE_ARTIFACT_NAME = "dota2-runtime-state"
RUNTIME_STATE_MAGIC = b"DOTA2TY-RUNTIME-STATE-V2\x00"
STATE_ARTIFACT_PATH = Path("data/runtime-state.enc")
RUNTIME_DIR = Path(os.getenv("DATA_DIR", "data/runtime"))
DB_PATH = RUNTIME_DIR / "dota2.sqlite3"
FIXTURES_PATH = Path(os.getenv("FIXTURES_PATH", str(RUNTIME_DIR / "fixtures.json")))
LATEST_PATH = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "latest.json"
HISTORY_PATH = RUNTIME_DIR / HISTORY_FILENAME
CALIBRATION_MODEL_PATH = RUNTIME_DIR / MODEL_FILENAME
CALIBRATION_REPORT_PATH = RUNTIME_DIR / REPORT_FILENAME
SERIES_PLAYER_HISTORY_PATH = RUNTIME_DIR / SERIES_PLAYER_HISTORY_FILENAME
SERIES_MODEL_PATH = RUNTIME_DIR / SERIES_MODEL_FILENAME
SERIES_REPORT_PATH = RUNTIME_DIR / SERIES_REPORT_FILENAME


def _runtime_restore_destinations() -> dict[str, Path]:
    """Return the only runtime paths permitted in a production restore journal."""
    return {
        "dota2.sqlite3": DB_PATH,
        "fixtures.json": FIXTURES_PATH,
        "latest.json": LATEST_PATH,
        HISTORY_FILENAME: HISTORY_PATH,
        MODEL_FILENAME: CALIBRATION_MODEL_PATH,
        REPORT_FILENAME: CALIBRATION_REPORT_PATH,
        SERIES_PLAYER_HISTORY_FILENAME: SERIES_PLAYER_HISTORY_PATH,
        SERIES_MODEL_FILENAME: SERIES_MODEL_PATH,
        SERIES_REPORT_FILENAME: SERIES_REPORT_PATH,
    }


class _GitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Do not forward GitHub credentials to the external artifact blob host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None

        source_host = urllib.parse.urlsplit(req.full_url).hostname
        target_host = urllib.parse.urlsplit(newurl).hostname
        if source_host != target_host:
            # GitHub's artifact API redirects to a short-lived signed blob URL.
            # That URL authenticates itself; forwarding the GitHub bearer token
            # can cause the blob service to reject the request with HTTP 401.
            sensitive_headers = {
                "authorization",
                "x-github-api-version",
                "accept",
            }
            for header_name in list(redirected.headers):
                if header_name.lower() in sensitive_headers:
                    redirected.remove_header(header_name)
            for header_name in list(redirected.unredirected_hdrs):
                if header_name.lower() in sensitive_headers:
                    redirected.remove_header(header_name)
        return redirected


_GITHUB_OPENER = urllib.request.build_opener(_GitHubRedirectHandler())


def _runtime_state_key_bytes() -> bytes:
    """Derive a domain-separated AES-256-GCM key from the existing Fernet secret."""
    if not STATE_KEY:
        raise RuntimeError("DOTA2_STATE_KEY is not configured")
    encoded = STATE_KEY.encode("ascii")
    # Validate the existing secret and retain compatibility with legacy artifacts.
    Fernet(encoded)
    raw_key = base64.urlsafe_b64decode(encoded)
    if len(raw_key) != 32:
        raise RuntimeError("DOTA2_STATE_KEY must decode to exactly 32 bytes")
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=RUNTIME_STATE_MAGIC,
        info=b"dota2ty-runtime-state-aesgcm-v2",
    ).derive(raw_key)


def _encrypt_runtime_state(payload: bytes) -> bytes:
    """Create an authenticated, versioned AES-256-GCM runtime-state artifact."""
    nonce = os.urandom(12)
    ciphertext = AESGCM(_runtime_state_key_bytes()).encrypt(
        nonce, payload, RUNTIME_STATE_MAGIC
    )
    return RUNTIME_STATE_MAGIC + nonce + ciphertext


def _decrypt_runtime_state(token: bytes) -> bytes:
    """Read AES-GCM v2 artifacts and legacy Fernet artifacts without format guessing."""
    if token.startswith(RUNTIME_STATE_MAGIC):
        offset = len(RUNTIME_STATE_MAGIC)
        if len(token) < offset + 12 + 16:
            raise RuntimeError("Encrypted runtime-state v2 artifact is truncated")
        nonce = token[offset:offset + 12]
        ciphertext = token[offset + 12:]
        return AESGCM(_runtime_state_key_bytes()).decrypt(
            nonce, ciphertext, RUNTIME_STATE_MAGIC
        )
    # Unknown version headers fail Fernet authentication; do not silently downgrade.
    return Fernet(STATE_KEY.encode("ascii")).decrypt(token)


def _github_request(url: str, accept: str = "application/vnd.github+json"):
    if not GITHUB_TOKEN:
        raise RuntimeError("GITHUB_TOKEN is required to restore Actions state")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ITL-Dota2-GitHub-Scheduler/1.0",
        },
    )
    last_error = None
    for attempt in range(3):
        try:
            with _GITHUB_OPENER.open(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code < 500 or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_error = exc
            if attempt == 2:
                raise
        time.sleep(1.0 * (attempt + 1))
    raise RuntimeError("GitHub request failed after transient retries") from last_error


def _validated_zip_infos(
    archive: zipfile.ZipFile,
    context: str,
    *,
    allow_directories: bool,
) -> list[zipfile.ZipInfo]:
    """Reject ambiguous paths and non-regular ZIP members before reading payloads."""
    infos = archive.infolist()
    seen = set()
    for info in infos:
        name = info.filename
        if (
            not isinstance(name, str) or not name or "\x00" in name
            or name.startswith("/") or "\\" in name
            or (
                len(name) >= 2 and name[0].isascii()
                and name[0].isalpha() and name[1] == ":"
            )
        ):
            raise RuntimeError(f"{context}: unsafe ZIP member path")
        raw = name[:-1] if info.is_dir() and name.endswith("/") else name
        parts = raw.split("/")
        if not raw or any(part in {"", ".", ".."} for part in parts):
            raise RuntimeError(f"{context}: unsafe ZIP member path")
        normalized = unicodedata.normalize("NFC", raw).casefold()
        if normalized in seen:
            raise RuntimeError(f"{context}: duplicate or colliding ZIP member path")
        seen.add(normalized)

        if info.flag_bits & 0x1:
            raise RuntimeError(f"{context}: encrypted ZIP members are not supported")
        mode = (info.external_attr >> 16) & 0xFFFF
        kind = stat.S_IFMT(mode)
        if kind not in {0, stat.S_IFREG, stat.S_IFDIR}:
            raise RuntimeError(f"{context}: non-regular ZIP member type is forbidden")
        if kind == stat.S_IFDIR and not info.is_dir():
            raise RuntimeError(f"{context}: ZIP directory metadata/name mismatch")
        if info.is_dir() and kind == stat.S_IFREG:
            raise RuntimeError(f"{context}: ZIP file metadata/name mismatch")
        if info.is_dir() and not allow_directories:
            raise RuntimeError(f"{context}: directory entries are not allowed")
    return infos


def _validate_sqlite_database(payload: bytes, context: str) -> dict:
    """Validate SQLite bytes via a temporary file so checkpointed WAL databases work."""
    import sqlite3

    if not payload:
        raise RuntimeError(f"{context}: SQLite database is empty")
    db = None
    try:
        # sqlite3.Connection.deserialize() cannot reliably open a database
        # whose header records journal_mode=WAL. A temporary file lets SQLite
        # apply its normal WAL-aware open semantics. The source payload remains
        # immutable; the temporary directory is removed on every exit path.
        with tempfile.TemporaryDirectory(prefix="dota2ty-sqlite-validate-") as folder:
            db_path = Path(folder) / "validation.sqlite3"
            db_path.write_bytes(payload)
            db = sqlite3.connect(db_path)
            result = db.execute("PRAGMA integrity_check").fetchone()
            integrity = result[0] if result else "no_result"
            if integrity != "ok":
                raise RuntimeError(f"{context}: SQLite integrity_check failed: {integrity}")
            schema_version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if schema_version < 0 or schema_version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"{context}: SQLite schema version {schema_version} is outside "
                    f"the supported range 0..{SCHEMA_VERSION}"
                )

            table_names = [
                str(row[0])
                for row in db.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            ]
            table_counts = {}
            for table_name in table_names:
                safe_name = table_name.replace('"', '""')
                table_counts[table_name] = int(
                    db.execute(f'SELECT COUNT(*) FROM "{safe_name}"').fetchone()[0]
                )

            state_keys = set()
            if "state" in table_counts:
                state_keys = {
                    str(row[0]) for row in db.execute("SELECT key FROM state").fetchall()
                }
            foreign_key_violations = db.execute("PRAGMA foreign_key_check").fetchall()
            if foreign_key_violations:
                raise RuntimeError(
                    f"{context}: SQLite foreign_key_check failed: "
                    f"{len(foreign_key_violations)} violation(s)"
                )
            return {
                "integrity": integrity,
                "schema_version": schema_version,
                "foreign_key_violations": len(foreign_key_violations),
                "state_rows": table_counts.get("state", 0),
                "sent_event_rows": table_counts.get("sent_events", 0),
                "table_counts": table_counts,
                "state_key_count": len(state_keys),
                "state_key_presence": {
                    "telegram_update_offset": "telegram_update_offset" in state_keys,
                    "scheduler_last_success": any(
                        "last_successful" in key and "schedule" in key
                        for key in state_keys
                    ),
                },
            }
    except sqlite3.DatabaseError as exc:
        raise RuntimeError(f"{context}: invalid SQLite database ({type(exc).__name__})") from exc
    finally:
        if db is not None:
            db.close()

def _latest_snapshot_metrics(path: Path | None = None) -> dict:
    """Summarize snapshot-level counts without logging player or user payloads."""
    source = path or LATEST_PATH
    if not source.is_file():
        return {"status": "UNKNOWN"}
    try:
        snapshot = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"status": "INVALID"}
    if not isinstance(snapshot, dict):
        return {"status": "INVALID"}

    def count(name):
        value = snapshot.get(name)
        return len(value) if isinstance(value, list) else None

    quality = snapshot.get("data_quality") or {}
    series_model = snapshot.get("series_calibration_model") or {}
    series_samples = series_model.get("sample_counts") or {}
    return {
        "status": "OK",
        "snapshot_id": snapshot.get("snapshot_id"),
        "captured_at_utc": snapshot.get("captured_at_utc"),
        "map_records": count("map_records"),
        "post_match_details": count("post_match_details"),
        "series_fixtures": count("series_fixtures"),
        "live_games": count("live_games"),
        "map_probability_forecasts": count("map_probability_forecasts"),
        "tracked_teams": count("target_teams"),
        "top150_teams": count("top_150_teams"),
        "historical_top10_teams": count("historical_top10_teams"),
        "tracked_history_maps": quality.get("tracked_history_maps"),
        "series_model_samples": series_samples.get("total"),
        "series_model_status": series_model.get("status"),
        "series_numeric_probabilities_allowed": series_model.get("numeric_probabilities_allowed"),
    }


def _restore_journal_path() -> Path:
    return DB_PATH.with_name(DB_PATH.name + ".restore-journal.json")


def _recover_pending_runtime_restore() -> None:
    journal = _restore_journal_path()
    if journal.is_file():
        allowed_targets = set(_runtime_restore_destinations().values())
        allowed_targets.update({Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm")})
        outcome = recover_pending_restore(journal, allowed_targets=allowed_targets)
        print("RUNTIME RESTORE JOURNAL RECOVERY:", outcome)


def _atomic_restore_files(
    restored_files: dict,
    destinations: dict,
    *,
    generation_id: str | None = None,
    post_install_validator=None,
) -> None:
    """Install and semantically verify a generation before journal COMMITTED."""
    _journal_atomic_restore_files(
        restored_files,
        destinations,
        database_name="dota2.sqlite3",
        journal_path=_restore_journal_path(),
        generation_id=generation_id,
        post_install_validator=post_install_validator,
    )

def _verify_installed_checkpoint_files(
    restored_files: dict,
    destinations: dict,
    *,
    manifest_bytes: bytes | None = None,
    required_members: set[str] | None = None,
    optional_members: set[str] | None = None,
    expected_generation_id: str | None = None,
) -> None:
    """Verify installed bytes and semantics before the journal may commit."""
    installed = {}
    for name, expected in restored_files.items():
        target = Path(destinations[name])
        try:
            actual = target.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"Post-restore member is unreadable: {name}") from exc
        if actual != expected:
            raise RuntimeError(f"Post-restore member differs from verified checkpoint: {name}")
        installed[name] = actual
    _validate_sqlite_database(installed["dota2.sqlite3"], "post-restore installed database")
    if manifest_bytes is not None:
        verified = validate_checkpoint_manifest(
            manifest_bytes,
            installed,
            required_members=set(required_members or ()),
            optional_members=set(optional_members or ()),
        )
        if expected_generation_id is not None and verified["generation_id"] != expected_generation_id:
            raise RuntimeError("Post-restore manifest generation_id does not match restore journal generation")


def restore_runtime_state() -> bool:
    """Recover any interrupted transaction, then restore the newest valid artifact."""
    restore_started = time.perf_counter()
    _recover_pending_runtime_restore()
    if not STATE_KEY:
        raise RuntimeError("DOTA2_STATE_KEY is not configured")
    if not REPOSITORY:
        raise RuntimeError("GITHUB_REPOSITORY is not configured")

    cipher = Fernet(STATE_KEY.encode("ascii"))  # Validate key before doing any work.
    api = f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts?per_page=100"
    try:
        payload = json.loads(_github_request(api).decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Unable to list previous runtime artifacts: {type(exc).__name__}") from exc

    artifacts = [
        item for item in payload.get("artifacts", [])
        if item.get("name") == STATE_ARTIFACT_NAME and not item.get("expired")
    ]
    if not artifacts:
        print("RUNTIME STATE: first run; no previous artifact")
        _restore_historical_calibration_artifact()
        return False

    required_members = {"dota2.sqlite3", "fixtures.json", "latest.json"}
    optional_members = {
        HISTORY_FILENAME, MODEL_FILENAME, REPORT_FILENAME,
        SERIES_PLAYER_HISTORY_FILENAME, SERIES_MODEL_FILENAME, SERIES_REPORT_FILENAME,
    }
    selected_artifact = None
    restored_files = None
    selected_manifest_bytes = None
    last_error = None

    # A prior failed run may have uploaded an empty encrypted archive. Skip
    # incomplete artifacts and fall back to the newest complete state snapshot.
    for artifact in sorted(
        artifacts,
        key=lambda item: item.get("created_at") or "",
        reverse=True,
    ):
        artifact_id = artifact.get("id")
        if not artifact_id:
            continue
        candidate_manifest_bytes = None
        try:
            archive_bytes = _github_request(
                f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts/{artifact_id}/zip",
                accept="application/vnd.github+json",
            )
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as outer:
                outer_infos = _validated_zip_infos(
                    outer, "Outer runtime artifact ZIP", allow_directories=True
                )
                bad_member = outer.testzip()
                if bad_member is not None:
                    raise RuntimeError(f"Outer runtime artifact ZIP CRC failed: {bad_member}")
                members = [info.filename for info in outer_infos if not info.is_dir() and info.filename.endswith("runtime-state.enc")]
                if len(members) != 1:
                    raise RuntimeError("Artifact does not contain exactly one encrypted state file")
                encrypted = outer.read(members[0])

            plain = _decrypt_runtime_state(encrypted)
            with zipfile.ZipFile(io.BytesIO(plain)) as archive:
                inner_infos = _validated_zip_infos(
                    archive, "Encrypted runtime archive ZIP", allow_directories=False
                )
                bad_member = archive.testzip()
                if bad_member is not None:
                    raise RuntimeError(f"Inner runtime archive ZIP CRC failed: {bad_member}")
                archive_names = [info.filename for info in inner_infos]
                if MANIFEST_MEMBER in archive_names:
                    candidate_manifest_bytes = archive.read(MANIFEST_MEMBER)
                    archive_members = {
                        name: archive.read(name)
                        for name in archive_names if name != MANIFEST_MEMBER
                    }
                    manifest_metrics = validate_checkpoint_manifest(
                        candidate_manifest_bytes,
                        archive_members,
                        required_members=required_members,
                        optional_members=optional_members,
                    )
                    unexpected = set(archive_members) - (required_members | optional_members)
                    if unexpected:
                        raise RuntimeError(
                            "Encrypted runtime archive contains unsupported members: "
                            + ", ".join(sorted(unexpected))
                        )
                    restored_files = dict(archive_members)
                else:
                    # Historical Fernet/AES-GCM artifacts predate embedded manifests.
                    # Keep their existing validation path but never claim completeness.
                    available = set(archive_names)
                    missing = required_members - available
                    if missing:
                        raise RuntimeError(
                            "Encrypted runtime archive is incomplete; missing: "
                            + ", ".join(sorted(missing))
                        )
                    restored_files = {
                        name: archive.read(name)
                        for name in (required_members | optional_members)
                        if name in available
                    }
                    manifest_metrics = {"completeness_status": "LEGACY_UNVERIFIED"}

            sqlite_metrics = _validate_sqlite_database(
                restored_files["dota2.sqlite3"], f"artifact {artifact_id}"
            )
            selected_artifact = artifact
            selected_manifest_bytes = candidate_manifest_bytes
            break
        except Exception as exc:
            last_error = exc
            print(
                "RUNTIME STATE ARTIFACT SKIPPED:",
                artifact_id,
                "|",
                type(exc).__name__,
            )
            # Authentication/permission failures apply to every artifact;
            # do not silently fall back to an older snapshot in that case.
            if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403):
                raise RuntimeError("GitHub denied access to the runtime artifact") from exc

    if selected_artifact is None or restored_files is None:
        raise RuntimeError("No complete, decryptable runtime state artifact is available") from last_error

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    destinations = _runtime_restore_destinations()
    _atomic_restore_files(
        restored_files,
        destinations,
        generation_id=manifest_metrics.get("generation_id"),
        post_install_validator=lambda: _verify_installed_checkpoint_files(
            restored_files,
            destinations,
            manifest_bytes=selected_manifest_bytes,
            required_members=required_members,
            optional_members=optional_members,
            expected_generation_id=manifest_metrics.get("generation_id"),
        ),
    )

    _restore_historical_calibration_artifact()

    print(
        "RUNTIME STATE RESTORED:",
        selected_artifact.get("id"),
        "| created:",
        selected_artifact.get("created_at"),
    )
    print("RUNTIME STATE RESTORE METRICS:", json.dumps({
        "sqlite_integrity": sqlite_metrics["integrity"],
        "sqlite_state_rows": sqlite_metrics["state_rows"],
        "sqlite_sent_event_rows": sqlite_metrics["sent_event_rows"],
        "sqlite_table_counts": sqlite_metrics["table_counts"],
        "sqlite_state_key_count": sqlite_metrics["state_key_count"],
        "sqlite_state_key_presence": sqlite_metrics["state_key_presence"],
        "sqlite_foreign_key_violations": sqlite_metrics["foreign_key_violations"],
        "latest_snapshot_metrics": _latest_snapshot_metrics(),
        "artifact_id": selected_artifact.get("id"),
        "encrypted_bytes": len(archive_bytes),
        "restored_members": sorted(restored_files),
        "restored_bytes": sum(len(value) for value in restored_files.values()),
        "duration_ms": round((time.perf_counter() - restore_started) * 1000, 1),
    }, ensure_ascii=False))
    return True



def _restore_historical_calibration_artifact() -> bool:
    """Refresh local calibration data when a newer historical artifact is available."""
    historical_journal = HISTORY_PATH.with_name(
        HISTORY_PATH.name + ".restore-journal.json"
    )
    if historical_journal.is_file():
        # Complete or roll back an interrupted calibration generation before
        # reading its report or comparing it with a remote artifact.
        recover_pending_restore(historical_journal)

    if not REPOSITORY or not GITHUB_TOKEN:
        return False

    local_report = {}
    local_trained_at = None
    local_source_created_at = None
    local_source_artifact_id = None
    try:
        if CALIBRATION_REPORT_PATH.is_file():
            local_report = json.loads(CALIBRATION_REPORT_PATH.read_text(encoding="utf-8"))
            local_trained_at = parse_time(local_report.get("trained_at_utc"))
            local_source_created_at = parse_time(
                local_report.get("source_artifact_created_at")
            )
            local_source_artifact_id = str(
                local_report.get("source_artifact_id") or ""
            )
    except (OSError, ValueError, TypeError):
        local_report = {}

    try:
        payload = json.loads(_github_request(
            f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts?per_page=100"
        ).decode("utf-8"))
        artifacts = [
            item for item in payload.get("artifacts", [])
            if item.get("name") == "dota2-historical-calibration"
            and not item.get("expired")
        ]
        artifacts.sort(
            key=lambda row: row.get("created_at") or "",
            reverse=True,
        )
        for item in artifacts:
            artifact_id = item.get("id")
            if not artifact_id:
                continue
            artifact_id_text = str(artifact_id)
            artifact_created_at = parse_time(item.get("created_at"))

            # Avoid repeatedly downloading the same artifact on every five-minute
            # collector cycle. A runtime refit newer than the archived artifact
            # must also remain authoritative.
            if local_source_artifact_id == artifact_id_text:
                return True
            if (
                artifact_created_at is not None
                and local_source_created_at is not None
                and artifact_created_at <= local_source_created_at
            ):
                return True
            if (
                artifact_created_at is not None
                and local_trained_at is not None
                and artifact_created_at <= local_trained_at
            ):
                return True

            archive_bytes = _github_request(
                f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts/{artifact_id}/zip"
            )
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                bad_member = archive.testzip()
                if bad_member is not None:
                    raise RuntimeError(
                        f"Historical calibration artifact ZIP CRC failed: {bad_member}"
                    )
                members = archive.namelist()
                wanted = {
                    HISTORY_FILENAME: HISTORY_PATH,
                    MODEL_FILENAME: CALIBRATION_MODEL_PATH,
                    REPORT_FILENAME: CALIBRATION_REPORT_PATH,
                }
                found = {}
                for relative, target in wanted.items():
                    matches = [name for name in members if name.endswith(relative)]
                    if len(matches) != 1:
                        found = {}
                        break
                    found[relative] = (target, archive.read(matches[0]))

            # A complete artifact is atomic: never combine a new history with an
            # older model/report or replace the runtime model with partial files.
            if set(found) != {HISTORY_FILENAME, MODEL_FILENAME, REPORT_FILENAME}:
                continue

            # Validate every payload before creating a journal or touching live files.
            try:
                history_document = json.loads(
                    gzip.decompress(found[HISTORY_FILENAME][1]).decode("utf-8")
                )
                model_document = json.loads(found[MODEL_FILENAME][1].decode("utf-8"))
                remote_report = json.loads(found[REPORT_FILENAME][1].decode("utf-8"))
                if not isinstance(history_document, (dict, list)):
                    continue
                if not isinstance(model_document, dict) or not isinstance(remote_report, dict):
                    continue
            except (OSError, EOFError, UnicodeDecodeError, ValueError, TypeError):
                continue
            remote_report_bytes = found[REPORT_FILENAME][1]
            remote_trained_at = parse_time(remote_report.get("trained_at_utc"))
            if (
                local_trained_at is not None
                and remote_trained_at is not None
                and remote_trained_at <= local_trained_at
            ):
                return True

            remote_report["source_artifact_id"] = artifact_id_text
            remote_report["source_artifact_created_at"] = item.get("created_at")
            found[REPORT_FILENAME] = (
                CALIBRATION_REPORT_PATH,
                json.dumps(
                    remote_report,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8"),
            )

            # This calibration-only journal is separate from the SQLite
            # runtime-state journal and never opens/replaces the live database.
            historical_payloads = {
                name: content for name, (_target, content) in found.items()
            }
            historical_destinations = {
                name: target for name, (target, _content) in found.items()
            }
            _journal_atomic_restore_files(
                historical_payloads,
                historical_destinations,
                database_name=None,
                journal_path=historical_journal,
            )

            print(
                "HISTORICAL CALIBRATION REFRESHED:",
                artifact_id,
                "| created:",
                item.get("created_at"),
                "| trained:",
                remote_report.get("trained_at_utc"),
            )
            return True
    except Exception as exc:
        # A missing optional calibration artifact must not break the core collector.
        print("HISTORICAL CALIBRATION RESTORE SKIPPED:", type(exc).__name__)
    return HISTORY_PATH.is_file()


def restore_local_runtime_state_artifact() -> bool:
    """Recover any interrupted transaction before local post-publication restore."""
    _recover_pending_runtime_restore()
    if not STATE_KEY:
        raise RuntimeError("DOTA2_STATE_KEY is not configured")
    if not STATE_ARTIFACT_PATH.is_file():
        raise RuntimeError("Local encrypted runtime-state artifact is missing")

    encrypted = STATE_ARTIFACT_PATH.read_bytes()
    plain = _decrypt_runtime_state(encrypted)
    required_members = {"dota2.sqlite3", "fixtures.json", "latest.json"}
    optional_members = {
        HISTORY_FILENAME, MODEL_FILENAME, REPORT_FILENAME,
        SERIES_PLAYER_HISTORY_FILENAME, SERIES_MODEL_FILENAME, SERIES_REPORT_FILENAME,
    }
    destinations = {
        "dota2.sqlite3": DB_PATH,
        "fixtures.json": FIXTURES_PATH,
        "latest.json": LATEST_PATH,
        HISTORY_FILENAME: HISTORY_PATH,
        MODEL_FILENAME: CALIBRATION_MODEL_PATH,
        REPORT_FILENAME: CALIBRATION_REPORT_PATH,
        SERIES_PLAYER_HISTORY_FILENAME: SERIES_PLAYER_HISTORY_PATH,
        SERIES_MODEL_FILENAME: SERIES_MODEL_PATH,
        SERIES_REPORT_FILENAME: SERIES_REPORT_PATH,
    }

    manifest_bytes = None
    with zipfile.ZipFile(io.BytesIO(plain)) as archive:
        inner_infos = _validated_zip_infos(
            archive, "Local runtime archive ZIP", allow_directories=False
        )
        bad_member = archive.testzip()
        if bad_member is not None:
            raise RuntimeError(f"Local runtime archive ZIP CRC failed: {bad_member}")
        archive_names = [info.filename for info in inner_infos]
        if MANIFEST_MEMBER in archive_names:
            manifest_bytes = archive.read(MANIFEST_MEMBER)
            archive_members = {
                name: archive.read(name)
                for name in archive_names if name != MANIFEST_MEMBER
            }
            manifest_metrics = validate_checkpoint_manifest(
                manifest_bytes,
                archive_members,
                required_members=required_members,
                optional_members=optional_members,
            )
            unexpected = set(archive_members) - (required_members | optional_members)
            if unexpected:
                raise RuntimeError(
                    "Local runtime archive contains unsupported members: "
                    + ", ".join(sorted(unexpected))
                )
            restored_files = dict(archive_members)
        else:
            available = set(archive_names)
            missing = required_members - available
            if missing:
                raise RuntimeError(
                    "Local encrypted runtime-state is incomplete; missing: "
                    + ", ".join(sorted(missing))
                )
            restored_files = {
                name: archive.read(name)
                for name in (required_members | optional_members)
                if name in available
            }
            manifest_metrics = {"completeness_status": "LEGACY_UNVERIFIED"}

    _validate_sqlite_database(restored_files["dota2.sqlite3"], "local runtime artifact")
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    _atomic_restore_files(
        restored_files,
        destinations,
        generation_id=manifest_metrics.get("generation_id"),
        post_install_validator=lambda: _verify_installed_checkpoint_files(
            restored_files,
            destinations,
            manifest_bytes=manifest_bytes,
            required_members=required_members,
            optional_members=optional_members,
            expected_generation_id=manifest_metrics.get("generation_id"),
        ),
    )

    print("LOCAL ENCRYPTED RUNTIME STATE RESTORED FOR FINALIZATION")
    return True


def _sqlite_checkpoint_backup(source: Path, destination: Path) -> dict:
    """Checkpoint and create a transactionally consistent standalone SQLite backup."""
    import sqlite3

    # sqlite3.connect() silently creates a new empty database for a missing
    # path, and also accepts a zero-byte file as an empty database. Never let a
    # missing/truncated canonical source become a seemingly valid empty backup.
    if not source.is_file():
        raise RuntimeError(f"SQLite checkpoint source database is missing: {source}")
    if source.stat().st_size == 0:
        raise RuntimeError(f"SQLite checkpoint source database is empty: {source}")

    source_db = sqlite3.connect(source, timeout=30)
    destination_db = None
    try:
        source_db.execute("PRAGMA busy_timeout=30000")
        checkpoint_row = source_db.execute("PRAGMA wal_checkpoint(FULL)").fetchone()
        if not checkpoint_row or len(checkpoint_row) != 3:
            raise RuntimeError("SQLite WAL checkpoint returned no valid status tuple")
        busy, log_frames, checkpointed_frames = (int(value) for value in checkpoint_row)
        if busy != 0:
            raise RuntimeError(
                f"SQLite WAL checkpoint remained busy (busy={busy}, "
                f"log={log_frames}, checkpointed={checkpointed_frames})"
            )
        if log_frames >= 0 and checkpointed_frames < log_frames:
            raise RuntimeError(
                "SQLite WAL checkpoint was incomplete "
                f"(log={log_frames}, checkpointed={checkpointed_frames})"
            )

        try:
            destination.unlink()
        except FileNotFoundError:
            pass
        destination_db = sqlite3.connect(destination, timeout=30)
        source_db.backup(destination_db, pages=2048, sleep=0.05)
        # sqlite3_backup copies the source page-1 journal-mode header. Convert
        # the completed backup to a standalone DELETE-journal file so it can
        # be validated from bytes without depending on -wal/-shm sidecars.
        mode_row = destination_db.execute("PRAGMA journal_mode=DELETE").fetchone()
        if not mode_row or str(mode_row[0]).lower() != "delete":
            raise RuntimeError("SQLite backup could not be finalized as a standalone database")
        integrity_row = destination_db.execute("PRAGMA integrity_check").fetchone()
        integrity = integrity_row[0] if integrity_row else "no_result"
        if integrity != "ok":
            raise RuntimeError(f"SQLite backup integrity_check failed: {integrity}")
        foreign_key_violations = destination_db.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()
        if foreign_key_violations:
            raise RuntimeError(
                "SQLite backup contains foreign-key violations: "
                f"{len(foreign_key_violations)}"
            )
        return {
            "checkpoint_busy": busy,
            "wal_log_frames": log_frames,
            "wal_checkpointed_frames": checkpointed_frames,
            "integrity": integrity,
            "foreign_key_violations": len(foreign_key_violations),
            "backup_bytes": destination.stat().st_size,
        }
    finally:
        if destination_db is not None:
            destination_db.close()
        source_db.close()


def save_runtime_state() -> Path:
    """Encrypt PII-bearing SQLite state before it is uploaded as a public-repo artifact."""
    save_started = time.perf_counter()
    if not STATE_KEY:
        raise RuntimeError("DOTA2_STATE_KEY is not configured")

    sqlite_metrics = None
    backup_metrics = None
    backup_path = None
    if DB_PATH.is_file():
        backup_path = DB_PATH.with_name(DB_PATH.name + ".checkpoint.tmp")
        backup_metrics = _sqlite_checkpoint_backup(DB_PATH, backup_path)
        sqlite_metrics = _validate_sqlite_database(
            backup_path.read_bytes(), "checkpoint backup"
        )

    # Read each included member once: the manifest and ZIP must describe the
    # exact bytes that are encrypted, not a second read of mutable sources.
    member_sources = (
        (backup_path if backup_path is not None else DB_PATH, "dota2.sqlite3"),
        (FIXTURES_PATH, "fixtures.json"),
        (LATEST_PATH, "latest.json"),
        (HISTORY_PATH, HISTORY_FILENAME),
        (CALIBRATION_MODEL_PATH, MODEL_FILENAME),
        (CALIBRATION_REPORT_PATH, REPORT_FILENAME),
        (SERIES_PLAYER_HISTORY_PATH, SERIES_PLAYER_HISTORY_FILENAME),
        (SERIES_MODEL_PATH, SERIES_MODEL_FILENAME),
        (SERIES_REPORT_PATH, SERIES_REPORT_FILENAME),
    )
    required_members = {"dota2.sqlite3", "fixtures.json", "latest.json"}
    optional_members = {
        HISTORY_FILENAME, MODEL_FILENAME, REPORT_FILENAME,
        SERIES_PLAYER_HISTORY_FILENAME, SERIES_MODEL_FILENAME, SERIES_REPORT_FILENAME,
    }
    member_payloads = {
        archive_name: path.read_bytes()
        for path, archive_name in member_sources
        if path.is_file()
    }
    available = set(member_payloads)
    missing_optional = optional_members - available
    missing = required_members - available
    if missing:
        if backup_path is not None:
            try:
                backup_path.unlink()
            except FileNotFoundError:
                pass
        raise RuntimeError(
            "Refusing to replace runtime state with an incomplete checkpoint; missing: "
            + ", ".join(sorted(missing))
        )

    generation_id = uuid.uuid4().hex
    manifest_bytes = build_checkpoint_manifest(
        member_payloads,
        generation_id=generation_id,
        project_git_sha=os.getenv("GITHUB_SHA") or "unknown",
        required_members=required_members,
        optional_members=optional_members,
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(
        buffer,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=1,
    ) as archive:
        for archive_name, payload in sorted(member_payloads.items()):
            compression = (
                zipfile.ZIP_STORED
                if archive_name.endswith(".gz")
                else zipfile.ZIP_DEFLATED
            )
            archive.writestr(
                archive_name,
                payload,
                compress_type=compression,
                compresslevel=1 if compression == zipfile.ZIP_DEFLATED else None,
            )
        archive.writestr(
            MANIFEST_MEMBER, manifest_bytes, compress_type=zipfile.ZIP_DEFLATED,
            compresslevel=1,
        )

    if backup_path is not None:
        try:
            backup_path.unlink()
        except FileNotFoundError:
            pass

    archive_bytes = buffer.getvalue()
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("New runtime checkpoint ZIP failed CRC validation")
        member_metrics = [
            {
                "name": item.filename,
                "source_bytes": item.file_size,
                "archive_bytes": item.compress_size,
                "compression": "stored" if item.compress_type == zipfile.ZIP_STORED else "deflate",
            }
            for item in archive.infolist()
        ]
    encrypted = _encrypt_runtime_state(archive_bytes)
    STATE_ARTIFACT_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = STATE_ARTIFACT_PATH.with_name(STATE_ARTIFACT_PATH.name + ".tmp")
    try:
        with temporary_path.open("wb") as handle:
            handle.write(encrypted)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, STATE_ARTIFACT_PATH)
    except Exception:
        try:
            temporary_path.unlink()
        except OSError:
            pass
        raise

    # The runner is stateless between invocations. Remove the plaintext DB and
    # any sidecars only after the encrypted, validated backup has been written.
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(DB_PATH) + suffix)
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass

    print("RUNTIME STATE ENCRYPTED:", STATE_ARTIFACT_PATH)
    print("RUNTIME STATE SAVE METRICS:", json.dumps({
        "sqlite_integrity": sqlite_metrics["integrity"] if sqlite_metrics else "missing",
        "sqlite_state_rows": sqlite_metrics["state_rows"] if sqlite_metrics else 0,
        "sqlite_sent_event_rows": sqlite_metrics["sent_event_rows"] if sqlite_metrics else 0,
        "sqlite_table_counts": sqlite_metrics["table_counts"] if sqlite_metrics else {},
        "sqlite_state_key_count": sqlite_metrics["state_key_count"] if sqlite_metrics else 0,
        "sqlite_state_key_presence": sqlite_metrics["state_key_presence"] if sqlite_metrics else {},
        "sqlite_foreign_key_violations": sqlite_metrics["foreign_key_violations"] if sqlite_metrics else None,
        "latest_snapshot_metrics": _latest_snapshot_metrics(),
        "sqlite_checkpoint": backup_metrics,
        "archive_bytes": len(archive_bytes),
        "encrypted_bytes": len(encrypted),
        "members": sorted(available),
        "required_members": sorted(required_members),
        "optional_members_expected": sorted(optional_members),
        "optional_members_missing": sorted(missing_optional),
        "backup_completeness": (
            "COMPLETE" if not missing_optional
            else "PARTIAL_OPTIONAL_ARTIFACTS_MISSING"
        ),
        "member_metrics": member_metrics,
        "compression_profile": "sqlite_backup_api_plus_deflate_level_1_with_precompressed_gzip_stored",
        "duration_ms": round((time.perf_counter() - save_started) * 1000, 1),
    }, ensure_ascii=False))
    return STATE_ARTIFACT_PATH

def _recipients():
    try:
        return authorized_chat_ids()
    except Exception as exc:
        print("Telegram recipient lookup failed:", type(exc).__name__)
        return []


def _deliver(path: Path, caption: str) -> bool:
    recipients = _recipients()
    if not recipients:
        print("TELEGRAM: no approved recipients; event left unmarked")
        return False
    delivered = False
    for chat_id in recipients:
        try:
            send_document(chat_id, path, caption)
            delivered = True
        except Exception as exc:
            print("Telegram document send failed:", type(exc).__name__)
    return delivered


def _write_event_file(folder: str, filename: str, payload: dict) -> Path:
    output = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / folder
    output.mkdir(parents=True, exist_ok=True)
    path = output / filename
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _send_prematch_events(snapshot: dict, store: Store) -> int:
    now = datetime.now(timezone.utc)
    sent_count = 0
    fixture_analysis = {
        str(row.get("fixture_id")): row
        for row in ((snapshot.get("team_analysis") or {}).get("fixture_lean") or [])
        if row.get("fixture_id") is not None
    }

    for fixture in read_fixtures():
        scheduled = parse_time(fixture.get("scheduled_start_utc"))
        if scheduled is None:
            continue
        minutes_until = (scheduled - now).total_seconds() / 60
        checkpoint = pre_match_checkpoint(minutes_until, tolerance_seconds=150)
        if checkpoint is not None:
            key = f"prematch:{fixture.get('id')}:{checkpoint}"
            if not store.event_was_sent(key):
                actual_delta = round((scheduled - now).total_seconds(), 1)
                assessment = fixture_analysis.get(str(fixture.get("id"))) or {}
                decision = assessment.get("decision", "WAIT")
                recommended = assessment.get("recommended_team")
                candidate = assessment.get("candidate_team")
                market_label = assessment.get("market_label") or f"победитель серии {fixture.get('series_format') or 'UNKNOWN'}"
                reasons = assessment.get("evidence") or assessment.get("blockers") or [
                    "В текущем snapshot нет достаточного подтверждённого анализа этой серии."
                ]
                payload = dict(snapshot)
                payload.update({
                    "report_type": "DOTA2_PREMATCH_SERIES_CHECKPOINT",
                    "event": {
                        "event_type": "SERIES_PREMATCH",
                        "fixture_id": fixture.get("id"),
                        "teams": fixture.get("teams"),
                        "series_format": fixture.get("series_format"),
                        "scheduled_start_utc": fixture.get("scheduled_start_utc"),
                        "actual_seconds_until_start": actual_delta,
                        "target_checkpoint_minutes": checkpoint,
                        "checkpoint_window_seconds": 150,
                        "schedule_source": fixture.get("source_name"),
                        "schedule_url": fixture.get("source_url"),
                        "schedule_verification": fixture.get("verification"),
                        "source_updated_at": fixture.get("source_updated_at"),
                    },
                    "decision": {
                        "series": decision,
                        "recommended_team": recommended,
                        "candidate_team": candidate,
                        "market": assessment.get("market", "series_winner"),
                        "market_label": market_label,
                        "confidence": assessment.get("confidence", "NONE"),
                        "current_map": "WAIT",
                        "current_map_reason": "Для отдельного выбора карты нужен подтверждённый драфт этой карты.",
                        "model_status": "NOT_CALIBRATED",
                        "numeric_probability": None,
                        "reason": reasons,
                    },
                })
                stamp = now.strftime("%Y%m%d_%H%M%S")
                name = f"prematch_{fixture.get('id')}_tminus{checkpoint}_{stamp}.json"
                path = _write_event_file("prematch", name, payload)
                teams_text = " — ".join(fixture.get("teams") or [])
                if decision == "BET" and recommended:
                    verdict = f"✅ BET: {recommended} — {market_label}"
                elif candidate:
                    verdict = f"🟡 WAIT: кандидат {candidate}; пока недостаточно подтверждений"
                else:
                    verdict = "⏸ WAIT: подтверждённого преимущества одной команды пока нет"
                caption = (
                    f"🗓 PRE-MATCH · T−{checkpoint} min target\n"
                    f"⚔️ {teams_text}\n"
                    f"🎯 {verdict}\n"
                    f"🕒 Start: {fixture.get('scheduled_start_utc')} UTC\n"
                    f"📍 Actual until start: {actual_delta:+.0f}s\n"
                    f"🏆 Format: {fixture.get('series_format') or 'UNKNOWN'}\n"
                    f"Причины: {'; '.join(str(x) for x in reasons[:3])}\n"
                    "Модель NOT_CALIBRATED; численная вероятность не выдаётся. Букмекерские данные не используются."
                )
                if _deliver(path, caption):
                    store.mark_event_once(key, now.isoformat())
                    sent_count += 1

        # A series fixture/game ID is not a verified map forecast. Keep the
        # map decision separate until a live match ID and draft are available.
        for game in fixture.get("games") or []:
            game_start = parse_time(game.get("begin_at"))
            game_id = game.get("pandascore_game_id")
            if game_start is None or not game_id:
                continue
            map_minutes_until = (game_start - now).total_seconds() / 60
            map_checkpoint = pre_match_checkpoint(map_minutes_until, tolerance_seconds=150)
            if map_checkpoint is None:
                continue
            key = f"premap:{fixture.get('id')}:{game_id}:{map_checkpoint}"
            if store.event_was_sent(key):
                continue
            actual_delta = round((game_start - now).total_seconds(), 1)
            payload = dict(snapshot)
            payload.update({
                "report_type": "DOTA2_PREMATCH_MAP_CHECKPOINT",
                "event": {
                    "event_type": "MAP_PREMATCH",
                    "fixture_id": fixture.get("id"),
                    "series_id": fixture.get("external_match_id"),
                    "map_id": str(game_id),
                    "map_number": game.get("map_number"),
                    "teams": fixture.get("teams"),
                    "scheduled_map_start_utc": game.get("begin_at"),
                    "actual_seconds_until_start": actual_delta,
                    "target_checkpoint_minutes": map_checkpoint,
                    "source_name": fixture.get("source_name"),
                    "source_updated_at": fixture.get("source_updated_at"),
                },
                "decision": {
                    "series": fixture_analysis.get(str(fixture.get("id")), {}).get("decision", "WAIT"),
                    "recommended_team": fixture_analysis.get(str(fixture.get("id")), {}).get("recommended_team"),
                    "current_map": "WAIT",
                    "map_recommended_team": None,
                    "map_reason": "Драфт и фактический OpenDota match ID этой карты ещё не подтверждены.",
                    "model_status": "NOT_CALIBRATED",
                    "numeric_probability": None,
                },
            })
            stamp = now.strftime("%Y%m%d_%H%M%S")
            path = _write_event_file(
                "prematch_maps",
                f"premap_{fixture.get('id')}_{game_id}_tminus{map_checkpoint}_{stamp}.json",
                payload,
            )
            caption = (
                f"🗺 PRE-MAP · T−{map_checkpoint} min target\n"
                f"⚔️ {' — '.join(fixture.get('teams') or [])}\n"
                f"Map ID: {game_id} · number: {game.get('map_number') or 'unknown'}\n"
                f"Actual until map start: {actual_delta:+.0f}s\n"
                "🟡 MAP DECISION: WAIT — дождаться подтверждённого драфта и фактического match ID."
            )
            if _deliver(path, caption):
                store.mark_event_once(key, now.isoformat())
                sent_count += 1

    return sent_count


def _send_live_observations(snapshot: dict, store: Store) -> int:
    now = datetime.now(timezone.utc)
    live_games = snapshot.get("live_games") or []
    sent_count = 0
    source_meta = (
        (snapshot.get("source_health") or {})
        .get("OpenDotaLive", {})
        .get("meta", {})
    )

    # UTC five-minute bucket prevents duplicate delivery on workflow retries.
    bucket = int(now.timestamp() // 300)

    for game in live_games:
        if not game.get("signal_eligible"):
            continue
        match_id = game.get("match_id")
        game_seconds = game.get("game_time_seconds")
        if not match_id or game_seconds is None:
            continue

        key = f"live-observation:{match_id}:{bucket}"
        if store.event_was_sent(key):
            continue

        actual_minute = round(game_seconds / 60, 2)
        nearest = min((0, 10, 15, 20, 30, 33, 40), key=lambda x: abs(game_seconds - x * 60))
        nearest_lag = int(game_seconds - nearest * 60)
        exact_checkpoint = nearest if 0 <= nearest_lag <= 60 else None

        payload = {
            "schema_version": 1,
            "report_type": "DOTA2_LIVE_OBSERVATION_5M",
            "captured_at_utc": snapshot.get("captured_at_utc"),
            "source": "OpenDotaLive",
            "source_meta": source_meta,
            "match_id": str(match_id),
            "map_id": game.get("map_id"),
            "map_number": game.get("map_number"),
            "map_number_note": "Unknown unless explicitly supplied by the source.",
            "teams": [game.get("radiant_team"), game.get("dire_team")],
            "tracked_teams": game.get("tracked_teams"),
            "actual_game_time_seconds": game_seconds,
            "actual_game_minute": actual_minute,
            "exact_control_checkpoint_minute": exact_checkpoint,
            "checkpoint_lag_seconds": nearest_lag if exact_checkpoint is not None else None,
            "data_age_seconds": game.get("data_age_seconds"),
            "source_updated_at": game.get("source_updated_at"),
            "freshness": game.get("freshness"),
            "live_metrics": {
                "radiant_score": game.get("radiant_score"),
                "dire_score": game.get("dire_score"),
                "radiant_net_worth_lead": game.get("radiant_lead"),
                "players": game.get("players"),
                "picks_bans": game.get("picks_bans"),
            },
            "bookmaker_data_used": False,
            "game_forecast": {
                "model_status": "NOT_CALIBRATED",
                "winner_probability": None,
                "lean": "NOT_ESTIMATED",
            },
            "decision": "WAIT",
            "decision_reason": [
                "Observation only; the rule engine publishes a separate named team signal when its live confirmation gate passes.",
            ],
        }
        stamp = now.strftime("%Y%m%d_%H%M%S")
        path = _write_event_file("live", f"live_{match_id}_{stamp}.json", payload)
        caption = (
            f"🔴 LIVE · { ' — '.join(x for x in payload['teams'] if x) }\n"
            f"🗺 Match/Map ID: {match_id} · map number: {payload['map_number'] or 'unknown'}\n"
            f"⏱ Фактическое игровое время: {actual_minute:.2f} мин\n"
            f"📡 Обновление источника: {payload['source_updated_at'] or 'unknown'}\n"
            f"🧮 Возраст данных: {payload['data_age_seconds']} сек\n"
            f"📍 Точная контрольная точка: {exact_checkpoint if exact_checkpoint is not None else 'не совпала'}\n"
            "🟡 OBSERVATION ONLY: отдельный live rule engine выдаёт BET только с конкретной командой после подтверждения"
        )
        if _deliver(path, caption):
            store.mark_event_once(key, now.isoformat())
            sent_count += 1

    return sent_count



def _send_live_rule_signals(snapshot: dict, store: Store) -> int:
    """Send deduplicated rule-based live candidates without an LLM/API key."""
    if os.getenv("DOTA2_RULE_ENGINE_ENABLED", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        print("LIVE RULE ENGINE: disabled")
        return 0

    now = datetime.now(timezone.utc)
    bucket = int(now.timestamp() // 900)  # At most one repeated reminder per 15-minute window.
    sent_count = 0
    recipients = _recipients()
    if not recipients:
        print("LIVE RULE ENGINE: no approved Telegram recipients")
        return 0

    for game in snapshot.get("live_games") or []:
        match_id = str(game.get("match_id") or game.get("map_id") or "")
        if not match_id:
            continue

        state_key = f"live_rule_previous:{match_id}"
        previous = store.get_state(state_key)
        assessment = assess_live_game(
            game,
            previous=previous if isinstance(previous, dict) else None,
            captured_at=snapshot.get("captured_at_utc"),
        )
        observation = assessment.get("observation")
        if isinstance(observation, dict):
            store.set_state(state_key, observation)

        if assessment.get("status") not in {"LEAN", "STRONG_LEAN"}:
            print(
                "LIVE RULE ENGINE:",
                match_id,
                assessment.get("status"),
                "|",
                "; ".join(assessment.get("reason") or []),
            )
            continue

        event_key = (
            f"live-rule:{match_id}:{assessment.get('direction')}:"
            f"{assessment.get('status')}:{bucket}"
        )
        team = assessment.get("team") or "UNKNOWN"
        opponent = assessment.get("opponent") or "UNKNOWN"
        gold = abs(float(assessment.get("gold_lead") or 0))
        kills = abs(int(assessment.get("kill_diff") or 0))
        score = f"{assessment.get('radiant_score')}:{assessment.get('dire_score')}"
        gap = assessment.get("confirmation_gap_seconds")
        gap_minutes = round(gap / 60, 1) if isinstance(gap, (int, float)) else "unknown"
        strength = "СИЛЬНОЕ НАПРАВЛЕННОЕ ПРЕИМУЩЕСТВО" if assessment["status"] == "STRONG_LEAN" else "НАПРАВЛЕННОЕ ПРЕИМУЩЕСТВО"
        report = (
            "🎯 DOTA 2 · LIVE SIGNAL\n"
            f"✅ BET: {team} — победитель текущей карты\nУровень сигнала: {strength}\n"
            f"Соперник: {opponent}\n"
            f"Match ID: {match_id} · карта: {game.get('map_number') or 'не подтверждена'}\n"
            f"Игровое время: {assessment.get('game_minute'):.1f} мин · счёт: {score}\n"
            f"Преимущество команды: золото ≈ {gold:,.0f} · убийства +{kills}\n"
            f"Подтверждение: два свежих среза, интервал {gap_minutes} мин\n"
            f"Возраст текущего среза: {assessment.get('data_age_seconds')} сек\n"
            "Основание: преимущество по net worth и kills совпадает по направлению и сохраняется.\n"
            "Ограничение: оба признака получены из одного OpenDota Live-среза; модель не обучена и не откалибрована.\n"
            "Это экспериментальный сигнал-кандидат, не подтверждённая вероятность и не автоматическая ставка.\n"
            "Букмекерские данные не использовались."
        )

        delivered_for_event = 0
        for chat_id in recipients:
            recipient_key = f"{event_key}:{chat_id}"
            if store.event_was_sent(recipient_key):
                continue
            try:
                send_message(chat_id, report)
                store.mark_event_once(recipient_key, now.isoformat())
                delivered_for_event += 1
                sent_count += 1
            except Exception as exc:
                print("LIVE RULE SIGNAL delivery failed:", type(exc).__name__)

        print(
            "LIVE RULE SIGNAL:",
            match_id,
            assessment.get("status"),
            "|",
            team,
            "| delivered:",
            delivered_for_event,
        )

    return sent_count

def _send_new_map_results(snapshot: dict, store: Store, first_run: bool) -> int:
    records = snapshot.get("map_records") or []
    seen = set(store.get_state("postmatch_seen_map_ids", []))
    current_ids = {
        str(row.get("map_id"))
        for row in records
        if row.get("map_id") is not None
    }

    if first_run or store.get_state("postmatch_baseline_initialized", False) is not True:
        store.set_state("postmatch_seen_map_ids", sorted(current_ids)[-2000:])
        store.set_state("postmatch_baseline_initialized", True)
        print("POSTMATCH NOTIFICATIONS: baseline initialized; historical results are not pushed")
        return 0

    fresh = [
        row for row in records
        if row.get("map_id") is not None
        and str(row.get("map_id")) not in seen
        and row.get("map_winner")
    ]
    fresh.sort(key=lambda x: x.get("start_time") or 0)
    delivered_ids = []
    sent_count = 0

    for row in fresh[:5]:
        map_id = str(row["map_id"])
        key = f"postmatch-map:{map_id}"
        if store.event_was_sent(key):
            delivered_ids.append(map_id)
            continue

        forecast_audit = audit_map_forecast(store, row)
        payload = {
            "schema_version": 1,
            "report_type": "DOTA2_POSTMATCH_MAP_RESULT",
            "captured_at_utc": snapshot.get("captured_at_utc"),
            "source": row.get("source"),
            "match_id": map_id,
            "map_id": map_id,
            "series_id": row.get("series_id"),
            "teams": row.get("teams"),
            "tracked_teams": row.get("tracked_teams"),
            "map_winner": row.get("map_winner"),
            "radiant_win": row.get("radiant_win"),
            "duration_seconds": row.get("duration_seconds"),
            "league": row.get("league_name"),
            "quality_grade": row.get("quality_grade", "C"),
            "bookmaker_data_used": False,
            "forecast_audit": forecast_audit,
            "game_forecast_audit": forecast_audit.get("reason"),
            "probability_at_map_start": (
                forecast_audit.get("probability")
                if forecast_audit.get("prediction_available") is True
                else None
            ),
            "decision": "NOT_APPLICABLE",
        }
        path = _write_event_file("maps", f"postmatch_{map_id}.json", payload)
        if forecast_audit.get("status") == "PREMATCH_FORECAST_FOUND":
            probability = forecast_audit.get("probability") or {}
            forecast_line = (
                f"📊 Прогноз до старта: {forecast_audit.get('radiant_team')} "
                f"{float(probability.get('radiant')):.1%} / "
                f"{forecast_audit.get('dire_team')} {float(probability.get('dire')):.1%}"
            )
        elif forecast_audit.get("status") == "POST_START_BASELINE_ONLY":
            forecast_line = (
                "⚠️ Найдена оценка после начала карты; это не предматчевый прогноз "
                "и она не участвует в оценке точности."
            )
        elif forecast_audit.get("status") == "PREMATCH_ATTEMPT_BLOCKED":
            forecast_line = (
                "⏸ Предматчевое наблюдение сохранено, но числовая вероятность была заблокирована моделью: "
                f"{forecast_audit.get('forecast_status')}."
            )
        else:
            forecast_line = (
                "⚠️ Предматчевая оценка по этому Map ID не найдена в архиве. "
                "Это пропуск фиксации прогноза, а не повод пересчитывать его после результата."
            )
        caption = (
            f"🏁 НОВЫЙ РЕЗУЛЬТАТ КАРТЫ\n"
            f"⚔️ {' — '.join(row.get('teams') or [])}\n"
            f"🏆 Победитель карты: {row.get('map_winner')}\n"
            f"🆔 Map ID: {map_id} · качество: {payload['quality_grade']}\n"
            f"{forecast_line}\n"
            f"Статус аудита: {forecast_audit.get('status')}"
        )
        if _deliver(path, caption):
            store.mark_event_once(key, datetime.now(timezone.utc).isoformat())
            delivered_ids.append(map_id)
            sent_count += 1

    # Keep a rolling id window. Only successfully delivered results are added;
    # undelivered results remain eligible on the next five-minute run.
    store.set_state("postmatch_seen_map_ids", sorted(seen | set(delivered_ids))[-2000:])
    return sent_count


def _record_telegram_polling_failure(store: Store, phase: str, exc, processed: int = 0) -> int:
    """Record a Telegram outage without failing the independent Dota collection cycle."""
    now = datetime.now(timezone.utc).isoformat()
    code = getattr(exc, "code", None)
    if isinstance(exc, urllib.error.HTTPError):
        code, description, retry_after = telegram_http_error_info(exc)
    else:
        description = str(getattr(exc, "reason", "") or type(exc).__name__)
        retry_after = None
    retryable = telegram_error_is_retryable(exc, code)
    diagnostic = {
        "phase": phase,
        "error_type": type(exc).__name__,
        "http_status": code,
        "description": str(description)[:180],
        "retryable": bool(retryable),
        "retry_after_seconds": retry_after,
    }
    store.set_state("telegram_poller_status", "DEGRADED")
    store.set_state("telegram_poller_last_error", diagnostic)
    store.set_state("telegram_poller_last_error_at_utc", now)
    store.set_state("telegram_worker_heartbeat_utc", now)
    print(
        "TELEGRAM POLLING DEGRADED; DOTA COLLECTION CONTINUES:",
        json.dumps(diagnostic, ensure_ascii=False),
    )
    return processed


def poll_telegram_updates(store: Store) -> int:
    mode = os.getenv("TELEGRAM_UPDATES_MODE", "github-actions").strip().lower()
    if mode not in {"github-actions", "actions", "github"}:
        print("TELEGRAM UPDATE POLLING DISABLED:", mode, "| persistent bot owns getUpdates")
        return 0
    if not BOT_TOKEN:
        print("TELEGRAM: token missing; command polling skipped")
        store.set_state("telegram_poller_status", "UNKNOWN")
        return 0

    # Telegram is an optional control/notification channel, not a dependency of
    # match collection. A transport/API outage must not suppress the snapshot,
    # its publication, or the scheduler heartbeat.
    try:
        bot_info = telegram_call("getMe", timeout=20)
    except (urllib.error.URLError, TimeoutError, ConnectionError, RuntimeError, ValueError) as exc:
        return _record_telegram_polling_failure(store, "getMe", exc)

    bot_username = (bot_info or {}).get("username")
    print(
        "TELEGRAM BOT API: OK",
        f"@{bot_username}" if bot_username else "username unavailable",
    )

    if not store.get_state("telegram_webhook_cleared", False):
        try:
            telegram_call("deleteWebhook", {"drop_pending_updates": "false"})
            store.set_state("telegram_webhook_cleared", True)
        except (urllib.error.URLError, TimeoutError, ConnectionError, RuntimeError, ValueError) as exc:
            return _record_telegram_polling_failure(store, "deleteWebhook", exc)

    offset = int(store.get_state("telegram_update_offset", 0))
    processed = 0
    for _ in range(3):
        try:
            updates = telegram_call(
                "getUpdates",
                {
                    "offset": offset,
                    "timeout": 0,
                    "allowed_updates": json.dumps(["message", "callback_query"]),
                },
                timeout=20,
            )
        except (urllib.error.URLError, TimeoutError, ConnectionError, RuntimeError, ValueError) as exc:
            return _record_telegram_polling_failure(store, "getUpdates", exc, processed)
        if not updates:
            break
        retryable_failure = False
        for update in updates:
            update_offset = max(offset, int(update.get("update_id", 0)) + 1)
            try:
                if update.get("message"):
                    _handle_message(update["message"])
                elif update.get("callback_query"):
                    _handle_callback(update["callback_query"])
            except Exception as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    code, description, retry_after = telegram_http_error_info(exc)
                    print(
                        "Telegram update HTTP error:",
                        code,
                        description or type(exc).__name__,
                    )
                    if telegram_error_is_retryable(exc, code):
                        return _record_telegram_polling_failure(store, "update_handler", exc, processed)
                elif isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError)):
                    return _record_telegram_polling_failure(store, "update_handler", exc, processed)
                else:
                    print("Telegram update handler failed:", type(exc).__name__)
            offset = update_offset
            store.set_state("telegram_update_offset", offset)
            processed += 1
        if retryable_failure or len(updates) < 100:
            break

    now = datetime.now(timezone.utc).isoformat()
    store.set_state("telegram_poller_status", "OK")
    store.set_state("telegram_poller_last_success_at_utc", now)
    store.set_state("telegram_poller_last_error", None)
    store.set_state("telegram_worker_heartbeat_utc", now)
    print("TELEGRAM UPDATES PROCESSED:", processed)
    return processed


def run_cycle() -> dict:
    if not STATE_KEY:
        raise RuntimeError("Configure DOTA2_STATE_KEY in GitHub Actions secrets")
    if not BOT_TOKEN:
        raise RuntimeError("Configure TELEGRAM_BOT_TOKEN in GitHub Actions secrets")
    if not os.getenv("PANDASCORE_TOKEN", "").strip():
        raise RuntimeError("Configure PANDASCORE_TOKEN in GitHub Actions secrets")
    if not os.getenv("BOOTSTRAP_ADMIN_PHONE", "").strip():
        raise RuntimeError("Configure BOOTSTRAP_ADMIN_PHONE in GitHub Actions secrets")

    restored = restore_runtime_state()
    try:
        active_calibration = (
            json.loads(CALIBRATION_REPORT_PATH.read_text(encoding="utf-8"))
            if CALIBRATION_REPORT_PATH.is_file() else {}
        )
    except (OSError, ValueError, TypeError):
        active_calibration = {}
    top10_rows = (
        (active_calibration.get("team_coverage") or {}).get("teams") or []
    )
    print("HISTORICAL CALIBRATION RUNTIME:", json.dumps({
        "model_status": active_calibration.get("model_status", "NOT_FOUND"),
        "numeric_probabilities_allowed": active_calibration.get("numeric_probabilities_allowed", False),
        "trained_at_utc": active_calibration.get("trained_at_utc"),
        "history_complete": active_calibration.get("history_complete", False),
        "historical_top10_count": len(top10_rows),
        "historical_top10_names": [
            row.get("name") for row in top10_rows if isinstance(row, dict)
        ],
        "source_artifact_id": active_calibration.get("source_artifact_id"),
    }, ensure_ascii=False))
    store = Store()
    now = datetime.now(timezone.utc)
    print("CYCLE CAPTURE START:", now.isoformat())

    # SnapshotCollector refreshes PandaScore fixtures and fetches OpenDota data.
    snapshot, snapshot_path = SnapshotCollector().build()
    print("SNAPSHOT:", snapshot_path)
    print("SOURCES:", json.dumps(snapshot.get("source_health", {}), ensure_ascii=False))
    
    telegram_mode = os.getenv("TELEGRAM_UPDATES_MODE", "github-actions").strip().lower()
    telegram_updates = poll_telegram_updates(store)
    if telegram_mode in {"render", "worker", "external"}:
        # The persistent worker owns Telegram polling and live/prematch delivery.
        # GitHub Actions remains a data snapshot runner; this prevents competing
        # getUpdates consumers and duplicate Telegram notifications.
        live_sent = 0
        rule_signals_sent = 0
        prematch_sent = 0
        postmatch_sent = 0
        print("TELEGRAM DELIVERY OWNED BY PERSISTENT WORKER; GitHub notification delivery skipped")
    else:
        live_sent = _send_live_observations(snapshot, store)
        rule_signals_sent = _send_live_rule_signals(snapshot, store)
        prematch_sent = _send_prematch_events(snapshot, store)
        postmatch_sent = _send_new_map_results(snapshot, store, first_run=not restored)

    result = {
        "captured_at_utc": snapshot.get("captured_at_utc"),
        "snapshot_path": str(snapshot_path),
        "series_fixtures": len(snapshot.get("series_fixtures") or []),
        "historical_maps": len(snapshot.get("map_records") or []),
        "live_games": len(snapshot.get("live_games") or []),
        "live_notifications": live_sent,
        "rule_signals_sent": rule_signals_sent,
        "rule_engine_mode": "rule_based_no_openai_api",
        "prematch_notifications": prematch_sent,
        "postmatch_notifications": postmatch_sent,
        "telegram_updates_processed": telegram_updates,
        "bookmaker_data_used": False,
        "bet_decision": (snapshot.get("decision") or {}).get("series", "WAIT"),
        "recommended_team": (snapshot.get("decision") or {}).get("recommended_team"),
        "market": (snapshot.get("decision") or {}).get("market"),
    }
    print("CYCLE SUMMARY:", json.dumps(result, ensure_ascii=False))
    return result


def main():
    error = None
    cycle_succeeded = False
    try:
        run_cycle()
        cycle_succeeded = True
    except Exception as exc:
        error = exc
        print("GITHUB SCHEDULER ERROR:", type(exc).__name__, str(exc)[:300])

    if cycle_succeeded and os.getenv("CHATGPT_BRIDGE_ENABLED", "").strip().lower() in {"1", "true", "yes"}:
        try:
            from .bridge_delivery import deliver_analysis

            analysis_path = Path(os.getenv("CHATGPT_ANALYSIS_PATH", "bridge/latest_analysis.json"))
            bridge_result = deliver_analysis(analysis_path)
            print("CHATGPT BRIDGE DELIVERY:", json.dumps(bridge_result, ensure_ascii=False))
        except Exception as bridge_exc:
            # Bridge delivery must not invalidate an otherwise successful data
            # collection cycle. The next scheduled run will retry the report.
            print("CHATGPT BRIDGE ERROR:", type(bridge_exc).__name__, str(bridge_exc)[:200])

    if cycle_succeeded:
        try:
            save_runtime_state()
        except Exception as state_exc:
            print("RUNTIME STATE SAVE ERROR:", type(state_exc).__name__)
            if error is None:
                error = state_exc
    else:
        # Keep the last known-good artifact. Never replace it with an empty
        # or partial state archive after a failed restore/collection cycle.
        print("RUNTIME STATE SAVE SKIPPED: cycle failed; last good artifact preserved")

    if error is not None:
        raise error


if __name__ == "__main__":
    main()
