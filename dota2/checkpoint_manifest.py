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


import re
import unicodedata


def _json_loads_strict(raw: str):
    """Parse JSON while rejecting duplicate object keys at every nesting level."""
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON object key: {key!r}")
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=unique_pairs)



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
    if name.startswith("/") or "\\" in name or re.match(r"^[A-Za-z]:", name):
        raise ValueError(f"Unsafe checkpoint member path: {name!r}")
    if unicodedata.normalize("NFC", name) != name:
        raise ValueError(f"Non-canonical Unicode checkpoint member path: {name!r}")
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
            "user_version": int(db.execute("PRAGMA user_version").fetchone()[0]),
            "schema_fingerprint": _sha256(_canonical(schema)),
            "table_counts": table_counts,
            "logical_row_digest": logical.hexdigest(),
            "wal_shm_state": "standalone_backup_no_sidecars",
        }
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Invalid SQLite checkpoint member: {name}") from exc
    finally:
        db.close()


def _logical_metadata_matches(stored: object, computed: dict, status: str) -> bool:
    """Compare semantic metadata while retaining compatibility with early v2 manifests.

    Early Manifest v2 SQLite entries did not record PRAGMA user_version. New
    manifests include it; older entries remain readable only when every
    previously defined metadata field still matches exactly.
    """
    if stored == computed:
        return True
    if status == "SQLITE_VERIFIED" and isinstance(stored, dict):
        legacy = {key: value for key, value in computed.items() if key != "user_version"}
        return stored == legacy
    return False


def _validate_payload(name: str, payload: bytes) -> tuple[str, dict | None]:
    if name.endswith((".sqlite", ".sqlite3", ".db")) or payload.startswith(b"SQLite format 3\x00"):
        return "SQLITE_VERIFIED", _sqlite_metadata(payload, name)
    if name.endswith(".json.gz") or payload.startswith(b"\x1f\x8b"):
        try:
            raw = gzip.decompress(payload)
        except (OSError, EOFError) as exc:
            raise ValueError(f"Invalid GZIP checkpoint member: {name}") from exc
        try:
            value = _json_loads_strict(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid GZIP/JSON checkpoint member: {name}") from exc
        if not isinstance(value, (dict, list)):
            raise ValueError(f"Invalid JSON root in checkpoint member: {name}")
        return "GZIP_JSON_VERIFIED", {"decompressed_sha256": _sha256(raw), "record_count": len(value) if isinstance(value, list) else None}
    if name.endswith(".json"):
        try:
            value = _json_loads_strict(payload.decode("utf-8"))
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
    if required & optional:
        raise ValueError("Required and optional checkpoint members overlap")
    if not isinstance(generation_id, str) or not generation_id.strip():
        raise ValueError("Checkpoint generation_id must be a non-empty string")
    if project_git_sha is not None and not isinstance(project_git_sha, str):
        raise ValueError("Checkpoint project_git_sha must be a string")
    if MANIFEST_MEMBER in members:
        raise ValueError("Manifest cannot include itself")
    for name in members:
        _validate_member_name(name)
    folded_names = [unicodedata.normalize("NFC", name).casefold() for name in members]
    if len(folded_names) != len(set(folded_names)):
        raise ValueError("Checkpoint members contain case/Unicode-colliding paths")
    available = set(members)
    missing_required = sorted(required - available)
    if missing_required:
        raise ValueError("Required checkpoint members missing: " + ", ".join(missing_required))
    unknown_members = sorted(available - (required | optional))
    if unknown_members:
        raise ValueError("Unknown checkpoint members: " + ", ".join(unknown_members))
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
    """Validate manifest schema, trusted member contract, fingerprints and exact payloads."""
    if not isinstance(manifest_bytes, bytes):
        raise TypeError("Checkpoint manifest must be bytes")
    required = set(required_members)
    optional = set(optional_members)
    if required & optional:
        raise ValueError("Required and optional checkpoint members overlap")
    try:
        document = _json_loads_strict(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Checkpoint manifest is not valid unique-key UTF-8 JSON") from exc

    if not isinstance(document, dict):
        raise ValueError("Checkpoint manifest root must be an object")
    required_fields = {
        "manifest_format_version", "archive_format_version", "created_at_utc",
        "project_git_sha", "generation_id", "required_members", "optional_members",
        "missing_optional_members", "completeness_status", "inventory_summary",
        "files", "data_fingerprint", "manifest_fingerprint",
    }
    missing_fields = required_fields - set(document)
    if missing_fields:
        raise ValueError("Checkpoint manifest missing fields: " + ", ".join(sorted(missing_fields)))
    if (
        isinstance(document["manifest_format_version"], bool)
        or not isinstance(document["manifest_format_version"], int)
        or document["manifest_format_version"] != MANIFEST_FORMAT_VERSION
    ):
        raise ValueError("Unsupported checkpoint manifest version")
    if (
        isinstance(document["archive_format_version"], bool)
        or not isinstance(document["archive_format_version"], int)
        or document["archive_format_version"] != 2
    ):
        raise ValueError("Unsupported checkpoint archive version")
    if not isinstance(document["generation_id"], str) or not document["generation_id"].strip():
        raise ValueError("Checkpoint generation_id is missing")
    if not isinstance(document["project_git_sha"], str) or not document["project_git_sha"]:
        raise ValueError("Checkpoint project_git_sha is invalid")
    if not isinstance(document["created_at_utc"], str):
        raise ValueError("Checkpoint creation timestamp is invalid")
    try:
        timestamp = datetime.fromisoformat(document["created_at_utc"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Checkpoint creation timestamp is invalid") from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("Checkpoint creation timestamp must include a timezone")

    def read_name_set(field: str) -> set[str]:
        value = document[field]
        if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
            raise ValueError(f"Checkpoint {field} must be an array of non-empty strings")
        if value != sorted(set(value)):
            raise ValueError(f"Checkpoint {field} must be sorted and unique")
        for item in value:
            _validate_member_name(item)
        return set(value)

    declared_required = read_name_set("required_members")
    declared_optional = read_name_set("optional_members")
    if declared_required & declared_optional:
        raise ValueError("Manifest required and optional member sets overlap")
    if declared_required != required or declared_optional != optional:
        raise ValueError("Manifest required/optional contract does not match trusted restore contract")

    entries = document["files"]
    if not isinstance(entries, list):
        raise ValueError("Checkpoint manifest files must be an array")
    names = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Checkpoint manifest contains an invalid file entry")
        if "relative_path" not in entry or not isinstance(entry["relative_path"], str):
            raise ValueError("Checkpoint manifest contains invalid paths")
        names.append(entry["relative_path"])
    if len(names) != len(set(names)):
        raise ValueError("Checkpoint manifest contains duplicate paths")
    folded_names = [unicodedata.normalize("NFC", name).casefold() for name in names]
    if len(folded_names) != len(set(folded_names)):
        raise ValueError("Checkpoint manifest contains case/Unicode-colliding paths")
    if names != sorted(names):
        raise ValueError("Checkpoint manifest file entries must be sorted by path")
    if document["manifest_fingerprint"] != _manifest_fingerprint(document):
        raise ValueError("Checkpoint manifest fingerprint mismatch")
    if not isinstance(document["data_fingerprint"], str) or not re.fullmatch(r"[0-9a-f]{64}", document["data_fingerprint"]):
        raise ValueError("Checkpoint data fingerprint is invalid")
    if document["data_fingerprint"] != _sha256(_canonical(entries)):
        raise ValueError("Checkpoint manifest data fingerprint mismatch")

    available = set(members)
    if any(not isinstance(name, str) for name in available):
        raise ValueError("Checkpoint archive contains invalid member names")
    for name in available:
        _validate_member_name(name)
    if len({unicodedata.normalize("NFC", name).casefold() for name in available}) != len(available):
        raise ValueError("Checkpoint archive contains case/Unicode-colliding paths")
    missing_required = sorted(required - available)
    if missing_required:
        raise ValueError("Required checkpoint members missing: " + ", ".join(missing_required))
    if available - (required | optional):
        raise ValueError("Checkpoint archive contains unknown members")
    if set(names) != available:
        raise ValueError("Checkpoint manifest inventory does not match archive members")

    for entry in entries:
        name = entry["relative_path"]
        _validate_member_name(name)
        payload = members[name]
        file_size = entry.get("file_size")
        digest = entry.get("sha256")
        if isinstance(file_size, bool) or not isinstance(file_size, int) or file_size < 0:
            raise ValueError(f"Checkpoint member size is invalid: {name}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"Checkpoint member SHA-256 is invalid: {name}")
        if file_size != len(payload) or digest != _sha256(payload):
            raise ValueError(f"Checkpoint member integrity mismatch: {name}")
        status, metadata = _validate_payload(name, payload)
        if (
            entry.get("verification_status") != status
            or not _logical_metadata_matches(entry.get("logical_metadata"), metadata, status)
        ):
            raise ValueError(f"Checkpoint member validation metadata mismatch: {name}")
        expected_type = (
            "sqlite" if status == "SQLITE_VERIFIED" else
            "gzip" if status == "GZIP_JSON_VERIFIED" else
            "json" if status == "JSON_VERIFIED" else
            "zip" if payload.startswith(b"PK\x03\x04") else
            "unknown"
        )
        if entry.get("file_type") != expected_type:
            raise ValueError(f"Checkpoint member file type mismatch: {name}")

    missing_optional = sorted(optional - available)
    declared_missing_optional = document["missing_optional_members"]
    if not isinstance(declared_missing_optional, list) or declared_missing_optional != missing_optional:
        raise ValueError("Checkpoint optional-member completeness mismatch")
    expected_status = "PARTIAL_OPTIONAL_ARTIFACTS_MISSING" if missing_optional else "COMPLETE"
    if document["completeness_status"] != expected_status:
        raise ValueError("Checkpoint completeness status mismatch")

    summary = document["inventory_summary"]
    expected_summary = {
        "file_count": len(entries),
        "total_bytes": sum(entry["file_size"] for entry in entries),
        "unknown_count": sum(entry["file_type"] == "unknown" for entry in entries),
    }
    if not isinstance(summary, dict) or summary != expected_summary:
        raise ValueError("Checkpoint inventory summary mismatch")

    return {
        "generation_id": document["generation_id"],
        "completeness_status": expected_status,
        "missing_optional_members": missing_optional,
        "member_count": len(entries),
        "data_fingerprint": document["data_fingerprint"],
        "manifest_fingerprint": document["manifest_fingerprint"],
    }
