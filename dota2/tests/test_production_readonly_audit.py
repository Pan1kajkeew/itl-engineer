import tempfile
import unittest
import zipfile
from pathlib import Path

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
