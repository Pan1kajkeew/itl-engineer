from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dota2.historical_calibration import (
    build_walk_forward_features,
    deduplicate_matches,
    fit_temporal_calibration,
    normalize_pro_match,
    normalize_team_match,
    predict_map_probability,
    split_by_timestamp,
    update_from_recent_pro_matches,
)


class _MemoryStore:
    def __init__(self):
        self.values = {}

    def get_state(self, key, default=None):
        return self.values.get(key, default)

    def set_state(self, key, value):
        self.values[key] = value


class HistoricalCalibrationTests(unittest.TestCase):
    def test_normalizes_team_match_for_both_sides(self):
        radiant = normalize_team_match({
            "match_id": 10,
            "start_time": 1000,
            "radiant": True,
            "radiant_win": False,
            "opposing_team_id": 2,
            "opposing_team_name": "Team Beta",
        }, "Team Alpha")
        self.assertEqual(radiant["radiant_name"], "Team Alpha")
        self.assertEqual(radiant["dire_name"], "Team Beta")
        self.assertFalse(radiant["radiant_win"])

        dire = normalize_team_match({
            "match_id": 11,
            "start_time": 1001,
            "radiant": False,
            "radiant_win": True,
            "opposing_team_id": 1,
            "opposing_team_name": "Team Alpha",
        }, "Team Beta")
        self.assertEqual(dire["radiant_name"], "Team Alpha")
        self.assertEqual(dire["dire_name"], "Team Beta")
        self.assertTrue(dire["radiant_win"])

    def test_deduplicates_same_map_and_drops_conflicting_map(self):
        base = {
            "match_id": "1",
            "start_time": 100,
            "radiant_name": "A",
            "dire_name": "B",
            "radiant_win": True,
        }
        same = dict(base, source="second-source")
        conflict = dict(base, radiant_win=False)
        rows, conflict_count = deduplicate_matches([base, same, conflict])
        self.assertEqual(rows, [])
        self.assertEqual(conflict_count, 1)

        rows, conflict_count = deduplicate_matches([base, same])
        self.assertEqual(len(rows), 1)
        self.assertEqual(conflict_count, 0)

    def test_pro_match_normalization_requires_result_and_two_team_names(self):
        row = normalize_pro_match({
            "match_id": 1,
            "start_time": 123,
            "radiant_win": True,
            "radiant_name": "Team A",
            "dire_name": "Team B",
        })
        self.assertEqual(row["radiant_name"], "Team A")
        self.assertIsNone(normalize_pro_match({
            "match_id": 2,
            "start_time": 124,
            "radiant_name": "Team A",
            "dire_name": "Team B",
        }))

    def test_future_results_do_not_change_earlier_features(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        matches = []
        # Six prior observations provide a non-empty history for both sides.
        for index in range(6):
            matches.append({
                "match_id": str(index + 1),
                "start_time": int((base + timedelta(days=index)).timestamp()),
                "radiant_name": "Team A",
                "dire_name": "Team B",
                "radiant_win": index % 2 == 0,
            })
        target_time = int((base + timedelta(days=7)).timestamp())
        matches.append({
            "match_id": "target",
            "start_time": target_time,
            "radiant_name": "Team A",
            "dire_name": "Team B",
            "radiant_win": True,
        })
        start = int((base - timedelta(days=1)).timestamp())
        end = int((base + timedelta(days=30)).timestamp())
        rows_before, _, _ = build_walk_forward_features(matches, start, end)
        target_before = next(row for row in rows_before if row["match_id"] == "target")

        matches.append({
            "match_id": "future",
            "start_time": int((base + timedelta(days=8)).timestamp()),
            "radiant_name": "Team A",
            "dire_name": "Team B",
            "radiant_win": False,
        })
        rows_after, _, _ = build_walk_forward_features(matches, start, end)
        target_after = next(row for row in rows_after if row["match_id"] == "target")
        self.assertEqual(target_before["features"], target_after["features"])

    def test_simultaneous_maps_use_pre_timestamp_state(self):
        base = datetime(2026, 3, 1, tzinfo=timezone.utc)
        timestamp = int(base.timestamp())
        matches = []
        for index in range(6):
            matches.append({
                "match_id": str(index + 1),
                "start_time": timestamp + index * 86400,
                "radiant_name": "Team A",
                "dire_name": "Team B",
                "radiant_win": True,
            })
        same_time = timestamp + 7 * 86400
        matches.extend([
            {
                "match_id": "same-a",
                "start_time": same_time,
                "radiant_name": "Team A",
                "dire_name": "Team B",
                "radiant_win": True,
            },
            {
                "match_id": "same-b",
                "start_time": same_time,
                "radiant_name": "Team A",
                "dire_name": "Team B",
                "radiant_win": False,
            },
        ])
        rows, _, _ = build_walk_forward_features(
            matches, timestamp - 1, timestamp + 20 * 86400
        )
        same_rows = [row for row in rows if row["start_time"] == same_time]
        self.assertEqual(len(same_rows), 2)
        self.assertEqual(same_rows[0]["features"], same_rows[1]["features"])

    def test_chronological_split_never_divides_equal_timestamps(self):
        rows = [
            {"match_id": str(i), "start_time": stamp}
            for i, stamp in enumerate([1, 1, 2, 3, 3, 4, 5, 6, 6, 7])
        ]
        train, calibration, test = split_by_timestamp(rows)
        partitions = [train, calibration, test]
        timestamps = [
            {row["start_time"] for row in partition}
            for partition in partitions
        ]
        for stamp in {row["start_time"] for row in rows}:
            self.assertEqual(
                sum(stamp in group for group in timestamps),
                1,
                f"timestamp {stamp} was split across partitions",
            )
        self.assertLess(max(x["start_time"] for x in train), min(
            x["start_time"] for x in calibration
        ))
        self.assertLess(max(x["start_time"] for x in calibration), min(
            x["start_time"] for x in test
        ))

    def test_small_sample_is_explicitly_not_calibrated(self):
        report = fit_temporal_calibration([], now="2026-12-07T00:00:00Z")
        self.assertEqual(report["model_status"], "INSUFFICIENT_SAMPLE")
        self.assertFalse(report["numeric_probabilities_allowed"])
        self.assertIsNone(report["model"])

    def test_prediction_is_blocked_without_calibrated_model(self):
        self.assertEqual(
            predict_map_probability({"model_status": "CALIBRATION_FAILED"}, "A", "B"),
            {"status": "WAIT_MODEL_NOT_CALIBRATED", "probability": None},
        )

    def test_incremental_refit_waits_for_ten_new_map_results(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_path = root / "historical/top150_map_history.json.gz"
            report_path = root / "calibration/report.json"
            history_path.parent.mkdir(parents=True)
            report_path.parent.mkdir(parents=True)
            import gzip
            import json
            dataset = {
                "warmup_start_utc": (now - timedelta(days=545)).isoformat(),
                "lookback_days": 365,
                "top_teams": [{"name": "Team A"}],
                "matches": [],
                "collection": {},
            }
            with gzip.open(history_path, "wt", encoding="utf-8") as stream:
                json.dump(dataset, stream)
            report_path.write_text(json.dumps({
                "model_status": "INSUFFICIENT_SAMPLE",
                "numeric_probabilities_allowed": False,
            }), encoding="utf-8")
            store = _MemoryStore()

            nine = [
                {
                    "match_id": str(i),
                    "start_time": int((now - timedelta(minutes=i + 1)).timestamp()),
                    "radiant_win": bool(i % 2),
                    "radiant_name": "Team A",
                    "dire_name": "Team B",
                }
                for i in range(9)
            ]
            nine.append({
                "match_id": "external-only",
                "start_time": int((now - timedelta(minutes=2)).timestamp()),
                "radiant_win": True,
                "radiant_name": "Team C",
                "dire_name": "Team D",
            })
            first = update_from_recent_pro_matches(tmp, nine, store=store, now=now)
            self.assertFalse(first["refit_triggered"])
            self.assertEqual(first["new_maps_since_last_fit"], 9)

            tenth = [{
                "match_id": "10",
                "start_time": int((now - timedelta(minutes=20)).timestamp()),
                "radiant_win": True,
                "radiant_name": "Team A",
                "dire_name": "Team B",
            }]
            second = update_from_recent_pro_matches(tmp, tenth, store=store, now=now)
            self.assertTrue(second["refit_triggered"])
            self.assertEqual(second["new_maps_since_last_fit"], 0)
            self.assertEqual(second["model_status"], "INSUFFICIENT_SAMPLE")


if __name__ == "__main__":
    unittest.main()
