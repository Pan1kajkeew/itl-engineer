"""Read-only audit of pinned production Actions artifacts.

The audit downloads immutable GitHub Actions artifacts, decrypts runtime state only
inside an ephemeral runner, inventories the extracted payload, and exercises the
restore journal against a temporary target. It never writes to production paths,
updates or deletes Actions artifacts, or emits decrypted payload contents.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import shutil
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from . import github_runner, historical_integrity, restore_journal
from .checkpoint_manifest import MANIFEST_MEMBER, validate_checkpoint_manifest
from .sqlite_db import checkpoint_sqlite, connect_sqlite
from .store import SCHEMA_VERSION, migrate_schema


API_ROOT = "https://api.github.com"
MAX_ARTIFACT_BYTES = 1024 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
CHUNK_SIZE = 8 * 1024 * 1024


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            old_host = urllib.parse.urlsplit(req.full_url).netloc.lower()
            new_host = urllib.parse.urlsplit(newurl).netloc.lower()
            if old_host != new_host:
                for header in ("Authorization", "Proxy-Authorization", "X-GitHub-Api-Version"):
                    redirected.remove_header(header)
        return redirected


class AuditFailure(RuntimeError):
    def __init__(self, stage: str, error_type: str):
        super().__init__(f"{stage}:{error_type}")
        self.stage = stage
        self.error_type = error_type


def _stage(stage: str, operation):
    try:
        return operation()
    except AuditFailure:
        raise
    except Exception as exc:
        raise AuditFailure(stage, type(exc).__name__) from exc


def _opener():
    return urllib.request.build_opener(_SafeRedirectHandler())


def _api_json(url: str, token: str) -> dict:
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "Dota2ty-ReadOnly-Audit",
        },
    )
    with _opener().open(request, timeout=60) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("GitHub API response is not an object")
    return payload


def _download_artifact(
    repository: str,
    artifact_id: int | None,
    expected_name: str,
    token: str,
    destination: Path,
) -> dict:
    listing = _api_json(f"{API_ROOT}/repos/{repository}/actions/artifacts?per_page=100", token)
    candidates = [
        item for item in listing.get("artifacts", [])
        if item.get("name") == expected_name and not item.get("expired")
    ]
    if artifact_id is not None:
        candidates = [item for item in candidates if int(item.get("id", -1)) == artifact_id]
    else:
        candidates.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)

    selected = None
    selected_run = None
    for candidate in candidates:
        workflow_run = candidate.get("workflow_run") or {}
        run_id = int(workflow_run.get("id") or 0)
        if not run_id or workflow_run.get("head_branch") != "main":
            continue
        run = _api_json(f"{API_ROOT}/repos/{repository}/actions/runs/{run_id}", token)
        if (
            run.get("head_branch") == "main"
            and run.get("conclusion") == "success"
            and run.get("status") == "completed"
            and run.get("head_sha") == workflow_run.get("head_sha")
        ):
            selected, selected_run = candidate, run
            break
    if selected is None or selected_run is None:
        raise ValueError("No matching non-expired successful main-branch artifact is available")

    size = int(selected.get("size_in_bytes") or 0)
    if size <= 0 or size > MAX_ARTIFACT_BYTES:
        raise ValueError("Artifact size is outside the configured safety limit")

    selected_id = int(selected["id"])
    url = f"{API_ROOT}/repos/{repository}/actions/artifacts/{selected_id}/zip"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "Dota2ty-ReadOnly-Audit",
        },
    )
    digest = hashlib.sha256()
    total = 0
    with _opener().open(request, timeout=120) as response, destination.open("wb") as output:
        while True:
            chunk = response.read(CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARTIFACT_BYTES:
                raise ValueError("Downloaded artifact exceeds the configured safety limit")
            digest.update(chunk)
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())
    if total != size:
        raise ValueError("Downloaded artifact size differs from GitHub metadata")
    return {
        "artifact_id": selected_id,
        "name": selected["name"],
        "size_bytes": total,
        "sha256": digest.hexdigest(),
        "created_at": selected.get("created_at"),
        "workflow_run_id": int((selected.get("workflow_run") or {}).get("id") or 0),
        "workflow_head_sha": selected_run.get("head_sha"),
        "workflow_conclusion": selected_run.get("conclusion"),
    }

def _safe_member_path(name: str) -> PurePosixPath:
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError("Archive contains an invalid member path")
    raw_parts = name.split("/")
    path = PurePosixPath(name)
    if name.startswith("/") or any(part in {"", ".", ".."} for part in raw_parts):
        raise ValueError("Archive contains an unsafe member path")
    return path


def _extract_zip_bytes(payload: bytes, destination: Path) -> dict:
    destination.mkdir(parents=True, exist_ok=True)
    total = 0
    names: list[str] = []
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        bad_member = archive.testzip()
        if bad_member is not None:
            raise ValueError("ZIP CRC validation failed")
        infos = archive.infolist()
        names = [item.filename for item in infos if not item.is_dir()]
        duplicates = [name for name, count in collections.Counter(names).items() if count > 1]
        if duplicates:
            raise ValueError("Archive contains duplicate member paths")
        extracted = []
        for info in infos:
            if info.is_dir():
                continue
            relative = _safe_member_path(info.filename)
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ValueError("Archive contains a symbolic link")
            total += int(info.file_size)
            if total > MAX_UNCOMPRESSED_BYTES:
                raise ValueError("Archive exceeds the configured uncompressed size limit")
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with archive.open(info, "r") as source, target.open("xb") as output:
                while True:
                    chunk = source.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > info.file_size:
                        raise ValueError("Archive member exceeds its declared size")
                    output.write(chunk)
            if written != info.file_size:
                raise ValueError("Archive member size does not match its directory entry")
            extracted.append({
                "name": relative.as_posix(),
                "size_bytes": written,
                "sha256": _sha256_file(target),
            })
    return {
        "member_count": len(extracted),
        "uncompressed_bytes": total,
        "members": extracted,
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_summary(root: Path) -> dict:
    manifest = historical_integrity.build_manifest(root)
    summary = manifest["inventory_summary"]
    if summary["unreadable_count"] or summary["parse_failure_count"]:
        raise ValueError("Read-only historical inventory reported unreadable or malformed files")
    return manifest


def _validate_calibration_payload(history: dict, model: dict, report: dict) -> dict:
    matches = history.get("matches") if isinstance(history, dict) else None
    if not isinstance(matches, list):
        raise ValueError("Historical calibration archive has no matches array")
    ids = []
    missing_ids = 0
    timestamps = []
    for row in matches:
        if not isinstance(row, dict) or row.get("match_id") in (None, ""):
            missing_ids += 1
        else:
            ids.append(str(row["match_id"]))
        value = row.get("start_time") if isinstance(row, dict) else None
        if isinstance(value, (int, float)):
            timestamps.append(float(value))
    duplicate_count = len(ids) - len(set(ids))
    dataset = report.get("dataset") or {}
    samples = report.get("sample_counts") or {}
    if history.get("history_complete") is not True or report.get("history_complete") is not True:
        raise ValueError("Historical calibration report does not mark history complete")
    if report.get("model_status") != "CALIBRATED":
        raise ValueError("Historical calibration report does not mark the model calibrated")
    if report.get("blockers") or report.get("failed_quality_gates"):
        raise ValueError("Historical calibration report contains blockers or failed gates")
    if missing_ids or duplicate_count:
        raise ValueError("Historical map history has missing or duplicate match IDs")
    if int(dataset.get("unique_map_count", -1)) != len(matches):
        raise ValueError("Historical map count does not reconcile with the calibration report")
    if int(dataset.get("conflicting_match_ids_dropped", -1)) != 0:
        raise ValueError("Calibration report records conflicting match IDs")
    if int(samples.get("total", -1)) != sum(
        int(samples.get(key, -1)) for key in ("train", "calibration", "test")
    ):
        raise ValueError("Calibration split counts do not reconcile")
    for key in ("train", "calibration", "test"):
        if int(model.get(f"{key}_match_ids", -1)) != int(samples.get(key, -2)):
            raise ValueError("Calibration model split counts do not match the report")
    if model.get("feature_names") != report.get("features"):
        raise ValueError("Calibration model features do not match the report")
    checks = report.get("quality_check_results") or {}
    if not checks or any(not isinstance(item, dict) or item.get("passed") is not True for item in checks.values()):
        raise ValueError("One or more historical calibration quality checks did not pass")
    return {
        "history_record_count": len(matches),
        "unique_match_id_count": len(set(ids)),
        "missing_match_id_count": missing_ids,
        "duplicate_match_id_count": duplicate_count,
        "earliest_match_utc": (
            dt.datetime.fromtimestamp(min(timestamps), dt.timezone.utc).isoformat()
            if timestamps else None
        ),
        "latest_match_utc": (
            dt.datetime.fromtimestamp(max(timestamps), dt.timezone.utc).isoformat()
            if timestamps else None
        ),
        "history_complete": True,
        "model_status": report["model_status"],
        "sample_counts": {
            key: int(samples[key]) for key in ("total", "train", "calibration", "test")
        },
        "quality_checks_passed": len(checks),
        "failed_quality_gates": [],
    }


def _audit_calibration_artifact(artifact_path: Path, artifact_meta: dict, root: Path) -> dict:
    extraction = _stage("calibration_zip_extract_and_crc", lambda: _extract_zip_bytes(artifact_path.read_bytes(), root))
    expected = {
        "historical/top10_map_history.json.gz",
        "calibration/model.json",
        "calibration/report.json",
    }
    names = {item["name"] for item in extraction["members"]}
    if names != expected:
        raise ValueError("Historical calibration artifact members differ from the expected contract")
    history = _stage("calibration_history_gzip_json", lambda: json.loads(gzip.decompress((root / "historical/top10_map_history.json.gz").read_bytes())))
    model = _stage("calibration_model_json", lambda: json.loads((root / "calibration/model.json").read_text(encoding="utf-8")))
    report = _stage("calibration_report_json", lambda: json.loads((root / "calibration/report.json").read_text(encoding="utf-8")))
    if not all(isinstance(item, dict) for item in (history, model, report)):
        raise ValueError("Historical calibration members must contain JSON objects")
    semantic = _stage("calibration_semantic_reconciliation", lambda: _validate_calibration_payload(history, model, report))
    manifest = _stage("calibration_readonly_inventory", lambda: _manifest_summary(root))
    return {
        "status": "PASS",
        "artifact": artifact_meta,
        "archive": {
            "crc": "PASS",
            "duplicate_members": 0,
            "member_count": extraction["member_count"],
            "uncompressed_bytes": extraction["uncompressed_bytes"],
            "files": extraction["members"],
        },
        "inventory": manifest["inventory_summary"],
        "semantic": semantic,
        "calibration_report": {
            "schema_version": report.get("schema_version"),
            "trained_at_utc": report.get("trained_at_utc"),
            "training_period": report.get("training_period"),
            "metrics": {
                key: {
                    metric: value
                    for metric, value in (report.get("metrics", {}).get(key) or {}).items()
                    if metric in {"count", "brier_score", "log_loss", "ece_10_bins", "accuracy_at_50pct"}
                }
                for key in ("uncalibrated_holdout", "calibrated_holdout")
            },
        },
    }


def _json_members_validate(root: Path, member_names: set[str]) -> None:
    for name in sorted(member_names):
        if name.endswith(".json"):
            payload = json.loads((root / name).read_text(encoding="utf-8"))
            if not isinstance(payload, (dict, list)):
                raise ValueError("Runtime JSON member has an unsupported root type")



def _audit_isolated_schema_migration(database_path: Path, source_table_counts: dict) -> dict:
    """Apply V9 schema migrations only to the disposable restored database copy."""
    before_counts = {}
    with _stage("isolated_sqlite_connect_and_policy", lambda: connect_sqlite(database_path)) as db:
        policy = {
            "journal_mode": str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower(),
            "busy_timeout_ms": int(db.execute("PRAGMA busy_timeout").fetchone()[0]),
            "foreign_keys": int(db.execute("PRAGMA foreign_keys").fetchone()[0]),
            "synchronous": int(db.execute("PRAGMA synchronous").fetchone()[0]),
        }
        version_before = int(db.execute("PRAGMA user_version").fetchone()[0])
        tables = [
            str(row[0]) for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            before_counts[table] = int(db.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
        if before_counts != source_table_counts:
            raise ValueError("Isolated pre-migration table counts differ from the restored source")

        migrated_version = _stage("isolated_schema_migration", lambda: migrate_schema(db))
        repeated_version = _stage("isolated_schema_migration_idempotency", lambda: migrate_schema(db))
        after_tables = [
            str(row[0]) for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        after_counts = {}
        for table in after_tables:
            quoted = '"' + table.replace('"', '""') + '"'
            after_counts[table] = int(db.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
        integrity = db.execute("PRAGMA integrity_check").fetchone()
        fk_rows = db.execute("PRAGMA foreign_key_check").fetchall()

    preserved = all(after_counts.get(name) == count for name, count in before_counts.items())
    if not preserved:
        raise ValueError("Schema migration changed pre-existing table row counts")
    if migrated_version != SCHEMA_VERSION or repeated_version != SCHEMA_VERSION:
        raise ValueError("Schema migration did not converge idempotently")
    if after_counts.get("opendota_match_details") != 0:
        raise ValueError("New OpenDota ledger table has unexpected rows")
    if integrity != ("ok",) or fk_rows:
        raise ValueError("SQLite integrity or foreign-key validation failed after migration")

    checkpoint = _stage("isolated_wal_checkpoint_truncate", lambda: checkpoint_sqlite(database_path, mode="TRUNCATE"))
    try:
        post_checkpoint = github_runner._validate_sqlite_database(
            database_path.read_bytes(), "post-migration isolated checkpoint"
        )
    except RuntimeError as exc:
        message = str(exc).lower()
        if "integrity_check failed" in message:
            code = "IntegrityCheckFailed"
        elif "foreign_key_check failed" in message:
            code = "ForeignKeyCheckFailed"
        elif "database is empty" in message:
            code = f"SQLiteDatabaseEmpty_size_{database_path.stat().st_size}"
        elif "invalid sqlite database" in message:
            code = "DeserializeDatabaseError"
        else:
            code = "SQLiteRuntimeValidationError"
        raise AuditFailure("isolated_post_checkpoint_integrity", code) from exc
    if post_checkpoint["integrity"] != "ok" or post_checkpoint["foreign_key_violations"] != 0:
        raise ValueError("Post-migration checkpoint failed SQLite integrity validation")

    return {
        "status": "PASS",
        "scope": "isolated temporary restore copy only",
        "user_version_before": version_before,
        "user_version_after": migrated_version,
        "supported_schema_version": SCHEMA_VERSION,
        "migration_idempotency": "PASS",
        "preexisting_table_row_counts_preserved": True,
        "preexisting_table_count": len(before_counts),
        "new_opendota_match_details_rows": after_counts.get("opendota_match_details", 0),
        "sqlite_connection_policy": policy,
        "wal_checkpoint_truncate": {
            "busy": checkpoint[0],
            "log_frames": checkpoint[1],
            "checkpointed_frames": checkpoint[2],
            "status": "PASS",
        },
        "post_checkpoint_integrity": post_checkpoint["integrity"],
        "post_checkpoint_foreign_key_violations": post_checkpoint["foreign_key_violations"],
    }

def _audit_runtime_artifact(
    artifact_path: Path, artifact_meta: dict, root: Path, restore_root: Path
) -> dict:
    def read_outer():
        with zipfile.ZipFile(artifact_path) as outer:
            bad_member = outer.testzip()
            if bad_member is not None:
                raise ValueError("Outer runtime artifact ZIP CRC validation failed")
            names = [item.filename for item in outer.infolist() if not item.is_dir()]
            if names != ["runtime-state.enc"]:
                raise ValueError("Runtime artifact does not contain exactly runtime-state.enc")
            return outer.read("runtime-state.enc")
    encrypted = _stage("runtime_outer_zip_crc_and_member_contract", read_outer)

    if encrypted.startswith(github_runner.RUNTIME_STATE_MAGIC):
        source_format = "AES_256_GCM_V2"
    elif encrypted.startswith(b"gAAAA"):
        source_format = "FERNET_LEGACY"
    else:
        raise ValueError("Runtime artifact has an unknown encryption envelope")

    plaintext = _stage("runtime_envelope_decrypt", lambda: github_runner._decrypt_runtime_state(encrypted))
    if not plaintext:
        raise ValueError("Decrypted runtime archive is empty")
    extraction = _stage("runtime_inner_zip_crc_and_safe_extract", lambda: _extract_zip_bytes(plaintext, root))
    all_names = {item["name"] for item in extraction["members"]}
    required = {"dota2.sqlite3", "fixtures.json", "latest.json"}
    optional = {
        github_runner.HISTORY_FILENAME,
        github_runner.MODEL_FILENAME,
        github_runner.REPORT_FILENAME,
        github_runner.SERIES_PLAYER_HISTORY_FILENAME,
        github_runner.SERIES_MODEL_FILENAME,
        github_runner.SERIES_REPORT_FILENAME,
    }
    missing = required - all_names
    if missing:
        raise ValueError("Runtime archive is missing required members")

    manifest_path = root / MANIFEST_MEMBER
    manifest_bytes = manifest_path.read_bytes() if manifest_path.is_file() else None
    member_names = all_names - ({MANIFEST_MEMBER} if manifest_bytes is not None else set())
    unknown = member_names - (required | optional)
    selected_names = member_names if manifest_bytes is not None else member_names & (required | optional)
    restored_files = {name: (root / name).read_bytes() for name in sorted(selected_names)}

    manifest_status = "LEGACY_UNVERIFIED"
    if manifest_bytes is not None:
        validate_checkpoint_manifest(
            manifest_bytes,
            restored_files,
            required_members=required,
            optional_members=optional,
        )
        if unknown:
            raise ValueError("Manifest checkpoint contains unsupported runtime members")
        manifest_status = "VERIFIED"

    db_metrics = _stage("runtime_sqlite_integrity_and_foreign_keys", lambda: github_runner._validate_sqlite_database(
        restored_files["dota2.sqlite3"], "read-only production artifact"
    ))
    _stage("runtime_json_member_validation", lambda: _json_members_validate(root, selected_names))
    source_inventory = _stage("runtime_readonly_historical_inventory", lambda: _manifest_summary(root))

    # Re-encrypt the actual decrypted production payload using the V9 AES-GCM
    # writer, then authenticate/decrypt it again. No key or plaintext is logged.
    aesgcm_roundtrip = _stage("aesgcm_encrypt_actual_runtime_payload", lambda: github_runner._encrypt_runtime_state(plaintext))
    if not aesgcm_roundtrip.startswith(github_runner.RUNTIME_STATE_MAGIC):
        raise ValueError("AES-GCM writer did not emit the v2 envelope")
    aesgcm_plaintext = _stage("aesgcm_decrypt_actual_runtime_payload", lambda: github_runner._decrypt_runtime_state(aesgcm_roundtrip))
    if hashlib.sha256(aesgcm_plaintext).digest() != hashlib.sha256(plaintext).digest():
        raise ValueError("AES-GCM round-trip changed the production payload")
    tampered_aesgcm = bytearray(aesgcm_roundtrip)
    tampered_aesgcm[-1] ^= 1
    try:
        github_runner._decrypt_runtime_state(bytes(tampered_aesgcm))
    except Exception:
        aesgcm_tamper_rejected = True
    else:
        aesgcm_tamper_rejected = False
    if not aesgcm_tamper_rejected:
        raise ValueError("AES-GCM accepted a tampered authentication tag")

    restore_root.mkdir(parents=True, exist_ok=True)
    destinations = {name: restore_root / name for name in restored_files}
    journal = restore_root.parent / ".production-readonly-audit.restore-journal.json"
    selected_source_root = restore_root.parent / "selected-source"
    selected_source_root.mkdir(parents=True, exist_ok=True)
    for name, payload in restored_files.items():
        target = selected_source_root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    source_selected_manifest = _stage("runtime_selected_source_inventory", lambda: _manifest_summary(selected_source_root))

    def validate_installed_generation():
        for name, expected_bytes in restored_files.items():
            actual = destinations[name].read_bytes()
            if hashlib.sha256(actual).digest() != hashlib.sha256(expected_bytes).digest():
                raise ValueError("Isolated restore byte verification failed")
        github_runner._validate_sqlite_database(
            destinations["dota2.sqlite3"].read_bytes(), "isolated production-like restore"
        )
        _json_members_validate(restore_root, selected_names)
        if manifest_bytes is not None:
            validate_checkpoint_manifest(
                manifest_bytes,
                {name: destinations[name].read_bytes() for name in restored_files},
                required_members=required,
                optional_members=optional,
            )
        installed_manifest = _manifest_summary(restore_root)
        if installed_manifest["data_fingerprint"] != source_selected_manifest["data_fingerprint"]:
            raise ValueError("Isolated restore logical inventory fingerprint mismatch")

    generation_id = _stage("runtime_isolated_restore_transaction", lambda: restore_journal.atomic_restore_files(
        restored_files,
        destinations,
        journal_path=journal,
        post_install_validator=validate_installed_generation,
    ))
    if journal.exists():
        raise ValueError("Restore journal remained after successful isolated restore")
    recovery_noop = restore_journal.recover_pending_restore(journal)
    if recovery_noop != "NO_PENDING_RESTORE":
        raise ValueError("Post-restore journal recovery was not an idempotent no-op")
    schema_migration = _stage(
        "isolated_v9_schema_migration_and_wal_checkpoint",
        lambda: _audit_isolated_schema_migration(
            destinations["dota2.sqlite3"], db_metrics["table_counts"]
        ),
    )

    return {
        "status": "PASS",
        "artifact": artifact_meta,
        "source_encryption_format": source_format,
        "legacy_fernet_decrypt": "PASS" if source_format == "FERNET_LEGACY" else "NOT_APPLICABLE",
        "actual_aesgcm_artifact_found": source_format == "AES_256_GCM_V2",
        "aesgcm_rewrap_roundtrip_of_actual_payload": "PASS",
        "aesgcm_tamper_rejected": "PASS",
        "decrypted_archive": {
            "crc": "PASS",
            "member_count": extraction["member_count"],
            "uncompressed_bytes": extraction["uncompressed_bytes"],
            "checkpoint_manifest": manifest_status,
            "required_members": sorted(required),
            "optional_members_present": sorted(member_names & optional),
            "unknown_legacy_members_ignored_by_current_restore_contract": sorted(unknown) if manifest_bytes is None else [],
            "files": source_inventory["files"],
            "inventory": source_inventory["inventory_summary"],
        },
        "sqlite": {
            "integrity": db_metrics["integrity"],
            "foreign_key_violations": db_metrics["foreign_key_violations"],
            "table_counts": db_metrics["table_counts"],
        },
        "isolated_restore": {
            "status": "PASS",
            "generation_id": generation_id,
            "restored_file_count": len(restored_files),
            "byte_and_logical_fingerprint": "PASS",
            "post_install_sqlite_validation": "PASS",
            "journal_cleanup": "PASS",
            "repeated_recovery": recovery_noop,
        },
        "isolated_schema_compatibility": schema_migration,
    }


def run_audit(repository: str, runtime_artifact_id: int | None, calibration_artifact_id: int | None) -> dict:
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is required")
    if not os.getenv("DOTA2_STATE_KEY", "").strip():
        raise RuntimeError("DOTA2_STATE_KEY is not configured")

    with tempfile.TemporaryDirectory(prefix="dota2ty-readonly-production-audit-") as temporary:
        root = Path(temporary)
        runtime_zip = root / "runtime-artifact.zip"
        calibration_zip = root / "calibration-artifact.zip"

        runtime_meta = _stage("runtime_artifact_metadata_and_download", lambda: _download_artifact(
            repository, runtime_artifact_id, "dota2-runtime-state", token, runtime_zip
        ))
        calibration_meta = _stage("calibration_artifact_metadata_and_download", lambda: _download_artifact(
            repository, calibration_artifact_id, "dota2-historical-calibration", token, calibration_zip
        ))

        calibration_result = _stage("calibration_artifact_semantic_audit", lambda: _audit_calibration_artifact(
            calibration_zip, calibration_meta, root / "calibration"
        ))
        runtime_result = _stage("runtime_artifact_decrypt_inventory_and_restore", lambda: _audit_runtime_artifact(
            runtime_zip,
            runtime_meta,
            root / "runtime-source",
            root / "isolated-restore",
        ))
        return {
            "status": "PASS",
            "audit_mode": "READ_ONLY_PRODUCTION_ARTIFACTS_PLUS_ISOLATED_RESTORE",
            "repository": repository,
            "audited_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "production_paths_modified": False,
            "actions_artifacts_modified_or_deleted": False,
            "decrypted_payload_or_secret_emitted": False,
            "runtime": runtime_result,
            "historical_calibration": calibration_result,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY", ""))
    parser.add_argument("--runtime-artifact-id", type=int, default=None)
    parser.add_argument("--calibration-artifact-id", type=int, default=None)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        report = run_audit(args.repository, args.runtime_artifact_id, args.calibration_artifact_id)
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, sort_keys=True, indent=2))
        return 0
    except AuditFailure as exc:
        failure = {"status": "FAILED", "stage": exc.stage, "error_type": exc.error_type}
        print(json.dumps(failure, sort_keys=True))
        return 1
    except Exception as exc:
        # Never emit exception messages from crypto, archive, or API operations.
        failure = {"status": "FAILED", "stage": "unclassified", "error_type": type(exc).__name__}
        print(json.dumps(failure, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
