"""Read-only inventory and integrity manifests for Dota2ty runtime history.

The source tree is never modified. Manifest output must be written outside the
scanned root so that the manifest cannot hash itself.
"""
from __future__ import annotations

import argparse
import csv
import io
import datetime as dt
import gzip
import hashlib
import json
import os
import sqlite3
import sys
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

MANIFEST_FORMAT_VERSION = 2
GENERATOR_VERSION = "1.0.0"
_TIMESTAMP_KEYS = {
    "captured_at_utc", "sent_at_utc", "created_at_utc", "updated_at_utc",
    "scheduled_start_utc", "trained_at_utc", "start_time", "timestamp",
    "last_attempted_at_utc", "retry_after_utc",
}
_UNIX_TIMESTAMP_KEYS = {"start_time", "timestamp"}
_ARRAY_KEYS = (
    "matches", "observations", "fixtures", "snapshots", "records", "items", "data",
    "map_records", "series_fixtures", "post_match_details", "live_games",
    "map_probability_forecasts",
)
_CONFIRMED_KEYS = {
    "historical/top10_map_history.json.gz": ("matches", "match_id"),
    "historical/player_series_observations.json.gz": ("observations", "match_id"),
    "fixtures.json": ("fixtures", "id"),
}


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"bytes_sha256": hashlib.sha256(value).hexdigest(), "length": len(value)}
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _manifest_fingerprint(value: dict) -> str:
    stable = {key: item for key, item in value.items() if key not in {"created_at_utc", "manifest_fingerprint"}}
    return _canonical_hash(stable)


def _parse_timestamp(value: Any, key: str) -> dt.datetime | None:
    if value is None or isinstance(value, bool):
        return None
    if key in _UNIX_TIMESTAMP_KEYS and isinstance(value, (int, float)):
        try:
            number = float(value)
            if abs(number) > 100_000_000_000:
                number /= 1000.0
            return dt.datetime.fromtimestamp(number, tz=dt.timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    try:
        parsed = dt.datetime.fromisoformat(candidate.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _walk_timestamp_values(value: Any):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in _TIMESTAMP_KEYS:
                parsed = _parse_timestamp(child, key)
                if parsed is not None:
                    yield parsed
            if isinstance(child, (dict, list)):
                yield from _walk_timestamp_values(child)
    elif isinstance(value, list):
        for child in value:
            if isinstance(child, (dict, list)):
                yield from _walk_timestamp_values(child)


def _shape(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "nested"
    if isinstance(value, dict):
        return {str(key): _shape(value[key], depth + 1) for key in sorted(value)}
    if isinstance(value, list):
        return {"array": _shape(value[0], depth + 1) if value else "empty"}
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return type(value).__name__


def _record_collection(payload: Any) -> tuple[str | None, list | None]:
    if isinstance(payload, list):
        return "$", payload
    if isinstance(payload, dict):
        found = [(key, payload[key]) for key in _ARRAY_KEYS if isinstance(payload.get(key), list)]
        if len(found) == 1:
            return found[0]
    return None, None


def _duplicate_count(records: list, key: str) -> dict:
    seen = set()
    duplicates = 0
    missing = 0
    for row in records:
        if not isinstance(row, dict) or row.get(key) in (None, ""):
            missing += 1
            continue
        value = str(row[key])
        if value in seen:
            duplicates += 1
        else:
            seen.add(value)
    return {
        "key": key,
        "duplicate_count": duplicates,
        "missing_key_count": missing,
        "status": "verified",
    }


def _json_loads_strict(raw: str) -> Any:
    """Parse JSON while rejecting duplicate keys at every object depth."""
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON object key: {key!r}")
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=unique_pairs)


def _inspect_json_bytes(raw: bytes, path: Path, compressed: bool) -> dict:
    result = {
        "readability_status": "readable",
        "parsing_status": "not_verified",
        "decompressed_sha256": None,
        "gzip_integrity": "not_applicable",
        "root_structure": "unknown",
        "schema_fingerprint": None,
        "record_count": None,
        "record_collection": None,
        "timestamp_range": {"min_utc": None, "max_utc": None, "status": "not_verified"},
        "duplicates": {"status": "not_verified"},
    }
    try:
        if compressed:
            import io
            with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as stream:
                decompressed = stream.read()
            result["gzip_integrity"] = "passed"
        else:
            decompressed = raw
    except (OSError, EOFError, ValueError) as exc:
        result["readability_status"] = "failed"
        result["parsing_status"] = "failed"
        if compressed:
            result["gzip_integrity"] = "failed"
        result["error_type"] = type(exc).__name__
        return result

    result["decompressed_sha256"] = hashlib.sha256(decompressed).hexdigest()
    try:
        payload = _json_loads_strict(decompressed.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        result["parsing_status"] = "failed"
        result["error_type"] = type(exc).__name__
        return result

    result["parsing_status"] = "passed"
    result["logical_content_sha256"] = _canonical_hash(payload)
    result["root_structure"] = (
        "object" if isinstance(payload, dict)
        else "array" if isinstance(payload, list)
        else type(payload).__name__
    )
    result["schema_version"] = payload.get("schema_version", "not_declared") if isinstance(payload, dict) else "not_applicable"
    result["schema_fingerprint"] = _canonical_hash(_shape(payload))
    result["record_counts"] = {
        key: len(payload[key])
        for key in _ARRAY_KEYS
        if isinstance(payload, dict) and isinstance(payload.get(key), list)
    }
    relative = path.as_posix().replace("\\", "/")
    confirmed = next(
        (value for name, value in _CONFIRMED_KEYS.items()
         if relative == name or relative.endswith("/" + name)),
        None,
    )
    if confirmed and isinstance(payload, dict) and isinstance(payload.get(confirmed[0]), list):
        collection_name, records = confirmed[0], payload[confirmed[0]]
    else:
        collection_name, records = _record_collection(payload)
    if records is not None:
        result["record_count"] = len(records)
        result["record_collection"] = collection_name
    elif isinstance(payload, dict):
        result["record_count"] = 1
        result["record_collection"] = "$"
    elif isinstance(payload, list):
        result["record_count"] = len(payload)
        result["record_collection"] = "$"

    timestamps = list(_walk_timestamp_values(payload))
    if timestamps:
        result["timestamp_range"] = {
            "min_utc": min(timestamps).isoformat(),
            "max_utc": max(timestamps).isoformat(),
            "status": "verified",
        }
    elif isinstance(payload, (dict, list)):
        result["timestamp_range"] = {
            "min_utc": None, "max_utc": None, "status": "no_valid_timestamps"
        }

    if confirmed and isinstance(records, list) and collection_name == confirmed[0]:
        result["primary_key_definition"] = confirmed[1]
        result["duplicates"] = _duplicate_count(records, confirmed[1])
    elif (path.name == "latest.json" or path.name.startswith("snapshot_")) and isinstance(payload, dict) and payload.get("snapshot_id"):
        result["primary_key_definition"] = "snapshot_id"
        result["duplicates"] = {"key": "snapshot_id", "duplicate_count": 0, "status": "single_record"}
    return result


def _sqlite_readonly(path: Path) -> sqlite3.Connection:
    uri = "file:" + quote(path.resolve().as_posix(), safe="/:") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    connection.execute("PRAGMA query_only=ON")
    return connection


def _inspect_sqlite(path: Path) -> dict:
    wal_present = Path(str(path) + "-wal").exists()
    shm_present = Path(str(path) + "-shm").exists()
    result = {
        "readability_status": "readable",
        "parsing_status": "passed",
        "sqlite_version": sqlite3.sqlite_version,
        "schema_version": None,
        "integrity_check": "not_verified",
        "foreign_key_check": "not_verified",
        "wal_present": wal_present,
        "shm_present": shm_present,
        "wal_state": "present_not_interpreted" if wal_present else "absent",
        "shm_state": "present_not_interpreted" if shm_present else "absent",
        "tables": [],
        "schema_fingerprint": None,
    }
    connection = None
    try:
        connection = _sqlite_readonly(path)
        result["schema_version"] = int(connection.execute("PRAGMA user_version").fetchone()[0])
        integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
        result["integrity_check"] = "passed" if integrity_rows == [("ok",)] else {
            "status": "failed", "details": [str(row[0]) for row in integrity_rows[:20]]
        }
        fk_rows = connection.execute("PRAGMA foreign_key_check").fetchall()
        result["foreign_key_check"] = "passed" if not fk_rows else {
            "status": "failed", "violation_count": len(fk_rows)
        }
        table_names = [
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        for table in table_names:
            quoted = '"' + table.replace('"', '""') + '"'
            columns = connection.execute(f"PRAGMA table_info({quoted})").fetchall()
            foreign_keys = sorted(
                connection.execute(f"PRAGMA foreign_key_list({quoted})").fetchall(),
                key=lambda row: (int(row[0]), int(row[1])),
            )
            pk = sorted(
                [{"column": row[1], "position": int(row[5])} for row in columns if row[5]],
                key=lambda item: item["position"],
            )
            column_meta = [
                {"name": row[1], "type": row[2], "not_null": bool(row[3]), "primary_key_position": int(row[5])}
                for row in columns
            ]
            count = int(connection.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
            digest = hashlib.sha256()
            pk_names = [item["column"] for item in pk]
            all_column_names = [row[1] for row in columns]
            order_columns = pk_names + [name for name in all_column_names if name not in pk_names]
            order_clause = ", ".join('"' + name.replace('"', '""') + '"' for name in order_columns)
            cursor = connection.execute(f"SELECT * FROM {quoted} ORDER BY {order_clause}")
            duplicate_count = None
            missing_key_count = None
            if pk_names:
                quoted_pk = [ '"' + name.replace('"', '""') + '"' for name in pk_names ]
                group_columns = ", ".join(quoted_pk)
                duplicate_count = int(connection.execute(
                    f"SELECT COALESCE(SUM(n - 1), 0) FROM "
                    f"(SELECT COUNT(*) AS n FROM {quoted} GROUP BY {group_columns} HAVING COUNT(*) > 1)"
                ).fetchone()[0])
                null_predicate = " OR ".join(f"{column} IS NULL" for column in quoted_pk)
                missing_key_count = int(connection.execute(
                    f"SELECT COUNT(*) FROM {quoted} WHERE {null_predicate}"
                ).fetchone()[0])
            while True:
                batch = cursor.fetchmany(1000)
                if not batch:
                    break
                for row in batch:
                    encoded = json.dumps(
                        [_json_safe(value) for value in row],
                        ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                    ).encode("utf-8")
                    digest.update(len(encoded).to_bytes(8, "big"))
                    digest.update(encoded)
            date_ranges = {}
            for column in columns:
                column_name = str(column[1])
                if column_name not in _TIMESTAMP_KEYS:
                    continue
                values = connection.execute(
                    f"SELECT {chr(34) + column_name.replace(chr(34), chr(34)*2) + chr(34)} FROM {quoted} WHERE {chr(34) + column_name.replace(chr(34), chr(34)*2) + chr(34)} IS NOT NULL"
                ).fetchall()
                parsed = [
                    stamp for value, in values
                    if (stamp := _parse_timestamp(value, column_name)) is not None
                ]
                date_ranges[column_name] = {
                    "min_utc": min(parsed).isoformat() if parsed else None,
                    "max_utc": max(parsed).isoformat() if parsed else None,
                    "status": "verified" if parsed else "no_valid_timestamps",
                }
            result["tables"].append({
                "name": table,
                "columns": column_meta,
                "primary_key": pk or "not_applicable",
                "foreign_keys": [
                    {"table": row[2], "from": row[3], "to": row[4], "on_update": row[5], "on_delete": row[6]}
                    for row in foreign_keys
                ],
                "row_count": count,
                "logical_rows_sha256": digest.hexdigest(),
                "date_ranges": date_ranges,
                "duplicate_count": duplicate_count,
                "missing_primary_key_count": missing_key_count,
                "duplicate_status": "verified" if pk else "not_verified",
            })
        result["schema_fingerprint"] = _canonical_hash([
            {
                "name": table["name"],
                "columns": table["columns"],
                "primary_key": table["primary_key"],
                "foreign_keys": table["foreign_keys"],
            }
            for table in result["tables"]
        ])
        if result["integrity_check"] != "passed" or result["foreign_key_check"] != "passed":
            result["parsing_status"] = "failed"
    except (sqlite3.Error, OSError, ValueError) as exc:
        result["readability_status"] = "failed"
        result["parsing_status"] = "failed"
        result["error_type"] = type(exc).__name__
    finally:
        if connection is not None:
            connection.close()
    return result


def _inspect_zip(path: Path, raw: bytes) -> dict:
    import io
    result = {"readability_status": "readable", "parsing_status": "not_verified", "zip_integrity": "not_verified", "member_count": None, "members": []}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            bad = archive.testzip()
            result["zip_integrity"] = "passed" if bad is None else "failed"
            result["member_count"] = len(archive.infolist())
            result["members"] = [
                {"name": item.filename, "size": item.file_size, "compressed_size": item.compress_size}
                for item in sorted(archive.infolist(), key=lambda item: item.filename)
            ]
            result["parsing_status"] = "passed" if bad is None else "failed"
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        result["readability_status"] = "failed"
        result["parsing_status"] = "failed"
        result["zip_integrity"] = "failed"
        result["error_type"] = type(exc).__name__
    return result


def _classify_file(path: Path, raw: bytes) -> str:
    if raw.startswith(b"SQLite format 3\x00"):
        return "sqlite"
    if raw.startswith(b"PK\x03\x04") or path.suffix.lower() == ".zip":
        return "zip"
    if raw.startswith(b"\x1f\x8b") or path.suffix.lower() == ".gz":
        return "gzip"
    if path.suffix.lower() == ".json":
        return "json"
    if path.name.endswith("-wal"):
        return "sqlite_wal"
    if path.name.endswith("-shm"):
        return "sqlite_shm"
    if path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        return "sqlite"
    if path.suffix.lower() in {".csv", ".parquet"}:
        return path.suffix.lower().lstrip(".")
    return "unknown"


def build_manifest(root: str | Path, *, created_at_utc: str | None = None, project_git_sha: str | None = None, generation_id: str | None = None) -> dict:
    if generation_id is not None and (
        not isinstance(generation_id, str) or not generation_id.strip()
    ):
        raise ValueError("Manifest generation_id must be a non-empty string")
    if project_git_sha is not None and not isinstance(project_git_sha, str):
        raise ValueError("Manifest project_git_sha must be a string")
    source_root = Path(root).resolve()
    if not source_root.is_dir():
        raise ValueError("Manifest root must be an existing directory")
    files = []
    for path in sorted(source_root.rglob("*"), key=lambda item: item.relative_to(source_root).as_posix()):
        relative = path.relative_to(source_root).as_posix()
        # Inspect links before is_dir()/is_file(): pathlib follows directory
        # symlinks for is_dir(), which would otherwise hide the link itself.
        if path.is_symlink():
            target = os.readlink(path)
            files.append({
                "relative_path": relative, "file_type": "symlink", "file_size": len(target.encode("utf-8")),
                "sha256": hashlib.sha256(target.encode("utf-8")).hexdigest(),
                "readability_status": "not_followed", "parsing_status": "not_applicable",
            })
            continue
        if path.is_dir():
            continue
        if not path.is_file():
            files.append({
                "relative_path": relative, "file_type": "special", "file_size": None,
                "sha256": None, "readability_status": "not_applicable", "parsing_status": "not_applicable",
            })
            continue
        raw = path.read_bytes()
        file_type = _classify_file(path, raw)
        entry = {
            "relative_path": relative,
            "file_type": file_type,
            "file_size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "readability_status": "readable",
            "parsing_status": "not_applicable",
        }
        if file_type == "sqlite":
            entry["sqlite"] = _inspect_sqlite(path)
            entry["readability_status"] = entry["sqlite"]["readability_status"]
            entry["parsing_status"] = entry["sqlite"]["parsing_status"]
        elif file_type in {"gzip", "json"}:
            inspected = _inspect_json_bytes(raw, path, file_type == "gzip")
            entry.update(inspected)
            entry["compression"] = "gzip" if file_type == "gzip" else "none"
        elif file_type == "zip":
            entry["compression"] = "zip"
            entry.update(_inspect_zip(path, raw))
        elif file_type == "csv":
            try:
                rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
                if rows:
                    width = len(rows[0])
                    if any(len(row) != width for row in rows[1:]):
                        raise ValueError("CSV rows have inconsistent column counts")
                    entry["header_columns"] = width
                    entry["record_count"] = max(0, len(rows) - 1)
                else:
                    entry["header_columns"] = 0
                    entry["record_count"] = 0
                entry["parsing_status"] = "passed"
            except (UnicodeDecodeError, csv.Error, ValueError) as exc:
                entry["readability_status"] = "failed"
                entry["parsing_status"] = "failed"
                entry["error_type"] = type(exc).__name__
        elif file_type == "parquet":
            try:
                import pyarrow.parquet as parquet
                parquet_file = parquet.ParquetFile(io.BytesIO(raw))
                metadata = parquet_file.metadata
                decoded_rows = 0
                for batch in parquet_file.iter_batches(batch_size=65536):
                    decoded_rows += int(batch.num_rows)
                metadata_rows = int(metadata.num_rows)
                if decoded_rows != metadata_rows:
                    raise ValueError(
                        f"Parquet decoded row count {decoded_rows} does not match metadata {metadata_rows}"
                    )
                entry["record_count"] = decoded_rows
                entry["row_group_count"] = int(metadata.num_row_groups)
                entry["schema_fingerprint"] = _canonical_hash(str(parquet_file.schema))
                entry["row_validation"] = {
                    "status": "passed",
                    "decoded_rows": decoded_rows,
                    "metadata_rows": metadata_rows,
                }
                entry["verification_level"] = "FULL_VALIDATION"
                entry["parsing_status"] = "passed"
            except ImportError:
                entry["readability_status"] = "not_verified"
                entry["parsing_status"] = "not_verified"
                entry["verification_reason"] = "pyarrow_not_installed"
                entry["verification_level"] = "HASH_ONLY"
                entry["row_validation"] = {
                    "status": "not_verified",
                    "reason": "pyarrow_not_installed",
                }
            except Exception as exc:
                entry["readability_status"] = "failed"
                entry["parsing_status"] = "failed"
                entry["verification_level"] = "FAILED"
                entry["row_validation"] = {
                    "status": "failed",
                    "error_type": type(exc).__name__,
                }
                entry["error_type"] = type(exc).__name__
        files.append(entry)

    summary = {
        "file_count": len(files),
        "file_types": {},
        "unreadable_count": sum(1 for item in files if item["readability_status"] == "failed"),
        "parse_failure_count": sum(1 for item in files if item["parsing_status"] == "failed"),
    }
    for item in files:
        summary["file_types"][item["file_type"]] = summary["file_types"].get(item["file_type"], 0) + 1
    manifest = {
        "manifest_format_version": MANIFEST_FORMAT_VERSION,
        "created_at_utc": created_at_utc or _utc_now(),
        "project_git_sha": project_git_sha or os.getenv("GITHUB_SHA") or "unknown",
        "generator_version": GENERATOR_VERSION,
        "root_label": source_root.name,
        "inventory_summary": summary,
        "generation_id": generation_id or _canonical_hash(files),
        "files": files,
    }
    manifest["data_fingerprint"] = _canonical_hash(files)
    manifest["manifest_fingerprint"] = _manifest_fingerprint(manifest)
    return manifest


def _load_manifest(path: str | Path) -> dict:
    payload = _json_loads_strict(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("manifest_format_version") not in {1, MANIFEST_FORMAT_VERSION}:
        raise ValueError("Unsupported or invalid manifest")
    if not isinstance(payload.get("files"), list):
        raise ValueError("Manifest files must be an array")
    paths = [item.get("relative_path") for item in payload["files"] if isinstance(item, dict)]
    if len(paths) != len(payload["files"]) or len(paths) != len(set(paths)):
        raise ValueError("Manifest contains invalid or duplicate file paths")
    if payload["manifest_format_version"] == MANIFEST_FORMAT_VERSION:
        if payload.get("data_fingerprint") != _canonical_hash(payload["files"]):
            raise ValueError("Manifest data fingerprint mismatch")
        expected_fingerprint = payload.get("manifest_fingerprint")
        if not isinstance(expected_fingerprint, str) or expected_fingerprint != _manifest_fingerprint(payload):
            raise ValueError("Manifest fingerprint mismatch")
        if not isinstance(payload.get("generation_id"), str) or not payload["generation_id"]:
            raise ValueError("Manifest generation_id is required")
    return payload


def verify_manifest(root: str | Path, manifest_path: str | Path) -> dict:
    _outside_root(Path(root).resolve(), Path(manifest_path).resolve())
    expected = _load_manifest(manifest_path)
    actual = build_manifest(root, project_git_sha=expected.get("project_git_sha"))
    comparison = compare_manifests(expected, actual)
    return {"verified": not comparison["has_changes"], "comparison": comparison}


def compare_manifests(before: dict, after: dict) -> dict:
    left = {item["relative_path"]: item for item in before.get("files", [])}
    right = {item["relative_path"]: item for item in after.get("files", [])}
    added = sorted(set(right) - set(left))
    deleted = sorted(set(left) - set(right))
    changed = []
    logical_equivalence = []
    for name in sorted(set(left) & set(right)):
        a, b = left[name], right[name]
        differences = []
        for field in ("sha256", "decompressed_sha256", "logical_content_sha256", "file_size", "file_type", "schema_fingerprint", "schema_version", "record_count", "record_counts", "timestamp_range"):
            if a.get(field) != b.get(field):
                differences.append(field)
        is_logically_equal = False
        if a.get("sqlite") and b.get("sqlite"):
            sa, sb = a["sqlite"], b["sqlite"]
            at = {t["name"]: t for t in sa.get("tables", [])}
            bt = {t["name"]: t for t in sb.get("tables", [])}
            is_logically_equal = (
                sa.get("schema_fingerprint") == sb.get("schema_fingerprint")
                and set(at) == set(bt)
                and all(
                    at[table].get("row_count") == bt[table].get("row_count")
                    and at[table].get("logical_rows_sha256") == bt[table].get("logical_rows_sha256")
                    for table in at
                )
                and sa.get("integrity_check") == sb.get("integrity_check") == "passed"
                and sa.get("foreign_key_check") == sb.get("foreign_key_check") == "passed"
            )
            if sa.get("schema_fingerprint") != sb.get("schema_fingerprint"):
                differences.append("sqlite.schema_fingerprint")
            if set(at) != set(bt):
                differences.append("sqlite.tables")
            for table in sorted(set(at) & set(bt)):
                if at[table].get("row_count") != bt[table].get("row_count"):
                    differences.append(f"sqlite.{table}.row_count")
                if at[table].get("logical_rows_sha256") != bt[table].get("logical_rows_sha256"):
                    differences.append(f"sqlite.{table}.logical_rows_sha256")
        elif a.get("logical_content_sha256") and b.get("logical_content_sha256"):
            is_logically_equal = a["logical_content_sha256"] == b["logical_content_sha256"]
        else:
            is_logically_equal = a.get("sha256") == b.get("sha256")
        logical_equivalence.append({"relative_path": name, "equivalent": is_logically_equal})
        if differences:
            changed.append({"relative_path": name, "differences": sorted(set(differences))})
    return {
        "added": added, "deleted": deleted, "changed": changed,
        "logical_equivalence": logical_equivalence,
        "all_common_files_logically_equivalent": all(item["equivalent"] for item in logical_equivalence),
        "has_changes": bool(added or deleted or changed),
        "before_fingerprint": before.get("data_fingerprint"),
        "after_fingerprint": after.get("data_fingerprint"),
    }


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _outside_root(root: Path, output: Path) -> None:
    try:
        output.resolve().relative_to(root.resolve())
    except ValueError:
        return
    raise ValueError("Manifest output must be outside the scanned source root")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Dota2ty historical integrity tooling")
    commands = parser.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("inventory", help="Print a read-only file inventory")
    inventory.add_argument("--root", required=True)
    create = commands.add_parser("create-manifest", help="Create a manifest outside the source root")
    create.add_argument("--root", required=True)
    create.add_argument("--output", required=True)
    create.add_argument("--git-sha", default=None)
    verify = commands.add_parser("verify-manifest", help="Verify a source tree against a manifest")
    verify.add_argument("--root", required=True)
    verify.add_argument("--manifest", required=True)
    compare = commands.add_parser("compare-manifests", help="Compare two manifests")
    compare.add_argument("--before", required=True)
    compare.add_argument("--after", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command in {"inventory", "create-manifest"}:
            root = Path(args.root).resolve()
            if args.command == "create-manifest":
                output = Path(args.output).resolve()
                _outside_root(root, output)
            manifest = build_manifest(root, project_git_sha=getattr(args, "git_sha", None))
            if args.command == "create-manifest":
                _write_json(output, manifest)
            print(json.dumps(manifest if args.command == "inventory" else {
                "output": str(output), "file_count": manifest["inventory_summary"]["file_count"],
                "data_fingerprint": manifest["data_fingerprint"],
            }, ensure_ascii=False, sort_keys=True, indent=2))
            return 0
        if args.command == "verify-manifest":
            result = verify_manifest(args.root, args.manifest)
            print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
            return 0 if result["verified"] else 1
        before = _load_manifest(args.before)
        after = _load_manifest(args.after)
        result = compare_manifests(before, after)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
        return 1 if result["has_changes"] else 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
