from __future__ import annotations

import hashlib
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


    def test_crash_after_prepared_state_discards_uncommitted_staging(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_write = restore_journal._write_journal
            def crash(path, document):
                real_write(path, document)
                if document["state"] == "PREPARED":
                    raise SystemExit("crash after PREPARED")
            with patch.object(restore_journal, "_write_journal", side_effect=crash):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
            self.assertEqual(restore_journal._read_journal(journal)["state"], "PREPARED")
            self.assertEqual(restore_journal.recover_pending_restore(journal), "DISCARDED_UNCOMMITTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")

    def test_crash_after_committing_record_before_first_replace_rolls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_write = restore_journal._write_journal
            def crash(path, document):
                real_write(path, document)
                if document["state"] == "COMMITTING":
                    raise SystemExit("crash after COMMITTING")
            with patch.object(restore_journal, "_write_journal", side_effect=crash):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
            self.assertEqual(restore_journal.recover_pending_restore(journal), "ROLLED_BACK_INTERRUPTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")

    def test_crash_after_staging_file_keeps_live_generation_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_write = restore_journal._write_journal
            def crash(path, document):
                real_write(path, document)
                if any(entry["status"] == "STAGED" for entry in document["entries"]):
                    raise SystemExit("crash after stage")
            with patch.object(restore_journal, "_write_journal", side_effect=crash):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
            self.assertEqual(restore_journal.recover_pending_restore(journal), "DISCARDED_UNCOMMITTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")

    def test_crash_after_durable_backup_copy_discards_staging_and_preserves_originals(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_copy = restore_journal._durable_copy
            def crash(source, destination):
                real_copy(source, destination)
                raise SystemExit("crash after durable backup")
            with patch.object(restore_journal, "_durable_copy", side_effect=crash):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
            self.assertEqual(restore_journal.recover_pending_restore(journal), "DISCARDED_UNCOMMITTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")

    def test_crash_after_multiple_runtime_replacements_rolls_back_whole_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_replace = restore_journal.os.replace
            def crash(source, target):
                result = real_replace(source, target)
                if Path(target) == latest:
                    raise SystemExit("crash after multiple replacements")
                return result
            with patch.object(restore_journal.os, "replace", side_effect=crash):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
            self.assertEqual(restore_journal.recover_pending_restore(journal), "ROLLED_BACK_INTERRUPTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")

    def test_crash_during_post_install_validation_rolls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            def crash_validation():
                raise SystemExit("crash during semantic validation")
            with self.assertRaises(SystemExit):
                restore_journal.atomic_restore_files(
                    payloads, destinations, journal_path=journal,
                    post_install_validator=crash_validation,
                )
            self.assertEqual(restore_journal.recover_pending_restore(journal), "ROLLED_BACK_INTERRUPTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")

    def test_crash_before_committed_journal_write_rolls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_write = restore_journal._write_journal
            def crash(path, document):
                if document["state"] == "COMMITTED":
                    raise SystemExit("crash before durable COMMITTED")
                real_write(path, document)
            with patch.object(restore_journal, "_write_journal", side_effect=crash):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
            self.assertEqual(restore_journal._read_journal(journal)["state"], "COMMITTING")
            self.assertEqual(restore_journal.recover_pending_restore(journal), "ROLLED_BACK_INTERRUPTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")

    def test_recovery_is_idempotent_when_process_crashes_mid_rollback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_replace = restore_journal.os.replace
            def crash_during_rollback(source, target):
                result = real_replace(source, target)
                if str(source).endswith(".backup") and Path(target) == fixtures:
                    raise SystemExit("crash during rollback")
                return result
            with patch.object(restore_journal.os, "replace", side_effect=crash_during_rollback):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, journal_path=journal,
                        post_install_validator=lambda: (_ for _ in ()).throw(RuntimeError("reject")),
                    )
            self.assertTrue(journal.exists())
            self.assertEqual(restore_journal.recover_pending_restore(journal), "ROLLED_BACK_INTERRUPTED_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")
            self.assertFalse(journal.exists())


    def test_crash_before_preparing_journal_leaves_no_transaction(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            with patch.object(restore_journal, "_write_journal", side_effect=SystemExit("before PREPARING")):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
            self.assertFalse(journal.exists())
            self.assertEqual(restore_journal.recover_pending_restore(journal), "NO_PENDING_RESTORE")
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")

    def test_crash_after_rollback_before_cleanup_is_idempotently_finalized(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_cleanup = restore_journal._cleanup_entries
            def crash_cleanup(entries):
                raise SystemExit("crash after rollback before cleanup")
            with patch.object(restore_journal, "_cleanup_entries", side_effect=crash_cleanup):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, journal_path=journal,
                        post_install_validator=lambda: (_ for _ in ()).throw(RuntimeError("reject")),
                    )
            self.assertTrue(journal.exists())
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")
            with patch.object(restore_journal, "_cleanup_entries", side_effect=real_cleanup):
                self.assertEqual(restore_journal.recover_pending_restore(journal), "ROLLED_BACK_INTERRUPTED_RESTORE")
            self.assertFalse(journal.exists())


    def test_restore_journal_uses_checkpoint_generation_id(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            observed = {}

            def verify_generation():
                document = restore_journal._read_journal(journal)
                observed["state"] = document["state"]
                observed["generation_id"] = document["generation_id"]

            result = restore_journal.atomic_restore_files(
                payloads, destinations, journal_path=journal,
                generation_id="manifest-generation-2026-12-12",
                post_install_validator=verify_generation,
            )
            self.assertEqual(result, "manifest-generation-2026-12-12")
            self.assertEqual(observed["state"], "COMMITTING")
            self.assertEqual(observed["generation_id"], result)
            self.assertFalse(journal.exists())

    def test_restore_journal_rejects_empty_generation_id(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _database, _fixtures, _latest, destinations, payloads, journal = self._fixture(root)
            with self.assertRaisesRegex(RuntimeError, "generation_id"):
                restore_journal.atomic_restore_files(
                    payloads, destinations, journal_path=journal,
                    generation_id="",
                )
            self.assertFalse(journal.exists())


    def _write_journal_document(self, path: Path, document: dict):
        payload = json.dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        envelope = {
            "document": document,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        path.write_text(
            json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )

    def _captured_preparing_journal(self, root: Path):
        _database, _fixtures, _latest, destinations, payloads, journal = self._fixture(root)
        captured = {}
        real_write = restore_journal._write_journal

        def stop_after_first_durable_write(path, document):
            captured["document"] = json.loads(json.dumps(document))
            real_write(path, document)
            raise SystemExit("capture PREPARING journal")

        with patch.object(restore_journal, "_write_journal", side_effect=stop_after_first_durable_write):
            with self.assertRaises(SystemExit):
                restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)
        return journal, captured["document"]

    def test_journal_rejects_duplicate_json_object_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = Path(folder) / "journal.json"
            journal.write_text(
                '{"document":{},"sha256":"invalid","sha256":"invalid"}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeError, "unreadable"):
                restore_journal._read_journal(journal)

    def test_journal_rejects_duplicate_participant_targets_even_with_valid_checksum(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal, document = self._captured_preparing_journal(root)
            document["entries"][1]["target"] = document["entries"][0]["target"]
            self._write_journal_document(journal, document)
            with self.assertRaisesRegex(RuntimeError, "duplicate target"):
                restore_journal._read_journal(journal)

    def test_journal_rejects_staging_path_substitution_even_with_valid_checksum(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal, document = self._captured_preparing_journal(root)
            document["entries"][1]["staged"] = str(root / "outside.stage")
            self._write_journal_document(journal, document)
            with self.assertRaisesRegex(RuntimeError, "staging path"):
                restore_journal._read_journal(journal)

    def test_journal_rejects_invalid_participant_hash_even_with_valid_checksum(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal, document = self._captured_preparing_journal(root)
            document["entries"][1]["new_sha256"] = "not-a-sha256"
            self._write_journal_document(journal, document)
            with self.assertRaisesRegex(RuntimeError, "new SHA-256"):
                restore_journal._read_journal(journal)


    def test_journal_rejects_false_committed_state_with_incomplete_participants(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal, document = self._captured_preparing_journal(root)
            document["state"] = "COMMITTED"
            self._write_journal_document(journal, document)
            with self.assertRaisesRegex(RuntimeError, "COMMITTED journal"):
                restore_journal._read_journal(journal)

    def test_journal_rejects_prepared_state_with_incomplete_participants(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal, document = self._captured_preparing_journal(root)
            document["state"] = "PREPARED"
            self._write_journal_document(journal, document)
            with self.assertRaisesRegex(RuntimeError, "PREPARED journal"):
                restore_journal._read_journal(journal)

    def test_recovery_crash_mid_rollback_from_committing_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_write = restore_journal._write_journal

            def stop_after_committing(path, document):
                real_write(path, document)
                if document["state"] == "COMMITTING":
                    raise SystemExit("simulated process death after COMMITTING")

            with patch.object(restore_journal, "_write_journal", side_effect=stop_after_committing):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, journal_path=journal
                    )

            real_replace = restore_journal.os.replace

            def crash_after_first_rollback_replace(source, target):
                result = real_replace(source, target)
                if str(source).endswith(".backup") and Path(target) == database:
                    raise SystemExit("simulated process death during recovery rollback")
                return result

            with patch.object(
                restore_journal.os, "replace",
                side_effect=crash_after_first_rollback_replace,
            ):
                with self.assertRaises(SystemExit):
                    restore_journal.recover_pending_restore(journal)

            self.assertEqual(
                restore_journal._read_journal(journal)["state"],
                "ROLLBACK_REQUIRED",
            )
            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "ROLLED_BACK_INTERRUPTED_RESTORE",
            )
            self.assertFalse(journal.exists())
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")


    def test_recovery_rejects_journal_target_outside_trusted_destination_set(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            journal, document = self._captured_preparing_journal(root)
            transaction_id = document["transaction_id"]
            participant = document["entries"][1]
            outside = root.parent / (root.name + "-outside-target")
            participant["target"] = str(outside)
            participant["staged"] = str(
                outside.with_name(outside.name + f".restore.{transaction_id}.stage")
            )
            if participant["existed"]:
                participant["backup"] = str(
                    outside.with_name(outside.name + f".restore.{transaction_id}.backup")
                )
            self._write_journal_document(journal, document)

            allowed = set(destinations.values())
            allowed.update({Path(str(database) + "-wal"), Path(str(database) + "-shm")})
            with self.assertRaisesRegex(RuntimeError, "outside the trusted destination set"):
                restore_journal.recover_pending_restore(journal, allowed_targets=allowed)

            self.assertTrue(journal.exists())
            self.assertEqual(database.read_bytes(), b"old-database-generation")
            self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
            self.assertEqual(latest.read_bytes(), b"old-latest-generation")



    def test_restore_rejects_duplicate_destination_paths_before_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = root / "dota2.sqlite3"
            shared = root / "shared.json"
            database.write_bytes(b"old-database")
            shared.write_bytes(b"old-shared")
            destinations = {
                "dota2.sqlite3": database,
                "fixtures.json": shared,
                "latest.json": shared,
            }
            payloads = {
                "dota2.sqlite3": b"new-database",
                "fixtures.json": b"new-fixtures",
                "latest.json": b"new-latest",
            }
            journal = root / "restore-journal.json"

            with self.assertRaisesRegex(RuntimeError, "destinations must be unique"):
                restore_journal.atomic_restore_files(
                    payloads, destinations, journal_path=journal
                )

            self.assertEqual(database.read_bytes(), b"old-database")
            self.assertEqual(shared.read_bytes(), b"old-shared")
            self.assertFalse(journal.exists())
            self.assertEqual(list(root.glob("*.restore.*")), [])

    def test_restore_rejects_destination_that_collides_with_sqlite_sidecar(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = root / "dota2.sqlite3"
            sidecar = Path(str(database) + "-wal")
            destinations = {
                "dota2.sqlite3": database,
                "history.json": sidecar,
            }
            payloads = {
                "dota2.sqlite3": b"new-database",
                "history.json": b"new-history",
            }
            journal = root / "restore-journal.json"

            with self.assertRaisesRegex(RuntimeError, "SQLite sidecar"):
                restore_journal.atomic_restore_files(
                    payloads, destinations, journal_path=journal
                )

            self.assertFalse(database.exists())
            self.assertFalse(sidecar.exists())
            self.assertFalse(journal.exists())

    def test_restore_rejects_journal_path_that_collides_with_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = root / "dota2.sqlite3"
            fixtures = root / "fixtures.json"
            destinations = {
                "dota2.sqlite3": database,
                "fixtures.json": fixtures,
            }
            payloads = {
                "dota2.sqlite3": b"new-database",
                "fixtures.json": b"new-fixtures",
            }

            with self.assertRaisesRegex(RuntimeError, "journal path collides"):
                restore_journal.atomic_restore_files(
                    payloads, destinations, journal_path=fixtures
                )

            self.assertFalse(database.exists())
            self.assertFalse(fixtures.exists())


    def test_restore_rejects_symlinked_destination_parent_before_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real_dir = root / "real"
            real_dir.mkdir()
            alias = root / "alias"
            try:
                alias.symlink_to(real_dir, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            database = real_dir / "dota2.sqlite3"
            fixtures = alias / "fixtures.json"
            payloads = {
                "dota2.sqlite3": b"new-database",
                "fixtures.json": b"new-fixtures",
            }
            destinations = {
                "dota2.sqlite3": database,
                "fixtures.json": fixtures,
            }
            journal = root / "restore-journal.json"

            with self.assertRaisesRegex(RuntimeError, "Symlink component"):
                restore_journal.atomic_restore_files(
                    payloads, destinations, journal_path=journal
                )

            self.assertFalse(database.exists())
            self.assertFalse((real_dir / "fixtures.json").exists())
            self.assertFalse(journal.exists())
            self.assertEqual(list(real_dir.iterdir()), [])

    def test_restore_rejects_symlinked_destination_leaf_before_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = root / "dota2.sqlite3"
            real_file = root / "real-fixtures.json"
            alias = root / "fixtures.json"
            real_file.write_bytes(b"untouched")
            try:
                alias.symlink_to(real_file)
            except (OSError, NotImplementedError):
                self.skipTest("file symlinks are unavailable")
            destinations = {
                "dota2.sqlite3": database,
                "fixtures.json": alias,
            }
            payloads = {
                "dota2.sqlite3": b"new-database",
                "fixtures.json": b"new-fixtures",
            }
            journal = root / "restore-journal.json"

            with self.assertRaisesRegex(RuntimeError, "Symlink component"):
                restore_journal.atomic_restore_files(
                    payloads, destinations, journal_path=journal
                )

            self.assertFalse(database.exists())
            self.assertEqual(real_file.read_bytes(), b"untouched")
            self.assertTrue(alias.is_symlink())
            self.assertFalse(journal.exists())

    def test_recovery_rejects_symlinked_journal_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real_journal = root / "real-journal.json"
            alias = root / "restore-journal.json"
            real_journal.write_text("not a journal", encoding="utf-8")
            try:
                alias.symlink_to(real_journal)
            except (OSError, NotImplementedError):
                self.skipTest("file symlinks are unavailable")

            with self.assertRaisesRegex(RuntimeError, "Symlink component"):
                restore_journal.recover_pending_restore(alias)

            self.assertEqual(real_journal.read_text(encoding="utf-8"), "not a journal")


    def test_corrupt_database_backup_blocks_rollback_and_preserves_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_replace = restore_journal.os.replace

            def crash_after_database_install(source, target):
                result = real_replace(source, target)
                if Path(target) == database:
                    raise SystemExit("simulated crash after database install")
                return result

            with patch.object(restore_journal.os, "replace", side_effect=crash_after_database_install):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)

            document = restore_journal._read_journal(journal)
            database_entry = next(entry for entry in document["entries"] if entry["role"] == "database")
            backup = Path(database_entry["backup"])
            backup.write_bytes(b"corrupted-backup")

            with self.assertRaisesRegex(RuntimeError, "backup checksum mismatch"):
                restore_journal.recover_pending_restore(journal)

            self.assertTrue(journal.is_file(), "unproven rollback must retain its recovery journal")
            self.assertEqual(database.read_bytes(), payloads["dota2.sqlite3"])
            self.assertEqual(backup.read_bytes(), b"corrupted-backup")

    def test_missing_database_backup_blocks_rollback_and_preserves_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_replace = restore_journal.os.replace

            def crash_after_database_install(source, target):
                result = real_replace(source, target)
                if Path(target) == database:
                    raise SystemExit("simulated crash after database install")
                return result

            with patch.object(restore_journal.os, "replace", side_effect=crash_after_database_install):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)

            document = restore_journal._read_journal(journal)
            database_entry = next(entry for entry in document["entries"] if entry["role"] == "database")
            Path(database_entry["backup"]).unlink()

            with self.assertRaisesRegex(RuntimeError, "Cannot prove previous runtime file is recoverable"):
                restore_journal.recover_pending_restore(journal)

            self.assertTrue(journal.is_file(), "missing backup must not be reported as a successful rollback")
            self.assertEqual(database.read_bytes(), payloads["dota2.sqlite3"])

    def test_committed_cleanup_can_resume_after_partial_backup_deletion(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
            real_unlink = Path.unlink
            crashed = False

            def crash_after_first_backup_unlink(path, *args, **kwargs):
                nonlocal crashed
                result = real_unlink(path, *args, **kwargs)
                if str(path).endswith(".backup") and not crashed:
                    crashed = True
                    raise SystemExit("simulated crash during partial committed cleanup")
                return result

            with patch.object(Path, "unlink", crash_after_first_backup_unlink):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)

            self.assertTrue(crashed)
            self.assertTrue(journal.is_file())
            self.assertEqual(restore_journal._read_journal(journal)["state"], "COMMITTED")

            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "FINALIZED_COMMITTED_RESTORE",
            )
            self.assertFalse(journal.exists())
            for name, target in destinations.items():
                self.assertEqual(target.read_bytes(), payloads[name])
            self.assertEqual(list(root.glob("*.restore.*.backup")), [])
            self.assertEqual(list(root.glob("*.restore.*.stage")), [])


    def test_recovery_restarts_after_each_durable_rollback_participant_progress(self):
        for role in ("database", "runtime_file", "sqlite_sidecar"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
                real_replace = restore_journal.os.replace

                def crash_after_database_install(source, target):
                    result = real_replace(source, target)
                    if Path(target) == database:
                        raise SystemExit("simulated crash after database install")
                    return result

                with patch.object(restore_journal.os, "replace", side_effect=crash_after_database_install):
                    with self.assertRaises(SystemExit):
                        restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)

                real_write = restore_journal._write_journal
                stopped = False

                def crash_after_progress(path, document):
                    nonlocal stopped
                    real_write(path, document)
                    if (
                        not stopped
                        and document["state"] == "ROLLBACK_REQUIRED"
                        and any(entry["role"] == role and entry["status"] == "ROLLED_BACK"
                                for entry in document["entries"])
                    ):
                        stopped = True
                        raise SystemExit(f"simulated crash after {role} rollback progress")

                with patch.object(restore_journal, "_write_journal", side_effect=crash_after_progress):
                    with self.assertRaises(SystemExit):
                        restore_journal.recover_pending_restore(journal)

                self.assertTrue(stopped)
                self.assertEqual(restore_journal._read_journal(journal)["state"], "ROLLBACK_REQUIRED")
                self.assertEqual(
                    restore_journal.recover_pending_restore(journal),
                    "ROLLED_BACK_INTERRUPTED_RESTORE",
                )
                self.assertFalse(journal.exists())
                self.assertEqual(database.read_bytes(), b"old-database-generation")
                self.assertEqual(fixtures.read_bytes(), b"old-fixtures-generation")
                self.assertEqual(latest.read_bytes(), b"old-latest-generation")
                self.assertEqual(Path(str(database) + "-wal").read_bytes(), b"old-wal")
                self.assertEqual(Path(str(database) + "-shm").read_bytes(), b"old-shm")
                self.assertEqual(list(root.glob("*.restore.*.backup")), [])
                self.assertEqual(list(root.glob("*.restore.*.stage")), [])


    def test_rollback_restart_after_removing_new_file_without_previous_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "new-history.json"
            second = root / "new-model.json"
            journal = root / "file-only.restore-journal.json"
            payloads = {
                "history.json": b"new-history-generation",
                "model.json": b"new-model-generation",
            }
            destinations = {"history.json": first, "model.json": second}
            real_replace = restore_journal.os.replace

            def crash_after_first_install(source, target):
                result = real_replace(source, target)
                if Path(target) == first:
                    raise SystemExit("simulated crash after installing previously absent file")
                return result

            with patch.object(restore_journal.os, "replace", side_effect=crash_after_first_install):
                with self.assertRaises(SystemExit):
                    restore_journal.atomic_restore_files(
                        payloads, destinations, database_name=None, journal_path=journal
                    )

            real_unlink = Path.unlink

            def crash_after_new_target_removal(path, *args, **kwargs):
                result = real_unlink(path, *args, **kwargs)
                if Path(path) == first:
                    raise SystemExit("simulated crash after removing newly created target")
                return result

            with patch.object(Path, "unlink", crash_after_new_target_removal):
                with self.assertRaises(SystemExit):
                    restore_journal.recover_pending_restore(journal)

            self.assertTrue(journal.is_file())
            self.assertFalse(first.exists())
            self.assertEqual(restore_journal._read_journal(journal)["state"], "ROLLBACK_REQUIRED")

            self.assertEqual(
                restore_journal.recover_pending_restore(journal),
                "ROLLED_BACK_INTERRUPTED_RESTORE",
            )
            self.assertFalse(journal.exists())
            self.assertFalse(first.exists())
            self.assertFalse(second.exists())
            self.assertEqual(list(root.glob("*.restore.*.stage")), [])
            self.assertEqual(list(root.glob("*.restore.*.backup")), [])


    def test_missing_non_database_backup_blocks_rollback_and_preserves_journal(self):
        for role, suffix in (("runtime_file", "fixtures.json"), ("sqlite_sidecar", "-wal"), ("sqlite_sidecar", "-shm")):
            with self.subTest(role=role, suffix=suffix), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
                real_replace = restore_journal.os.replace

                def crash_after_database_install(source, target):
                    result = real_replace(source, target)
                    if Path(target) == database:
                        raise SystemExit("simulated crash after database install")
                    return result

                with patch.object(restore_journal.os, "replace", side_effect=crash_after_database_install):
                    with self.assertRaises(SystemExit):
                        restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)

                document = restore_journal._read_journal(journal)
                if role == "runtime_file":
                    participant = next(entry for entry in document["entries"] if entry["role"] == role and entry["target"] == str(fixtures))
                else:
                    target = Path(str(database) + suffix)
                    participant = next(entry for entry in document["entries"] if entry["role"] == role and entry["target"] == str(target))
                backup = Path(participant["backup"])
                self.assertTrue(backup.is_file())
                backup.unlink()

                with self.assertRaisesRegex(RuntimeError, "Cannot prove previous runtime file is recoverable"):
                    restore_journal.recover_pending_restore(journal)

                self.assertTrue(journal.is_file())
                self.assertEqual(database.read_bytes(), b"old-database-generation")
                if role == "runtime_file":
                    self.assertEqual(fixtures.read_bytes(), payloads["fixtures.json"])
                else:
                    self.assertFalse(target.exists())

    def test_corrupt_non_database_backup_blocks_rollback_and_preserves_journal(self):
        for role, suffix in (("runtime_file", "fixtures.json"), ("sqlite_sidecar", "-wal"), ("sqlite_sidecar", "-shm")):
            with self.subTest(role=role, suffix=suffix), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                database, fixtures, latest, destinations, payloads, journal = self._fixture(root)
                real_replace = restore_journal.os.replace

                def crash_after_database_install(source, target):
                    result = real_replace(source, target)
                    if Path(target) == database:
                        raise SystemExit("simulated crash after database install")
                    return result

                with patch.object(restore_journal.os, "replace", side_effect=crash_after_database_install):
                    with self.assertRaises(SystemExit):
                        restore_journal.atomic_restore_files(payloads, destinations, journal_path=journal)

                document = restore_journal._read_journal(journal)
                if role == "runtime_file":
                    participant = next(entry for entry in document["entries"] if entry["role"] == role and entry["target"] == str(fixtures))
                else:
                    target = Path(str(database) + suffix)
                    participant = next(entry for entry in document["entries"] if entry["role"] == role and entry["target"] == str(target))
                backup = Path(participant["backup"])
                backup.write_bytes(b"corrupted-non-database-backup")

                with self.assertRaisesRegex(RuntimeError, "backup checksum mismatch"):
                    restore_journal.recover_pending_restore(journal)

                self.assertTrue(journal.is_file())
                self.assertEqual(backup.read_bytes(), b"corrupted-non-database-backup")
                self.assertEqual(database.read_bytes(), b"old-database-generation")
                if role == "runtime_file":
                    self.assertEqual(fixtures.read_bytes(), payloads["fixtures.json"])
                else:
                    self.assertFalse(target.exists())

if __name__ == "__main__":
    unittest.main()
