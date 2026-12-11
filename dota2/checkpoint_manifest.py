"""Versioned, deterministic integrity contract embedded in encrypted runtime checkpoints."""
from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Mapping

MANIFEST_MEMBER = "dota2ty-checkpoint-manifest.json"
MANIFEST_FORMAT_VERSION = 2


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _manifest_fingerprint(document: dict) -> str:
    stable = {key: value for key, value in document.items() if key not in {"manifest_fingerprint", "created_at_utc"}}
    return _sha256(_canonical(stable))


def _validate_member_name(name: str) -> None:
    # Validate the raw POSIX path before PurePosixPath can normalize away
    # empty or "." segments (for example "history//matches.json").
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError(f"Unsafe checkpoint member path: {name!r}")
    if name.startswith("/") or "\\" in name:
        raise ValueError(f"Unsafe checkpoint member path: {name!r}")
    raw_parts = name.split("/")
    if any(part in {"", ".", ".."} for part in raw_parts):
        raise ValueError(f"Unsafe checkpoint member path: {name!r}")
    path = PurePosixPath(name)
    if path.is_absolute():
        raise ValueError(f"Unsafe checkpoint member path: {name!r}")


def _sqlite_metadata(payload: bytes, name: str) -> dict:
    db = sqlite3.connect(":memory:")
    try:
        db.deserialize(payload)
        integrity = db.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise ValueError(f"SQLite integrity_check failed: {name}")
        fk = db.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            raise ValueError(f"SQLite foreign_key_check failed: {name}")
        tables = [
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        schema = db.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        table_counts = {}
        logical = hashlib.sha256()
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            columns = db.execute(f"PRAGMA table_info({quoted})").fetchall()
            names = [row[1] for row in columns]
            primary = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
            order = primary or names
            order_sql = ", ".join('"' + col.replace('"', '""') + '"' for col in order)
            query = f"SELECT * FROM {quoted}" + (f" ORDER BY {order_sql}" if order_sql else "")
            count = 0
            for row in db.execute(query):
                normalized = [
                    {"blob_hex": value.hex()} if isinstance(value, bytes) else value
                    for value in row
                ]
                logical.update(_canonical([table, normalized]))
                logical.update(b"\n")
                count += 1
            table_counts[table] = count
        return {
            "integrity_check": "ok",
            "foreign_key_check": "empty",
            "schema_fingerprint": _sha256(_canonical(schema)),
            "table_counts": table_counts,
            "logical_row_digest": logical.hexdigest(),
            "wal_shm_state": "standalone_backup_no_sidecars",
        }
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Invalid SQLite checkpoint member: {name}") from exc
    finally:
        db.close()


def _validate_payload(name: str, payload: bytes) -> tuple[str, dict | None]:
    if name.endswith((".sqlite", ".sqlite3", ".db")) or payload.startswith(b"SQLite format 3\x00"):
        return "SQLITE_VERIFIED", _sqlite_metadata(payload, name)
    if name.endswith(".json.gz") or payload.startswith(b"\x1f\x8b"):
        try:
            raw = gzip.decompress(payload)
        except (OSError, EOFError) as exc:
            raise ValueError(f"Invalid GZIP checkpoint member: {name}") from exc
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid GZIP/JSON checkpoint member: {name}") from exc
        if not isinstance(value, (dict, list)):
            raise ValueError(f"Invalid JSON root in checkpoint member: {name}")
        return "GZIP_JSON_VERIFIED", {"decompressed_sha256": _sha256(raw), "record_count": len(value) if isinstance(value, list) else None}
    if name.endswith(".json"):
        try:
            value = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON checkpoint member: {name}") from exc
        if not isinstance(value, (dict, list)):
            raise ValueError(f"Invalid JSON root in checkpoint member: {name}")
        return "JSON_VERIFIED", {"record_count": len(value) if isinstance(value, list) else None}
    return "HASH_ONLY", None


def build_checkpoint_manifest(
    members: Mapping[str, bytes],
    *,
    generation_id: str,
    project_git_sha: str | None = None,
    required_members: set[str] | None = None,
    optional_members: set[str] | None = None,
) -> bytes:
    required = set(required_members or ())
    optional = set(optional_members or ())
    if not generation_id:
        raise ValueError("Checkpoint generation_id is required")
    if MANIFEST_MEMBER in members:
        raise ValueError("Manifest cannot include itself")
    for name in members:
        _validate_member_name(name)
    available = set(members)
    missing_required = sorted(required - available)
    if missing_required:
        raise ValueError("Required checkpoint members missing: " + ", ".join(missing_required))
    entries = []
    for name in sorted(members):
        payload = members[name]
        if not isinstance(payload, bytes):
            raise TypeError(f"Checkpoint member {name!r} must be bytes")
        status, metadata = _validate_payload(name, payload)
        entry = {
            "relative_path": name,
            "file_size": len(payload),
            "sha256": _sha256(payload),
            "file_type": (
                "sqlite" if status == "SQLITE_VERIFIED" else
                "gzip" if status == "GZIP_JSON_VERIFIED" else
                "json" if status == "JSON_VERIFIED" else
                "zip" if payload.startswith(b"PK\x03\x04") else
                "unknown"
            ),
            "verification_status": status,
        }
        if metadata is not None:
            entry["logical_metadata"] = metadata
        entries.append(entry)
    missing_optional = sorted(optional - available)
    document = {
        "manifest_format_version": MANIFEST_FORMAT_VERSION,
        "archive_format_version": 2,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "project_git_sha": project_git_sha or "unknown",
        "generation_id": generation_id,
        "required_members": sorted(required),
        "optional_members": sorted(optional),
        "missing_optional_members": missing_optional,
        "completeness_status": "PARTIAL_OPTIONAL_ARTIFACTS_MISSING" if missing_optional else "COMPLETE",
        "inventory_summary": {
            "file_count": len(entries),
            "total_bytes": sum(item["file_size"] for item in entries),
            "unknown_count": sum(item["file_type"] == "unknown" for item in entries),
        },
        "files": entries,
        "data_fingerprint": _sha256(_canonical(entries)),
    }
    document["manifest_fingerprint"] = _manifest_fingerprint(document)
    return _canonical(document)


def validate_checkpoint_manifest(
    manifest_bytes: bytes,
    members: Mapping[str, bytes],
    *,
    required_members: set[str],
    optional_members: set[str],
) -> dict:
    try:
        document = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Checkpoint manifest is not valid UTF-8 JSON") from exc
    if not isinstance(document, dict) or document.get("manifest_format_version") != MANIFEST_FORMAT_VERSION:
        raise ValueError("Unsupported checkpoint manifest version")
    entries = document.get("files")
    if not isinstance(entries, list):
        raise ValueError("Checkpoint manifest files must be an array")
    names = [entry.get("relative_path") for entry in entries if isinstance(entry, dict)]
    if len(names) != len(entries) or any(not isinstance(name, str) for name in names):
        raise ValueError("Checkpoint manifest contains invalid paths")
    if len(names) != len(set(names)):
        raise ValueError("Checkpoint manifest contains duplicate paths")
    if document.get("manifest_fingerprint") != _manifest_fingerprint(document):
        raise ValueError("Checkpoint manifest fingerprint mismatch")
    if document.get("data_fingerprint") != _sha256(_canonical(entries)):
        raise ValueError("Checkpoint manifest data fingerprint mismatch")
    if not isinstance(document.get("generation_id"), str) or not document["generation_id"]:
        raise ValueError("Checkpoint generation_id is missing")
    available = set(members)
    missing_required = sorted(required_members - available)
    if missing_required:
        raise ValueError("Required checkpoint members missing: " + ", ".join(missing_required))
    if set(names) != available:
        raise ValueError("Checkpoint manifest inventory does not match archive members")
    for entry in entries:
        name = entry["relative_path"]
        _validate_member_name(name)
        payload = members[name]
        if entry.get("file_size") != len(payload) or entry.get("sha256") != _sha256(payload):
            raise ValueError(f"Checkpoint member integrity mismatch: {name}")
        status, metadata = _validate_payload(name, payload)
        if entry.get("verification_status") != status or entry.get("logical_metadata") != metadata:
            raise ValueError(f"Checkpoint member validation metadata mismatch: {name}")
    missing_optional = sorted(optional_members - available)
    if missing_optional != sorted(document.get("missing_optional_members", [])):
        raise ValueError("Checkpoint optional-member completeness mismatch")
    expected_status = "PARTIAL_OPTIONAL_ARTIFACTS_MISSING" if missing_optional else "COMPLETE"
    if document.get("completeness_status") != expected_status:
        raise ValueError("Checkpoint completeness status mismatch")
    return {
        "generation_id": document["generation_id"],
        "completeness_status": expected_status,
        "missing_optional_members": missing_optional,
        "member_count": len(entries),
        "data_fingerprint": document["data_fingerprint"],
        "manifest_fingerprint": document["manifest_fingerprint"],
    }
