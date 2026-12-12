from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from dota2 import store as store_module
from dota2.github_runner import _sqlite_checkpoint_backup, _validate_sqlite_database
from dota2.sqlite_db import connect_sqlite
from dota2.store import Store, migrate_schema


class SQLiteConnectionPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "runtime.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_connections_enable_wal_busy_timeout_and_foreign_keys(self):
        db = connect_sqlite(self.path, busy_timeout_ms=12345)
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 12345)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL
        finally:
            db.close()

    def test_foreign_key_constraint_is_enforced(self):
        with connect_sqlite(self.path) as db:
            db.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO child(parent_id) VALUES(99)")

    def test_migration_preserves_existing_rows_and_is_idempotent(self):
        with connect_sqlite(self.path) as db:
            db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO state VALUES ('telegram_update_offset', '812')")
            db.commit()  # Migration starts its own BEGIN IMMEDIATE transaction.
            self.assertEqual(migrate_schema(db), 2)
            self.assertEqual(migrate_schema(db), 2)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(
                db.execute("SELECT value FROM state WHERE key='telegram_update_offset'").fetchone()[0],
                "812",
            )
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_users'").fetchone()
            )

    def test_v1_database_upgrades_to_v2_without_losing_existing_rows(self):
        with connect_sqlite(self.path) as db:
            db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO state VALUES ('telegram_update_offset', '812')")
            db.execute("PRAGMA user_version=1")
            db.commit()

            self.assertEqual(migrate_schema(db), 2)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(
                db.execute(
                    "SELECT value FROM state WHERE key='telegram_update_offset'"
                ).fetchone()[0],
                "812",
            )
            columns = {
                row[1] for row in db.execute("PRAGMA table_info(opendota_match_details)")
            }
            self.assertEqual(
                columns,
                {
                    "match_id", "fetched_at_utc", "payload_sha256",
                    "attempts", "status", "retry_after_utc",
                },
            )
            self.assertIsNotNone(
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' "
                    "AND name='idx_opendota_match_details_retry'"
                ).fetchone()
            )

    def test_opendota_detail_dedup_success_and_retry_backoff_are_persistent(self):
        with patch.dict("os.environ", {"DATA_DIR": self.temp.name}):
            store = Store()

        self.assertTrue(
            store.mark_opendota_match_detail_failed(
                "match-42",
                "2026-12-10T12:00:00+00:00",
                "2026-12-10T12:05:00+00:00",
            )
        )
        self.assertIn(
            "match-42",
            store.opendota_match_detail_excluded_ids("2026-12-10T12:04:59+00:00"),
        )
        self.assertNotIn(
            "match-42",
            store.opendota_match_detail_excluded_ids("2026-12-10T12:05:00+00:00"),
        )
        with store.connect() as db:
            row = db.execute(
                "SELECT attempts,status,retry_after_utc "
                "FROM opendota_match_details WHERE match_id='match-42'"
            ).fetchone()
        self.assertEqual(row, (1, "FAILED", "2026-12-10T12:05:00+00:00"))

        self.assertTrue(
            store.mark_opendota_match_detail_failed(
                "match-42",
                "2026-12-10T12:06:00+00:00",
                "2026-12-10T12:11:00+00:00",
            )
        )
        with store.connect() as db:
            self.assertEqual(
                db.execute(
                    "SELECT attempts FROM opendota_match_details WHERE match_id='match-42'"
                ).fetchone()[0],
                2,
            )

        self.assertTrue(
            store.mark_opendota_match_detail_fetched(
                "match-42",
                "2026-12-10T12:12:00+00:00",
                "sha256-example",
            )
        )
        self.assertIn(
            "match-42",
            store.opendota_match_detail_excluded_ids("2026-12-10T12:12:01+00:00"),
        )
        with store.connect() as db:
            row = db.execute(
                "SELECT attempts,status,retry_after_utc,payload_sha256 "
                "FROM opendota_match_details WHERE match_id='match-42'"
            ).fetchone()
        self.assertEqual(row, (2, "SUCCESS", None, "sha256-example"))

        # Repeated successful records remain idempotent and do not rewrite the
        # first validated success timestamp/hash.
        self.assertFalse(
            store.mark_opendota_match_detail_fetched(
                "match-42",
                "2026-12-10T12:20:00+00:00",
                "different-hash",
            )
        )
        with store.connect() as db:
            row = db.execute(
                "SELECT fetched_at_utc,payload_sha256,attempts,status "
                "FROM opendota_match_details WHERE match_id='match-42'"
            ).fetchone()
        self.assertEqual(
            row,
            ("2026-12-10T12:12:00+00:00", "sha256-example", 2, "SUCCESS"),
        )

    def test_failed_migration_rolls_back_schema_and_version(self):
        with connect_sqlite(self.path) as db:
            def broken_migration(connection):
                connection.execute("CREATE TABLE migration_partial (id INTEGER)")
                raise RuntimeError("simulated migration failure")

            with patch.object(store_module, "_create_schema_v1", side_effect=broken_migration):
                with self.assertRaisesRegex(RuntimeError, "simulated"):
                    migrate_schema(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertIsNone(
                db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_partial'").fetchone()
            )

    def test_newer_schema_is_rejected_without_mutation(self):
        with connect_sqlite(self.path) as db:
            db.execute("PRAGMA user_version=999")
            with self.assertRaisesRegex(RuntimeError, "newer than supported"):
                migrate_schema(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 999)

    def test_snapshot_and_forecasts_commit_or_rollback_together(self):
        with patch.dict("os.environ", {"DATA_DIR": self.temp.name}):
            store = Store()
            snapshot = {
                "snapshot_id": "snap-1",
                "captured_at_utc": "2026-12-10T12:00:00+00:00",
                "map_probability_forecasts": [
                    {"match_id": "map-1", "radiant_win_probability": 0.6}
                ],
            }
            store.save_snapshot(snapshot, "snapshot.json")
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM map_forecast_observations").fetchone()[0], 1)

            original = store._save_map_forecasts
            def fail_after_snapshot(db, forecasts, captured_at):
                original(db, forecasts, captured_at)
                raise RuntimeError("forced transaction failure")

            with patch.object(Store, "_save_map_forecasts", side_effect=fail_after_snapshot):
                with self.assertRaisesRegex(RuntimeError, "forced"):
                    store.save_snapshot({
                        "snapshot_id": "snap-2",
                        "captured_at_utc": "2026-12-10T12:01:00+00:00",
                        "map_probability_forecasts": [
                            {"match_id": "map-2", "radiant_win_probability": 0.7}
                        ],
                    }, "snapshot-2.json")
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM map_forecast_observations").fetchone()[0], 1)

    def test_parallel_readers_and_writers_preserve_all_rows(self):
        with patch.dict("os.environ", {"DATA_DIR": self.temp.name}):
            store = Store()
        errors = []
        start = threading.Barrier(5)

        def writer(worker_id):
            try:
                start.wait()
                for index in range(40):
                    store.set_state(f"writer-{worker_id}-{index}", index)
            except Exception as exc:  # surfaced in the main test thread
                errors.append(exc)

        def reader():
            try:
                start.wait()
                for _ in range(80):
                    store.get_state("writer-0-0")
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=writer, args=(0,)),
            threading.Thread(target=writer, args=(1,)),
            threading.Thread(target=writer, args=(2,)),
            threading.Thread(target=writer, args=(3,)),
            threading.Thread(target=reader),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(any(thread.is_alive() for thread in threads), "SQLite worker timed out")
        self.assertEqual(errors, [])
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM state").fetchone()[0], 160)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_checkpoint_backup_is_consistent_and_contains_wal_committed_rows(self):
        source = self.path
        backup = Path(self.temp.name) / "backup.sqlite3"
        with connect_sqlite(source) as db:
            db.execute("CREATE TABLE durable (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO durable(value) VALUES('committed-in-wal')")
        metrics = _sqlite_checkpoint_backup(source, backup)
        self.assertEqual(metrics["checkpoint_busy"], 0)
        self.assertEqual(metrics["integrity"], "ok")
        self.assertEqual(metrics["foreign_key_violations"], 0)
        self.assertGreater(metrics["backup_bytes"], 0)
        with sqlite3.connect(backup) as db:
            self.assertEqual(
                db.execute("SELECT value FROM durable").fetchone()[0],
                "committed-in-wal",
            )
        validation = _validate_sqlite_database(backup.read_bytes(), "test backup")
        self.assertEqual(validation["integrity"], "ok")

    def test_transaction_context_rolls_back_on_exception(self):
        with connect_sqlite(self.path) as db:
            db.execute("CREATE TABLE tx (value INTEGER)")
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with connect_sqlite(self.path) as db:
                db.execute("INSERT INTO tx VALUES (1)")
                raise RuntimeError("abort")
        with connect_sqlite(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tx").fetchone()[0], 0)



    def test_negative_schema_version_is_rejected_without_mutation(self):
        with connect_sqlite(self.path) as db:
            db.execute("PRAGMA user_version=-1")
            with self.assertRaisesRegex(RuntimeError, "schema version -1 is invalid"):
                migrate_schema(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], -1)
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='state'"
                ).fetchone()
            )


    def test_checkpoint_backup_rejects_missing_source_without_creating_database(self):
        source = self.path
        backup = Path(self.temp.name) / "missing-source-backup.sqlite3"
        with self.assertRaisesRegex(RuntimeError, "source database is missing"):
            _sqlite_checkpoint_backup(source, backup)
        self.assertFalse(source.exists())
        self.assertFalse(backup.exists())

    def test_checkpoint_backup_rejects_empty_source_without_replacing_existing_backup(self):
        source = self.path
        backup = Path(self.temp.name) / "existing-backup.sqlite3"
        source.write_bytes(b"")
        backup.write_bytes(b"previous-valid-backup")
        with self.assertRaisesRegex(RuntimeError, "source database is empty"):
            _sqlite_checkpoint_backup(source, backup)
        self.assertEqual(backup.read_bytes(), b"previous-valid-backup")

if __name__ == "__main__":
    unittest.main()
