import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from dota2.sqlite_db import checkpoint_sqlite, connect_sqlite
from dota2.store import SCHEMA_VERSION, migrate_schema
from dota2.production_readonly_audit import (
    _safe_member_path,
    _validate_calibration_payload,
    _extract_zip_bytes,
)


class ProductionReadonlyAuditTests(unittest.TestCase):
    def _calibration_fixture(self):
        history = {
            "history_complete": True,
            "matches": [
                {"match_id": "m1", "start_time": 100},
                {"match_id": "m2", "start_time": 200},
                {"match_id": "m3", "start_time": 300},
                {"match_id": "m4", "start_time": 400},
            ],
        }
        model = {
            "train_match_ids": 2,
            "calibration_match_ids": 1,
            "test_match_ids": 1,
            "feature_names": ["elo", "form"],
        }
        report = {
            "history_complete": True,
            "model_status": "CALIBRATED",
            "blockers": [],
            "failed_quality_gates": [],
            "dataset": {"unique_map_count": 4, "conflicting_match_ids_dropped": 0},
            "sample_counts": {"total": 4, "train": 2, "calibration": 1, "test": 1},
            "features": ["elo", "form"],
            "quality_check_results": {
                "brier": {"passed": True},
                "ece": {"passed": True},
            },
        }
        return history, model, report

    def test_safe_member_path_accepts_nested_relative_path(self):
        self.assertEqual(
            _safe_member_path("historical/maps.json.gz").as_posix(),
            "historical/maps.json.gz",
        )

    def test_safe_member_path_rejects_traversal_absolute_and_backslash(self):
        for name in ("../outside", "/absolute/path", "history/../../outside", "a\\b", "./normalized"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    _safe_member_path(name)

    def test_zip_extraction_rejects_path_traversal_without_writing_outside(self):
        import io

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("../escaped.txt", b"no")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "extract"
            with self.assertRaises(ValueError):
                _extract_zip_bytes(buffer.getvalue(), root)
            self.assertFalse((Path(folder) / "escaped.txt").exists())

    def test_calibration_payload_reconciles_real_semantic_contract(self):
        history, model, report = self._calibration_fixture()
        result = _validate_calibration_payload(history, model, report)
        self.assertEqual(result["history_record_count"], 4)
        self.assertEqual(result["unique_match_id_count"], 4)
        self.assertEqual(result["duplicate_match_id_count"], 0)
        self.assertEqual(result["sample_counts"]["total"], 4)
        self.assertEqual(result["quality_checks_passed"], 2)


    def test_legacy_production_schema_migrates_on_isolated_copy_without_row_loss(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "legacy.sqlite3"
            with sqlite3.connect(database) as db:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("INSERT INTO state(key,value) VALUES('probe','preserve-me')")
                db.execute("CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)")
                db.execute("INSERT INTO sent_events(event_key,sent_at_utc) VALUES('evt-1','2026-12-10T00:00:00Z')")

            with connect_sqlite(database) as db:
                self.assertEqual(int(db.execute("PRAGMA user_version").fetchone()[0]), 0)
                self.assertEqual(int(db.execute("PRAGMA busy_timeout").fetchone()[0]), 30000)
                self.assertEqual(int(db.execute("PRAGMA foreign_keys").fetchone()[0]), 1)
                self.assertEqual(int(db.execute("PRAGMA synchronous").fetchone()[0]), 2)
                self.assertEqual(str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "wal")
                self.assertEqual(migrate_schema(db), SCHEMA_VERSION)
                self.assertEqual(migrate_schema(db), SCHEMA_VERSION)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM state").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sent_events").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT value FROM state WHERE key='probe'").fetchone()[0], "preserve-me")
                self.assertEqual(db.execute("SELECT COUNT(*) FROM opendota_match_details").fetchone()[0], 0)

            busy, log_frames, checkpointed_frames = checkpoint_sqlite(database, mode="TRUNCATE")
            self.assertEqual(busy, 0)
            self.assertGreaterEqual(checkpointed_frames, log_frames)
            with sqlite3.connect(database) as db:
                self.assertEqual(int(db.execute("PRAGMA user_version").fetchone()[0]), SCHEMA_VERSION)
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(db.execute("SELECT COUNT(*) FROM state").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sent_events").fetchone()[0], 1)

    def test_calibration_payload_fails_closed_on_duplicate_match_ids(self):
        history, model, report = self._calibration_fixture()
        history["matches"][1]["match_id"] = "m1"
        with self.assertRaises(ValueError):
            _validate_calibration_payload(history, model, report)

    def test_calibration_payload_fails_closed_on_split_mismatch(self):
        history, model, report = self._calibration_fixture()
        model["test_match_ids"] = 2
        with self.assertRaises(ValueError):
            _validate_calibration_payload(history, model, report)

    def test_calibration_payload_fails_closed_on_failed_quality_gate(self):
        history, model, report = self._calibration_fixture()
        report["quality_check_results"]["brier"]["passed"] = False
        with self.assertRaises(ValueError):
            _validate_calibration_payload(history, model, report)


if __name__ == "__main__":
    unittest.main()
