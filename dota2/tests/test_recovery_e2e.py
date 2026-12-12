from __future__ import annotations

import gzip
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from dota2 import github_runner, restore_journal
from dota2.checkpoint_manifest import (
    MANIFEST_MEMBER, build_checkpoint_manifest, validate_checkpoint_manifest,
)


class IsolatedRecoveryEndToEndTests(unittest.TestCase):
    def _runtime_members(self, root: Path) -> dict[str, bytes]:
        root.mkdir(parents=True, exist_ok=True)
        database_path = root / "dota2.sqlite3"
        with sqlite3.connect(database_path) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("CREATE TABLE teams (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
            db.execute("CREATE TABLE maps (id INTEGER PRIMARY KEY, team_id INTEGER NOT NULL REFERENCES teams(id), start_time INTEGER NOT NULL)")
            db.executemany("INSERT INTO teams VALUES (?, ?)", [(1, "Team Yandex"), (2, "Team Liquid")])
            db.executemany("INSERT INTO maps VALUES (?, ?, ?)", [(101, 1, 1765000000), (102, 2, 1765000100)])
        history = gzip.compress(json.dumps({
            "matches": [
                {"match_id": "101", "start_time": 1765000000},
                {"match_id": "102", "start_time": 1765000100},
            ]
        }, sort_keys=True).encode("utf-8"))
        return {
            "dota2.sqlite3": database_path.read_bytes(),
            "fixtures.json": json.dumps({"fixtures": [{"id": "fx-1"}]}, sort_keys=True).encode(),
            "latest.json": json.dumps({"snapshot_id": "snapshot-1", "maps": [101, 102]}, sort_keys=True).encode(),
            "historical/top10_map_history.json.gz": history,
            "historical/maps.csv": b"match_id,team_id,start_time\n101,1,1765000000\n102,2,1765000100\n",
        }

    def test_encrypted_checkpoint_data_loss_restore_and_logical_identity(self):
        required = {"dota2.sqlite3", "fixtures.json", "latest.json"}
        optional = {"historical/top10_map_history.json.gz", "historical/maps.csv"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source_dir = root / "source-runtime"
            restore_dir = root / "restored-runtime"
            members = self._runtime_members(source_dir)
            manifest_bytes = build_checkpoint_manifest(
                members, generation_id="e2e-generation-20261211",
                project_git_sha="v9-test-fixture",
                required_members=required, optional_members=optional,
            )
            manifest_metrics = validate_checkpoint_manifest(
                manifest_bytes, members,
                required_members=required, optional_members=optional,
            )

            archive_buffer = io.BytesIO()
            with zipfile.ZipFile(archive_buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for name, payload in members.items():
                    archive.writestr(name, payload)
                archive.writestr(MANIFEST_MEMBER, manifest_bytes)

            key = Fernet.generate_key()
            with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                encrypted = github_runner._encrypt_runtime_state(archive_buffer.getvalue())
                plaintext = github_runner._decrypt_runtime_state(encrypted)
                self.assertEqual(plaintext, archive_buffer.getvalue())

            with zipfile.ZipFile(io.BytesIO(plaintext), "r") as archive:
                names = archive.namelist()
                self.assertEqual(len(names), len(set(names)))
                restored_files = {
                    name: archive.read(name) for name in names if name != MANIFEST_MEMBER
                }
                restored_manifest = archive.read(MANIFEST_MEMBER)

            verified = validate_checkpoint_manifest(
                restored_manifest, restored_files,
                required_members=required, optional_members=optional,
            )
            self.assertEqual(verified["manifest_fingerprint"], manifest_metrics["manifest_fingerprint"])
            self.assertEqual(verified["data_fingerprint"], manifest_metrics["data_fingerprint"])

            # Simulate complete runtime loss: all expected target members are absent.
            destinations = {name: restore_dir / name for name in restored_files}
            for target in destinations.values():
                self.assertFalse(target.exists())

            journal = restore_dir / "dota2.sqlite3.restore-journal.json"
            observed_commit_states = []
            real_cleanup = restore_journal._cleanup_entries

            def capture_committed(entries):
                observed_commit_states.append(restore_journal._read_journal(journal)["state"])
                return real_cleanup(entries)

            with patch.object(restore_journal, "_cleanup_entries", side_effect=capture_committed), \
                 patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                generation = restore_journal.atomic_restore_files(
                    restored_files, destinations, journal_path=journal,
                    generation_id=verified["generation_id"],
                    post_install_validator=lambda: github_runner._verify_installed_checkpoint_files(
                        restored_files, destinations,
                        manifest_bytes=restored_manifest,
                        required_members=required, optional_members=optional,
                        expected_generation_id=verified["generation_id"],
                    ),
                )

            self.assertEqual(generation, verified["generation_id"])
            self.assertEqual(observed_commit_states, ["COMMITTED"])
            self.assertFalse(journal.exists())
            for name, expected in restored_files.items():
                self.assertEqual(destinations[name].read_bytes(), expected, name)
                self.assertEqual(hashlib.sha256(destinations[name].read_bytes()).digest(),
                                 hashlib.sha256(expected).digest())

            sqlite_metrics = github_runner._validate_sqlite_database(
                restored_files["dota2.sqlite3"], "isolated recovery E2E"
            )
            self.assertEqual(sqlite_metrics["integrity"], "ok")
            self.assertEqual(sqlite_metrics["foreign_key_violations"], 0)
            self.assertEqual(sqlite_metrics["table_counts"], {"maps": 2, "teams": 2})

            # A second recovery invocation is a no-op and cannot mutate restored files.
            before = {name: target.read_bytes() for name, target in destinations.items()}
            self.assertEqual(restore_journal.recover_pending_restore(journal), "NO_PENDING_RESTORE")
            self.assertEqual(before, {name: target.read_bytes() for name, target in destinations.items()})


if __name__ == "__main__":
    unittest.main()
