"""Versioned integrity contract embedded in encrypted runtime checkpoints."""
from __future__ import annotations

import gzip
import gzip
import hashlib
import json
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Mapping

MANIFEST_MEMBER = "dota2ty-checkpoint-manifest.json"
MANIFEST_FORMAT_VERSION = 2


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _validate_member_name(name: str) -> None:
    path = PurePosixPath(name)
    if not name or path.is_absolute() or "\\" in name or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"Unsafe checkpoint member path: {name!r}")


def _validate_payload(name: str, payload: bytes) -> str:
    """Validate structured JSON/GZIP members; SQLite checks remain with the DB validator."""
    if name.endswith(".json.gz") or payload.startswith(b"\x1f\x8b"):
        try:
            document = json.loads(gzip.decompress(payload).decode("utf-8"))
        except (OSError, EOFError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid GZIP/JSON checkpoint member: {name}") from exc
        if not isinstance(document, (dict, list)):
            raise ValueError(f"Invalid JSON root in checkpoint member: {name}")
        return "GZIP_JSON_VERIFIED"
    if name.endswith(".json"):
        try:
            document = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON checkpoint member: {name}") from exc
        if not isinstance(document, (dict, list)):
            raise ValueError(f"Invalid JSON root in checkpoint member: {name}")
        return "JSON_VERIFIED"
    if name.endswith((".sqlite", ".sqlite3", ".db")) or payload.startswith(b"SQLite format 3\x00"):
        return "SQLITE_VALIDATION_DEFERRED_TO_DATABASE_CHECK"
    return "HASH_ONLY"


def _validate_payload(name: str, payload: bytes) -> str:
    """Validate structured JSON/GZIP members; SQLite checks remain in the runner."""
    if name.endswith(".json.gz") or payload.startswith(b"\\x1f\\x8b"):
        try:
            value = json.loads(gzip.decompress(payload).decode("utf-8"))
        except (OSError, EOFError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid GZIP/JSON checkpoint member: {name}") from exc
        if not isinstance(value, (dict, list)):
            raise ValueError(f"Invalid JSON root in checkpoint member: {name}")
        return "GZIP_JSON_VERIFIED"
    if name.endswith(".json"):
        try:
            value = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON checkpoint member: {name}") from exc
        if not isinstance(value, (dict, list)):
            raise ValueError(f"Invalid JSON root in checkpoint member: {name}")
        return "JSON_VERIFIED"
    if name.endswith((".sqlite", ".sqlite3", ".db")) or payload.startswith(b"SQLite format 3\\x00"):
        return "SQLITE_VALIDATION_DEFERRED_TO_DATABASE_CHECK"
    return "HASH_ONLY"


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
    available = set(members)
    missing_required = sorted(required - available)
    if missing_required:
        raise ValueError("Required checkpoint members missing: " + ", ".join(missing_required))
    entries = []
    for name in sorted(members):
        _validate_member_name(name)
        payload = members[name]
        if not isinstance(payload, bytes):
            raise TypeError(f"Checkpoint member {name!r} must be bytes")
        entries.append({
            "relative_path": name,
            "file_size": len(payload),
            "sha256": _sha256(payload),
            "file_type": (
                "sqlite" if payload.startswith(b"SQLite format 3\x00") else
                "gzip" if payload.startswith(b"\x1f\x8b") else
                "json" if name.endswith(".json") else
                "zip" if payload.startswith(b"PK\x03\x04") else
                "unknown"
            ),
            "verification_status": _validate_payload(name, payload),
        })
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
        "completeness_status": (
            "PARTIAL_OPTIONAL_ARTIFACTS_MISSING" if missing_optional else "COMPLETE"
        ),
        "inventory_summary": {
            "file_count": len(entries),
            "total_bytes": sum(item["file_size"] for item in entries),
            "unknown_count": sum(item["file_type"] == "unknown" for item in entries),
        },
        "files": entries,
        "data_fingerprint": _sha256(_canonical(entries)),
    }
    document["manifest_fingerprint"] = _sha256(_canonical(document))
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
    fingerprint = document.get("manifest_fingerprint")
    unsigned = {key: value for key, value in document.items() if key != "manifest_fingerprint"}
    if not isinstance(fingerprint, str) or fingerprint != _sha256(_canonical(unsigned)):
        raise ValueError("Checkpoint manifest fingerprint mismatch")
    if document.get("data_fingerprint") != _sha256(_canonical(entries)):
        raise ValueError("Checkpoint manifest data fingerprint mismatch")
    if not isinstance(document.get("generation_id"), str) or not document["generation_id"]:
        raise ValueError("Checkpoint generation_id is missing")
    available = set(members)
    missing_required = sorted(required_members - available)
    if missing_required:
        raise ValueError("Required checkpoint members missing: " + ", ".join(missing_required))
    expected_names = set(names)
    if expected_names != available:
        raise ValueError("Checkpoint manifest inventory does not match archive members")
    for entry in entries:
        name = entry["relative_path"]
        _validate_member_name(name)
        payload = members[name]
        if entry.get("file_size") != len(payload) or entry.get("sha256") != _sha256(payload):
            raise ValueError(f"Checkpoint member integrity mismatch: {name}")
        if entry.get("verification_status") != _validate_payload(name, payload):
            raise ValueError(f"Checkpoint member validation status mismatch: {name}")
        actual_status = _validate_payload(name, payload)
        if entry.get("verification_status") != actual_status:
            raise ValueError(f"Checkpoint member validation status mismatch: {name}")
    missing_optional = sorted(optional_members - available)
    expected_missing = sorted(document.get("missing_optional_members", []))
    if missing_optional != expected_missing:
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
        "manifest_fingerprint": fingerprint,
    }
