from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dota2 import restore_journal


class DurableRestoreJournalTests(unittest.TestCase):
    def _fixture(self, root: Path):
        database = root / "dota2.sqlite3"
        fixtures = root / "fixtures.json"
        latest = root / "latest.json"
        database.write_bytes(b"old-database-generation")
        fixtures.write_bytes(b"old-fixtures-generation")
        latest.write_bytes(b"old-latest-generation")
        Path(str(database) + "-wal").write_bytes(b"old-wal")
        Path(str(database) + "-shm").write_bytes(b"old-shm")
        destinations = {
            "dota2.sqlite3": database,
            "fixtures.json": fixtures,
            "latest.json": latest,
        }
        payloads = {
            "dota2.sqlite3": b"new-database-generation",
            "fixtures.json": b"new-fixtures-generation",
            "latest.json": b"new-latest-generation",
        }
        journal = root / "dota2.sqlite3.restore-journal.json"
        return database, fixtures, latest, destinations, payloads, journal

    def test_post_install_validator_failure_rolls_back_before_committed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)

            def reject_installed_generation():
                raise RuntimeError("simulated semantic post-install verification failure")

            with self.assertRaisesRegex(RuntimeError, "semantic post-install"):
                restore_journal.atomic_restore_files(
                    payloads,
                    destinations,
                    journal_path=journal,
                    post_install_validator=reject_installed_generation,
                )

            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")
            self.assertFalse(journal.exists())
            self.assertEqual(Path(str(database) + "-wal").read_bytes(), b"old-wal")
            self.assertEqual(Path(str(database) + "-shm").read_bytes(), b"old-shm")

    def test_successful_restore_commits_one_generation_and_removes_sidecars(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)

            generation = restore_journal.atomic_restore_files(
                payloads, destinations, journal_path=journal
            )

            self.assertTrue(generation)
            self.assertEqual(database.read_bytes(), payloads["dota2.sqlite3"])
            self.assertEqual(fixtures.read_bytes(), payloads["fixtures.json"])
            self.assertEqual(latest.read_bytes(), payloads["latest.json"])
            self.assertFalse(Path(str(database) + "-wal").exists())
            self.assertFalse(Path(str(database) + "-shm").exists())
            self.assertFalse(journal.exists())
            self.assertEqual(
                list(root.glob("*.restore.*.backup"))
                + list(root.glob("*.restore.*.stage")),
                [],
            )

    def test_process_crash_after_first_non_database_replace_rolls_back_all_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_replace = restore_journal.os.replace
            crashed = False

            def crash_after_replace(source, target):
                nonlocal crashed
                result = real_replace(source, target)
                if Path(target) == fixtures and not crashed:
                    crashed = True
                    raise SystemExit("simulated runner termination")
                return result

            with patch.object(restore_journal.os, "replace", side_effect=crash_after_replace):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, journal_path=journal
                    )

            self.assertTrue(journal.is_file())
            self.assertEqual(json.loads(journal.read_text())["document"]["state"], "COMMITTING")
            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "ROLLED_BACK_INTERRUPTED_RESTORE",
            )
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")
            self.assertEqual(Path(str(database) + "-wal").read_bytes(), b"old-wal")
            self.assertEqual(Path(str(database) + "-shm").read_bytes(), b"old-shm")
            self.assertFalse(journal.exists())

    def test_process_crash_after_database_replace_rolls_back_database_and_sidecars(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_replace = restore_journal.os.replace

            def crash_after_database(source, target):
                result = real_replace(source, target)
                if Path(target) == database:
                    raise SystemExit("simulated crash after database install")
                return result

            with patch.object(restore_journal.os, "replace", side_effect=crash_after_database):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, journal_path=journal
                    )

            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "ROLLED_BACK_INTERRUPTED_RESTORE",
            )
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")
            self.assertEqual(Path(str(database) + "-wal").read_bytes(), b"old-wal")
            self.assertEqual(Path(str(database) + "-shm").read_bytes(), b"old-shm")

    def test_crash_after_durable_commit_finishes_cleanup_without_rollback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)

            with patch.object(
                restore_journal, "_cleanup_entries", side_effect=SystemExit("crash during cleanup")
            ):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, journal_path=journal
                    )

            self.assertEqual(json.loads(journal.read_text())["document"]["state"], "COMMITTED")
            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "FINALIZED_COMMITTED_RESTORE",
            )
            self.assertEqual(database.read_bytes(), payloads["dota2.sqlite3"])
            self.assertEqual(fixtures.read_bytes(), payloads["fixtures.json"])
            self.assertEqual(latest.read_bytes(), payloads["latest.json"])
            self.assertFalse(journal.exists())

    def test_crash_during_preparation_discards_staging_without_touching_live_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)

            with patch.object(
                restore_journal, "_durable_copy", side_effect=SystemExit("crash during backup")
            ):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, journal_path=journal
                    )

            self.assertEqual(json.loads(journal.read_text())["document"]["state"], "PREPARING")
            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "DISCARDED_UNCOMMITTED_RESTORE",
            )
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")
            self.assertEqual(Path(str(database) + "-wal").read_bytes(), b"old-wal")
            self.assertEqual(Path(str(database) + "-shm").read_bytes(), b"old-shm")


    def test_first_restore_succeeds_when_runtime_directory_does_not_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "not-created" / "runtime"
            database = runtime / "dota2.sqlite3"
            destinations = {
                "dota2.sqlite3": database,
                "fixtures.json": runtime / "fixtures.json",
                "latest.json": root / "output" / "latest.json",
            }
            payloads = {
                "dota2.sqlite3": b"first-database",
                "fixtures.json": b"first-fixtures",
                "latest.json": b"first-latest",
            }
            journal = database.with_name(database.name + ".restore-journal.json")

            restore_journal.atomic_restore_files(
                payloads, destinations, journal_path=journal
            )

            self.assertEqual(database.read_bytes(), payloads["dota2.sqlite3"])
            self.assertEqual(destinations["fixtures.json"].read_bytes(), payloads["fixtures.json"])
            self.assertEqual(destinations["latest.json"].read_bytes(), payloads["latest.json"])
            self.assertFalse(journal.exists())

    def test_file_only_restore_commits_without_touching_sqlite_database(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = root / "history.json.gz"
            model = root / "model.json"
            journal = root / "historical.restore-journal.json"
            history.write_bytes(b"old-history")
            model.write_bytes(b"old-model")
            payloads = {"history.json.gz": b"new-history", "model.json": b"new-model"}
            destinations = {"history.json.gz": history, "model.json": model}

            restore_journal.atomic_restore_files(
                payloads, destinations, database_name=None, journal_path=journal
            )

            self.assertEqual(history.read_bytes(), b"new-history")
            self.assertEqual(model.read_bytes(), b"new-model")
            self.assertFalse(journal.exists())
            self.assertFalse((root / "dota2.sqlite3").exists())

    def test_file_only_restore_crash_rolls_back_all_artifacts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = root / "history.json.gz"
            model = root / "model.json"
            journal = root / "historical.restore-journal.json"
            history.write_bytes(b"old-history")
            model.write_bytes(b"old-model")
            payloads = {"history.json.gz": b"new-history", "model.json": b"new-model"}
            destinations = {"history.json.gz": history, "model.json": model}
            real_replace = restore_journal.os.replace

            def crash_after_history(source, target):
                result = real_replace(source, target)
                if Path(target) == history:
                    raise SystemExit("simulated calibration restore interruption")
                return result

            with patch.object(restore_journal.os, "replace", side_effect=crash_after_history):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, database_name=None, journal_path=journal
                    )

            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "ROLLED_BACK_INTERRUPTED_RESTORE",
            )
            self.assertEqual(history.read_bytes(), b"old-history")
            self.assertEqual(model.read_bytes(), b"old-model")

    def test_corrupt_journal_fails_closed_and_preserves_runtime_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, _destinations, _payloads, journal = self._fixture(root)
            journal.write_text('{"document":{"state":"COMMITTING"},"sha256":"bad"}')

            with self.assertRaisesRegex(RuntimeError, "checksum"):
                restore_journal.recover_pending_restore(journal)

            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")
            self.assertTrue(journal.exists())


if __name__ == "__main__":
    unittest.main()
