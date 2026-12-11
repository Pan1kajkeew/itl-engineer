#!/usr/bin/env python3
"""Read-only production artifact compatibility and isolated restore proof.

Downloads existing GitHub Actions artifacts only. Decryption happens in memory;
restoration is performed exclusively inside a fresh TemporaryDirectory.
Never prints keys, plaintext, database rows, or decrypted payloads.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import pathlib
import tempfile
import urllib.request
import urllib.parse
import zipfile

from cryptography.fernet import Fernet, InvalidToken

from dota2 import github_runner
from dota2.checkpoint_manifest import MANIFEST_MEMBER, validate_checkpoint_manifest
from dota2.restore_journal import atomic_restore_files, recover_pending_restore

REPOSITORY = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GITHUB_TOKEN"]
STATE_KEY = os.environ["DOTA2_STATE_KEY"]
ARTIFACT_IDS = [
    value.strip()
    for value in os.environ["DOTA2_RUNTIME_ARTIFACT_IDS"].split(",")
    if value.strip()
]
CALIBRATION_ARTIFACT_ID = os.environ["DOTA2_CALIBRATION_ARTIFACT_ID"].strip()
REQUIRED = {"dota2.sqlite3", "fixtures.json", "latest.json"}
OPTIONAL = {
    github_runner.HISTORY_FILENAME,
    github_runner.MODEL_FILENAME,
    github_runner.REPORT_FILENAME,
    github_runner.SERIES_PLAYER_HISTORY_FILENAME,
    github_runner.SERIES_MODEL_FILENAME,
    github_runner.SERIES_REPORT_FILENAME,
}
ALLOWED = REQUIRED | OPTIONAL


class _GitHubArtifactRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Do not forward GitHub bearer credentials to the signed blob-storage URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            host = urllib.parse.urlsplit(newurl).hostname or ""
            if host.lower() != "api.github.com":
                redirected.remove_header("Authorization")
                redirected.remove_header("authorization")
        return redirected


_ARTIFACT_OPENER = urllib.request.build_opener(_GitHubArtifactRedirectHandler())


def download_artifact(artifact_id: str, target: pathlib.Path) -> None:
    url = f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts/{artifact_id}/zip"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "DOTA2TY-production-compatibility-check",
        },
    )
    with _ARTIFACT_OPENER.open(request, timeout=180) as response, target.open("wb") as out:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())


def safe_member_names(names: list[str]) -> None:
    if len(names) != len(set(names)):
        raise RuntimeError("encrypted archive contains duplicate member paths")
    for name in names:
        path = pathlib.PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or "\\" in name:
            raise RuntimeError("encrypted archive contains an unsafe member path")


def inspect_json_member(payload: bytes, name: str) -> dict:
    value = json.loads(payload.decode("utf-8"))
    return {"type": type(value).__name__, "top_level_count": len(value) if isinstance(value, (dict, list)) else None}


def validate_history(payload: bytes) -> dict:
    data = json.loads(gzip.decompress(payload).decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("matches"), list):
        raise RuntimeError("historical map history has an unsupported structure")
    rows = data["matches"]
    ids = [str(row["match_id"]) for row in rows if isinstance(row, dict) and row.get("match_id") is not None]
    if len(ids) != len(rows):
        raise RuntimeError("historical map history contains missing match identities")
    if len(ids) != len(set(ids)):
        raise RuntimeError("historical map history contains duplicate match identities")
    return {
        "schema_version": data.get("schema_version"),
        "record_count": len(rows),
        "unique_match_ids": len(set(ids)),
        "history_complete": data.get("history_complete"),
    }


def restore_to_isolated_temp(restored_files: dict[str, bytes], manifest_bytes: bytes | None) -> dict:
    with tempfile.TemporaryDirectory(prefix="dota2ty-prod-restore-proof-") as temp_name:
        root = pathlib.Path(temp_name)
        destinations = {name: root.joinpath(*pathlib.PurePosixPath(name).parts) for name in restored_files}
        journal = root / ".restore-proof-journal.json"

        def post_install() -> None:
            github_runner._verify_installed_checkpoint_files(
                restored_files,
                destinations,
                manifest_bytes=manifest_bytes,
                required_members=REQUIRED,
                optional_members=OPTIONAL,
            )

        atomic_restore_files(
            restored_files,
            destinations,
            database_name="dota2.sqlite3",
            journal_path=journal,
            post_install_validator=post_install,
        )
        installed = {}
        for name, expected in restored_files.items():
            actual = destinations[name].read_bytes()
            if actual != expected:
                raise RuntimeError(f"isolated restore byte comparison failed for {name}")
            installed[name] = actual
        sqlite = github_runner._validate_sqlite_database(
            installed["dota2.sqlite3"], "isolated production artifact restore"
        )
        if journal.exists():
            raise RuntimeError("restore journal was not cleaned after COMMITTED")
        history = None
        if github_runner.HISTORY_FILENAME in installed:
            history = validate_history(installed[github_runner.HISTORY_FILENAME])
        return {
            "restored_file_count": len(installed),
            "restored_bytes": sum(map(len, installed.values())),
            "all_file_bytes_match": True,
            "sqlite": sqlite,
            "journal_cleaned_after_commit": True,
            "history": history,
        }


def process_artifact(artifact_id: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="dota2ty-artifact-") as temp_name:
        outer_path = pathlib.Path(temp_name) / "artifact.zip"
        download_artifact(artifact_id, outer_path)
        outer_sha = hashlib.sha256(outer_path.read_bytes()).hexdigest()
        with zipfile.ZipFile(outer_path) as outer:
            bad = outer.testzip()
            if bad:
                raise RuntimeError("outer artifact ZIP CRC failed")
            names = outer.namelist()
            if len(names) != 1 or not names[0].endswith("runtime-state.enc"):
                raise RuntimeError("outer artifact ZIP does not contain exactly one runtime-state.enc")
            encrypted = outer.read(names[0])

        if encrypted.startswith(github_runner.RUNTIME_STATE_MAGIC):
            format_name = "AES-256-GCM-v2"
        elif encrypted.startswith(b"gAAAA"):
            format_name = "legacy-Fernet"
        else:
            format_name = "unknown/legacy"
        plaintext = github_runner._decrypt_runtime_state(encrypted)
        with zipfile.ZipFile(io.BytesIO(plaintext)) as archive:
            bad = archive.testzip()
            if bad:
                raise RuntimeError("decrypted runtime ZIP CRC failed")
            names = archive.namelist()
            safe_member_names(names)
            manifest_bytes = None
            if MANIFEST_MEMBER in names:
                manifest_bytes = archive.read(MANIFEST_MEMBER)
                members = {
                    name: archive.read(name)
                    for name in names
                    if name != MANIFEST_MEMBER and not name.endswith("/")
                }
                manifest_metrics = validate_checkpoint_manifest(
                    manifest_bytes,
                    members,
                    required_members=REQUIRED,
                    optional_members=OPTIONAL,
                )
                unexpected = set(members) - ALLOWED
                if unexpected:
                    raise RuntimeError("manifest archive contains unsupported members")
                restored_files = members
                completeness = manifest_metrics.get("completeness_status", "MANIFEST_VALIDATED")
            else:
                available = {name for name in names if not name.endswith("/")}
                missing = REQUIRED - available
                if missing:
                    raise RuntimeError("legacy archive is missing required runtime members")
                unexpected = available - ALLOWED
                if unexpected:
                    raise RuntimeError("legacy archive contains unsupported members")
                restored_files = {name: archive.read(name) for name in available}
                completeness = "LEGACY_UNVERIFIED"

        if not REQUIRED.issubset(restored_files):
            raise RuntimeError("decrypted archive is missing required members")
        sqlite_before = github_runner._validate_sqlite_database(
            restored_files["dota2.sqlite3"], f"production artifact {artifact_id}"
        )
        json_metrics = {
            name: inspect_json_member(restored_files[name], name)
            for name in ("fixtures.json", "latest.json")
        }
        restore_metrics = restore_to_isolated_temp(restored_files, manifest_bytes)

        # Exercise the actual AES-GCM production writer/reader with the configured
        # key, and prove that authenticated tampering is rejected.
        probe = b"DOTA2TY isolated AES-GCM compatibility probe"
        aes_token = github_runner._encrypt_runtime_state(probe)
        if not aes_token.startswith(github_runner.RUNTIME_STATE_MAGIC):
            raise RuntimeError("AES-GCM writer did not emit the v2 header")
        if github_runner._decrypt_runtime_state(aes_token) != probe:
            raise RuntimeError("AES-GCM production round-trip failed")
        tampered = bytearray(aes_token)
        tampered[-1] ^= 1
        tamper_rejected = False
        try:
            github_runner._decrypt_runtime_state(bytes(tampered))
        except Exception:
            tamper_rejected = True
        if not tamper_rejected:
            raise RuntimeError("AES-GCM accepted a tampered authentication tag")

        return {
            "artifact_id": artifact_id,
            "outer_zip_sha256": outer_sha,
            "encrypted_bytes": len(encrypted),
            "encrypted_sha256": hashlib.sha256(encrypted).hexdigest(),
            "encryption_format": format_name,
            "decryption": "PASS",
            "decrypted_archive_crc": "PASS",
            "manifest_status": completeness,
            "member_count": len(restored_files),
            "member_names": sorted(restored_files),
            "sqlite_before_restore": sqlite_before,
            "json_members": json_metrics,
            "isolated_restore": restore_metrics,
            "aes_gcm_current_writer_roundtrip": "PASS",
            "aes_gcm_tamper_rejected": "PASS",
        }



def process_calibration_history_artifact(artifact_id: str) -> dict:
    """Read-only inventory and logical-identity validation of a real history artifact."""
    with tempfile.TemporaryDirectory(prefix="dota2ty-history-inventory-") as temp_name:
        outer_path = pathlib.Path(temp_name) / "calibration-artifact.zip"
        download_artifact(artifact_id, outer_path)
        with zipfile.ZipFile(outer_path) as outer:
            if outer.testzip():
                raise RuntimeError("historical calibration artifact ZIP CRC failed")
            names = outer.namelist()
            expected = {
                "calibration/model.json",
                "calibration/report.json",
                "historical/top10_map_history.json.gz",
            }
            if set(names) != expected:
                raise RuntimeError("historical calibration artifact member inventory changed")
            history_bytes = outer.read("historical/top10_map_history.json.gz")
            model_bytes = outer.read("calibration/model.json")
            report_bytes = outer.read("calibration/report.json")
        history = json.loads(gzip.decompress(history_bytes).decode("utf-8"))
        if not isinstance(history, dict) or not isinstance(history.get("matches"), list):
            raise RuntimeError("historical calibration artifact has invalid history structure")
        rows = history["matches"]
        match_ids = [
            str(row["match_id"])
            for row in rows
            if isinstance(row, dict) and row.get("match_id") is not None
        ]
        if len(match_ids) != len(rows):
            raise RuntimeError("historical history contains missing match_id values")
        if len(match_ids) != len(set(match_ids)):
            raise RuntimeError("historical history contains duplicate match_id values")
        timestamps = [
            int(row["start_time"])
            for row in rows
            if isinstance(row, dict) and row.get("start_time") is not None
        ]
        if len(timestamps) != len(rows):
            raise RuntimeError("historical history contains missing start_time values")
        model = json.loads(model_bytes.decode("utf-8"))
        report = json.loads(report_bytes.decode("utf-8"))
        if history.get("schema_version") != 2 or history.get("history_complete") is not True:
            raise RuntimeError("historical history is not schema-v2 complete")
        return {
            "artifact_id": artifact_id,
            "outer_zip_crc": "PASS",
            "members": {
                "historical/top10_map_history.json.gz": {
                    "bytes": len(history_bytes),
                    "sha256": hashlib.sha256(history_bytes).hexdigest(),
                    "gzip_json": "PASS",
                    "schema_version": history.get("schema_version"),
                    "history_complete": history.get("history_complete"),
                    "record_count": len(rows),
                    "unique_match_ids": len(set(match_ids)),
                    "duplicate_match_ids": 0,
                    "missing_match_ids": 0,
                    "missing_start_times": 0,
                    "min_start_time": min(timestamps) if timestamps else None,
                    "max_start_time": max(timestamps) if timestamps else None,
                    "top_team_count": history.get("top_team_count"),
                },
                "calibration/model.json": {
                    "bytes": len(model_bytes),
                    "sha256": hashlib.sha256(model_bytes).hexdigest(),
                    "json": "PASS",
                    "train_match_ids": model.get("train_match_ids"),
                    "calibration_match_ids": model.get("calibration_match_ids"),
                    "test_match_ids": model.get("test_match_ids"),
                },
                "calibration/report.json": {
                    "bytes": len(report_bytes),
                    "sha256": hashlib.sha256(report_bytes).hexdigest(),
                    "json": "PASS",
                    "top_level_type": type(report).__name__,
                },
            },
            "production_data_modified": False,
        }


def main() -> None:
    if not TOKEN or not STATE_KEY:
        raise RuntimeError("GITHUB_TOKEN and DOTA2_STATE_KEY are required; values are never logged")
    # Validate that the repository secret is a valid legacy Fernet key before
    # attempting any production artifact.
    Fernet(STATE_KEY.encode("ascii"))
    if not ARTIFACT_IDS:
        raise RuntimeError("DOTA2_RUNTIME_ARTIFACT_IDS is empty")
    results = [process_artifact(artifact_id) for artifact_id in ARTIFACT_IDS]
    history_inventory = process_calibration_history_artifact(CALIBRATION_ARTIFACT_ID)
    formats = {item["encryption_format"] for item in results}
    summary = {
        "status": "PASS",
        "artifact_count": len(results),
        "formats_found": sorted(formats),
        "real_fernet_artifacts_decrypted": sum(item["encryption_format"] == "legacy-Fernet" for item in results),
        "real_aes_gcm_artifacts_decrypted": sum(item["encryption_format"] == "AES-256-GCM-v2" for item in results),
        "synthetic_aes_gcm_writer_reader_and_tamper_test": "PASS",
        "artifacts": results,
        "historical_calibration_inventory": history_inventory,
        "production_data_modified": False,
        "restore_target": "isolated TemporaryDirectory only",
    }
    print("DOTA2TY PRODUCTION ARTIFACT COMPATIBILITY REPORT")
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
