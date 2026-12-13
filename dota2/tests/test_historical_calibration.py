from __future__ import annotations

import copy
import inspect
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dota2.identity import set_dynamic_teams
from dota2.historical_calibration import (
    build_walk_forward_features,
    deduplicate_matches,
    _select_platt_regularization,
    _team_holdout_coverage,
    _owner_top10_holdout_coverage,
    _load_owner_top10_teams,
    _owner_top10_diagnostics_from_saved_model,
    fit_temporal_calibration,
    collect_paginated_pro_history,
    build_history_team_universe,
    merge_history_and_official_teams,
    run_initial_backfill,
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
    def tearDown(self):
        # Incremental-refit tests can refresh the in-memory dynamic roster.
        # Keep test cases isolated from the rest of the repository's suite.
        set_dynamic_teams([])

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

    def test_matches_after_training_end_do_not_change_latest_prediction_state(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        matches = [{
            "match_id": str(index + 1),
            "start_time": int((base + timedelta(days=index)).timestamp()),
            "radiant_name": "Team A",
            "dire_name": "Team B",
            "radiant_win": index % 2 == 0,
        } for index in range(6)]
        training_start = int(base.timestamp())
        training_end = int((base + timedelta(days=10)).timestamp())

        rows_before, state_before, _ = build_walk_forward_features(
            matches, training_start, training_end
        )
        matches.append({
            "match_id": "future",
            "start_time": training_end + 86400,
            "radiant_name": "Team A",
            "dire_name": "Team B",
            "radiant_win": False,
        })
        rows_after, state_after, _ = build_walk_forward_features(
            matches, training_start, training_end
        )

        self.assertEqual(rows_before, rows_after)
        self.assertEqual(state_before, state_after)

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

    def test_map_predictor_rejects_non_finite_or_malformed_team_state(self):
        report = {
            "model_status": "CALIBRATED",
            "numeric_probabilities_allowed": True,
            "model": {"base_weights": [0.0, 0.25, 0.35, 0.15], "platt_weights": [0.0, 1.0]},
            "latest_team_state": {
                "Team A": {"rating": 1500.0, "recent_form": 0.6, "maps_seen": 120, "maps_last_90d": 20},
                "Team B": {"rating": 1450.0, "recent_form": 0.5, "maps_seen": 100, "maps_last_90d": 15},
            },
        }
        for field, value in (
            ("rating", float("nan")),
            ("rating", float("inf")),
            ("recent_form", float("nan")),
            ("recent_form", 1.1),
            ("maps_seen", float("inf")),
            ("maps_seen", 3.5),
            ("maps_last_90d", -2),
            ("maps_last_90d", 20.5),
            ("maps_last_90d", float("nan")),
        ):
            candidate = copy.deepcopy(report)
            candidate["latest_team_state"]["Team A"][field] = value
            result = predict_map_probability(candidate, "Team A", "Team B")
            self.assertEqual(result["status"], "WAIT_INVALID_TEAM_STATE", (field, value))
            self.assertIsNone(result["probability"])

    def test_map_predictor_rejects_invalid_weight_vectors(self):
        report = {
            "model_status": "CALIBRATED",
            "numeric_probabilities_allowed": True,
            "model": {"base_weights": [0.0, float("nan"), 0.0, 0.0], "platt_weights": [0.0, 1.0]},
            "latest_team_state": {
                "Team A": {"rating": 1500.0, "recent_form": 0.6, "maps_seen": 120, "maps_last_90d": 20},
                "Team B": {"rating": 1450.0, "recent_form": 0.5, "maps_seen": 100, "maps_last_90d": 15},
            },
        }
        result = predict_map_probability(report, "Team A", "Team B")
        self.assertEqual(result["status"], "WAIT_INVALID_MODEL")
        self.assertIsNone(result["probability"])

    def test_incremental_refit_waits_for_ten_new_map_results(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_path = root / "historical/top10_map_history.json.gz"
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
            first = update_from_recent_pro_matches(tmp, nine, store=store, now=now)
            self.assertFalse(first["refit_triggered"])
            self.assertEqual(first["new_maps_since_last_fit"], 9)

            tenth = [{
                "match_id": "external-only",
                "start_time": int((now - timedelta(minutes=20)).timestamp()),
                "radiant_win": True,
                "radiant_name": "Team C",
                "dire_name": "Team D",
            }]
            second = update_from_recent_pro_matches(tmp, tenth, store=store, now=now)
            self.assertTrue(second["refit_triggered"])
            self.assertEqual(second["new_maps_since_last_fit"], 0)
            self.assertEqual(second["model_status"], "INSUFFICIENT_SAMPLE")


    def test_platt_regularization_is_selected_by_expanding_time_cv(self):
        logits = []
        labels = []
        timestamps = []
        for index in range(400):
            value = ((index % 31) - 15) / 8.0
            probability = 1.0 / (1.0 + __import__("math").exp(-2.2 * value))
            pseudo_random = ((index * 73) % 997) / 997.0
            logits.append(value)
            labels.append(int(pseudo_random < probability))
            timestamps.append(1_750_000_000 + index * 60)

        selected, report = _select_platt_regularization(
            logits, labels, timestamps
        )
        self.assertIn(selected, (0.03, 0.01, 0.003, 0.001, 0.0003, 0.0001, 0.00003, 0.00001, 0.000003, 0.000001, 0.0000003, 0.0000001, 0.0))
        self.assertEqual(report["method"], "expanding_time_series_cv")
        self.assertEqual(report["status"], "SELECTED")
        self.assertGreaterEqual(report["fold_count"], 3)
        self.assertGreater(report["cv_observations"], 0)
        self.assertIn(str(selected), report["candidates"])

    def test_team_coverage_accounts_for_every_requested_top_team(self):
        test_rows = []
        probabilities = []
        for index in range(40):
            test_rows.append({
                "radiant_name": "Team Alpha",
                "dire_name": "Team Beta",
                "label": index % 2,
                "start_time": 1_800_000_000 + index,
            })
            probabilities.append(0.6 if index % 2 else 0.4)
        top_teams = [
            {"team_id": "1", "name": "Team Alpha", "rank": 1, "activity_status": "ACTIVE"},
            {"team_id": "2", "name": "Team Beta", "rank": 2, "activity_status": "ACTIVE"},
            {"team_id": "3", "name": "Team Gamma", "rank": 3, "activity_status": "INACTIVE"},
        ]
        matches = [
            {"start_time": 1_800_000_001, "radiant_name": "Team Alpha", "dire_name": "Team Beta"},
            {"start_time": 1_800_000_002, "radiant_name": "Team Alpha", "dire_name": "Team Beta"},
        ]
        coverage = _team_holdout_coverage(
            matches,
            test_rows,
            probabilities,
            top_teams,
            1_800_000_000,
            1_800_000_100,
        )
        self.assertEqual(coverage["top_n_requested"], 3)
        self.assertEqual(coverage["individual_team_models"], 0)
        self.assertEqual(coverage["top_n_with_lookback_history"], 2)
        self.assertEqual(coverage["top_n_with_minimum_holdout_sample"], 2)
        statuses = {row["name"]: row["status"] for row in coverage["teams"]}
        self.assertEqual(statuses["Team Alpha"], "SHARED_MODEL_DIAGNOSTIC_ONLY")
        self.assertEqual(statuses["Team Beta"], "SHARED_MODEL_DIAGNOSTIC_ONLY")
        self.assertEqual(statuses["Team Gamma"], "NO_HOLDOUT_OBSERVATIONS")


    def test_metrics_uses_actual_bin_count_in_ece_field(self):
        from dota2.historical_calibration import _metrics

        labels = [0, 0, 1, 1, 1, 0]
        probabilities = [0.1, 0.2, 0.7, 0.8, 0.6, 0.4]
        five_bin = _metrics(labels, probabilities, bins=5)
        ten_bin = _metrics(labels, probabilities, bins=10)
        self.assertIn("ece_5_bins", five_bin)
        self.assertNotIn("ece_10_bins", five_bin)
        self.assertIn("ece_10_bins", ten_bin)


    def test_paginated_pro_history_uses_less_than_cursor_and_stops_at_date_boundary(self):
        pages = {
            None: [
                {"match_id": 300, "start_time": 300, "radiant_win": True,
                 "radiant_name": "Team A", "dire_name": "Team B"},
                {"match_id": 299, "start_time": 250, "radiant_win": False,
                 "radiant_name": "Team C", "dire_name": "Team D"},
            ],
            299: [
                {"match_id": 298, "start_time": 200, "radiant_win": True,
                 "radiant_name": "Team A", "dire_name": "Team C"},
                {"match_id": 297, "start_time": 150, "radiant_win": False,
                 "radiant_name": "Team B", "dire_name": "Team D"},
            ],
            297: [
                {"match_id": 296, "start_time": 100, "radiant_win": True,
                 "radiant_name": "Team A", "dire_name": "Team D"},
            ],
        }
        seen_cursors = []

        def page_fetcher(cursor):
            seen_cursors.append(cursor)
            return {"status": "OK", "matches": pages[cursor]}

        result = collect_paginated_pro_history(
            start_timestamp=150,
            end_timestamp=400,
            page_fetcher=page_fetcher,
            max_pages=10,
            pause_seconds=0,
            page_size=2,
        )
        self.assertEqual(seen_cursors, [None, 299, 297])
        self.assertEqual(result["pages_requested"], 3)
        self.assertEqual(result["raw_pro_match_rows"], 5)
        self.assertEqual(result["unique_map_count"], 4)
        self.assertTrue(result["history_complete"])
        self.assertEqual(result["stop_reason"], "DATE_WINDOW_COMPLETE")
        self.assertEqual([x["match_id"] for x in result["matches"]], ["297", "298", "299", "300"])

    def test_paginated_pro_history_marks_page_limit_as_incomplete(self):
        rows = [
            {"match_id": 20, "start_time": 300, "radiant_win": True,
             "radiant_name": "Team A", "dire_name": "Team B"},
            {"match_id": 19, "start_time": 250, "radiant_win": False,
             "radiant_name": "Team C", "dire_name": "Team D"},
        ]
        result = collect_paginated_pro_history(
            start_timestamp=100,
            end_timestamp=400,
            page_fetcher=lambda cursor: {"status": "OK", "matches": rows},
            max_pages=1,
            pause_seconds=0,
            page_size=2,
        )
        self.assertFalse(result["history_complete"])
        self.assertEqual(result["stop_reason"], "MAX_PAGES_REACHED")

    def test_owner_top10_holdout_diagnostics_use_exact_provider_ids(self):
        start_ts = 100
        end_ts = 1000
        owner_teams = [{
            "dota2ty_team_key": "team-yandex",
            "canonical_name": "Team Yandex",
            "source_rank": 1,
            "cito_team_id": "56702",
            "opendota_team_id": "9823272",
            "mapping_status": "MATCH_LINKED",
        }]
        matches = [
            {"start_time": 150 + index, "radiant_team_id": "9823272",
             "dire_team_id": "20", "radiant_name": "Old Team Name",
             "dire_name": "Opponent"}
            for index in range(35)
        ]
        train_rows = [
            {"radiant_team_id": "9823272", "dire_team_id": "20"}
            for _ in range(8)
        ]
        calibration_rows = [
            {"radiant_team_id": "20", "dire_team_id": "9823272"}
            for _ in range(4)
        ]
        test_rows = []
        probabilities = []
        for index in range(30):
            if index % 2 == 0:
                test_rows.append({
                    "radiant_team_id": "9823272", "dire_team_id": "20",
                    "label": 1, "radiant_name": "Different Historical Alias",
                    "dire_name": "Opponent",
                })
                probabilities.append(0.8)
            else:
                test_rows.append({
                    "radiant_team_id": "20", "dire_team_id": "9823272",
                    "label": 0, "radiant_name": "Opponent",
                    "dire_name": "Team Yandex",
                })
                probabilities.append(0.2)

        report = _owner_top10_holdout_coverage(
            matches, train_rows, calibration_rows, test_rows, probabilities,
            start_ts, end_ts, owner_teams=owner_teams,
        )
        self.assertEqual(report["scope"],
                         "ONE_SHARED_GLOBAL_MAP_MODEL_WITH_OWNER_SELECTED_TOP10_HOLDOUT_DIAGNOSTICS")
        self.assertEqual(report["top_n_requested"], 1)
        team = report["teams"][0]
        self.assertEqual(team["canonical_name"], "Team Yandex")
        self.assertEqual(team["history_maps_lookback"], 35)
        self.assertEqual(team["train_maps"], 8)
        self.assertEqual(team["calibration_maps"], 4)
        self.assertEqual(team["holdout_maps"], 30)
        self.assertEqual(team["status"], "SHARED_MODEL_DIAGNOSTIC_ONLY")
        self.assertFalse(team["individual_calibrator_trained"])
        self.assertAlmostEqual(team["holdout_metrics"]["brier_score"], 0.04, places=6)

        unfit = _owner_top10_holdout_coverage(
            matches, train_rows, calibration_rows, test_rows, [],
            start_ts, end_ts, owner_teams=owner_teams,
        )
        self.assertEqual(unfit["teams"][0]["holdout_maps"], 30)
        self.assertEqual(
            unfit["teams"][0]["status"],
            "MODEL_NOT_FIT_OR_INCOMPLETE_HOLDOUT_OUTPUT",
        )
        self.assertIsNone(unfit["teams"][0]["holdout_metrics"])

    def test_owner_top10_identity_map_loads_ten_distinct_provider_ids(self):
        teams = _load_owner_top10_teams()
        self.assertEqual(len(teams), 10)
        self.assertEqual(len({row["opendota_team_id"] for row in teams}), 10)
        self.assertEqual(teams[0]["source_rank"], 1)
        self.assertEqual(teams[6]["source_rank"], 7)
        self.assertEqual(teams[7]["source_rank"], 7)

    def test_owner_top10_diagnostics_refresh_from_saved_weights_without_refitting(self):
        base = datetime(2025, 1, 1, tzinfo=timezone.utc)
        matches = []
        for index in range(600):
            radiant_yandex = index % 2 == 0
            radiant_name = "Team Yandex" if radiant_yandex else "Opponent"
            dire_name = "Opponent" if radiant_yandex else "Team Yandex"
            radiant_id = "9823272" if radiant_yandex else "20"
            dire_id = "20" if radiant_yandex else "9823272"
            matches.append({
                "match_id": str(index + 1),
                "start_time": int((base + timedelta(minutes=index)).timestamp()),
                "radiant_name": radiant_name,
                "dire_name": dire_name,
                "radiant_team_id": radiant_id,
                "dire_team_id": dire_id,
                "radiant_win": bool(index % 3),
            })
        end = base + timedelta(minutes=601)
        report = {
            "model_status": "CALIBRATED",
            "numeric_probabilities_allowed": True,
            "training_period": {
                "start_utc": base.isoformat(),
                "end_utc": end.isoformat(),
            },
            "model": {
                "base_weights": [0.0, 0.0, 0.0, 0.0],
                "platt_weights": [0.0, 0.0],
            },
        }
        original_weights = list(report["model"]["base_weights"])

        coverage = _owner_top10_diagnostics_from_saved_model(matches, report)

        self.assertEqual(coverage["top_n_requested"], 10)
        yandex = next(row for row in coverage["teams"]
                      if row["dota2ty_team_key"] == "team-yandex")
        self.assertGreater(yandex["train_maps"], 0)
        self.assertGreater(yandex["calibration_maps"], 0)
        self.assertGreaterEqual(yandex["holdout_maps"], 30)
        self.assertEqual(yandex["status"], "SHARED_MODEL_DIAGNOSTIC_ONLY")
        self.assertEqual(yandex["holdout_metrics"]["count"], yandex["holdout_maps"])
        self.assertEqual(report["model"]["base_weights"], original_weights)

    def test_history_team_universe_ranks_teams_and_marks_180d_activity(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        now_ts = int(now.timestamp())
        matches = [
            {
                "match_id": "1",
                "start_time": now_ts - 10 * 86400,
                "radiant_name": "Team Alpha",
                "dire_name": "Team Beta",
                "radiant_team_id": "1",
                "dire_team_id": "2",
                "radiant_win": True,
            },
            {
                "match_id": "2",
                "start_time": now_ts - 250 * 86400,
                "radiant_name": "Team Gamma",
                "dire_name": "Team Alpha",
                "radiant_team_id": "3",
                "dire_team_id": "1",
                "radiant_win": False,
            },
        ]
        states = {
            "Team Alpha": {"rating": 1620, "recent_form": 0.8, "maps_last_90d": 5},
            "Team Beta": {"rating": 1540, "recent_form": 0.6, "maps_last_90d": 2},
            "Team Gamma": {"rating": 1490, "recent_form": 0.4, "maps_last_90d": 0},
        }
        teams = build_history_team_universe(
            matches,
            states,
            now=now,
            lookback_start_timestamp=now_ts - 365 * 86400,
            limit=150,
        )
        self.assertEqual([row["name"] for row in teams], ["Team Alpha", "Team Beta", "Team Gamma"])
        self.assertEqual(teams[0]["activity_status"], "ACTIVE")
        self.assertEqual(teams[2]["activity_status"], "RECENT_365D")
        self.assertEqual(teams[0]["team_id"], "1")
        self.assertEqual(teams[0]["history_maps_lookback"], 2)

    def test_history_completeness_is_an_independent_quality_gate(self):
        base = datetime(2025, 1, 1, tzinfo=timezone.utc)
        matches = []
        for index in range(1200):
            matches.append({
                "match_id": str(index + 1),
                "start_time": int((base + timedelta(hours=index)).timestamp()),
                "radiant_name": "Team A",
                "dire_name": "Team B",
                "radiant_win": bool(index % 2),
            })
        report = fit_temporal_calibration(
            matches,
            now=base + timedelta(hours=1201),
            lookback_days=365,
            history_complete=False,
        )
        self.assertIn("history_completeness", report.get("quality_check_results", {}))
        self.assertFalse(report["quality_check_results"]["history_completeness"]["passed"])
        self.assertEqual(report["model_status"], "CALIBRATION_FAILED")
        self.assertFalse(report["numeric_probabilities_allowed"])


    def test_history_only_top_n_does_not_append_directory_only_teams(self):
        history = [
            {"name": "Team Alpha", "team_id": "1", "rating": 1650,
             "history_maps_lookback": 90, "activity_status": "ACTIVE"},
        ]
        official = [
            {"name": "Team Alpha", "team_id": "101", "rating": 1700},
            {"name": "Team Directory Only", "team_id": "2", "rating": 1900},
        ]
        rows = merge_history_and_official_teams(
            history, official, limit=10, include_official_only=False
        )
        self.assertEqual([row["name"] for row in rows], ["Team Alpha"])
        self.assertEqual(rows[0]["team_id"], "1")
        self.assertEqual(rows[0]["opendota_team_id"], "101")

    def test_merge_history_roster_uses_history_elo_and_fills_official_team_ids(self):
        history = [
            {"name": "Team Alpha", "team_id": None, "rating": 1650,
             "history_maps_lookback": 90, "activity_status": "ACTIVE"},
            {"name": "Team Beta", "team_id": "2", "rating": 1550,
             "history_maps_lookback": 45, "activity_status": "ACTIVE"},
        ]
        official = [
            {"name": "Team Alpha", "team_id": "101", "rating": 1700},
            {"name": "Team Gamma", "team_id": "3", "rating": 1600},
        ]
        rows = merge_history_and_official_teams(history, official, limit=3)
        self.assertEqual([row["name"] for row in rows], ["Team Alpha", "Team Gamma", "Team Beta"])
        alpha = next(row for row in rows if row["name"] == "Team Alpha")
        gamma = next(row for row in rows if row["name"] == "Team Gamma")
        self.assertEqual(alpha["team_id"], "101")
        self.assertEqual(alpha["rating"], 1650)
        self.assertEqual(alpha["opendota_rating"], 1700)
        self.assertEqual(gamma["history_maps_lookback"], 0)
        self.assertEqual(gamma["activity_status"], "ACTIVE")


    def test_short_final_page_without_older_boundary_is_incomplete(self):
        rows = [
            {"match_id": 20, "start_time": 300, "radiant_win": True,
             "radiant_name": "Team A", "dire_name": "Team B"},
            {"match_id": 19, "start_time": 250, "radiant_win": False,
             "radiant_name": "Team C", "dire_name": "Team D"},
        ]
        result = collect_paginated_pro_history(
            start_timestamp=100,
            end_timestamp=400,
            page_fetcher=lambda cursor: {"status": "OK", "matches": rows},
            max_pages=10,
            pause_seconds=0,
            page_size=100,
        )
        self.assertFalse(result["history_complete"])
        self.assertEqual(result["stop_reason"], "SOURCE_EXHAUSTED_BEFORE_DATE_BOUNDARY")

    def test_short_final_page_after_older_boundary_is_complete(self):
        rows = [
            {"match_id": 20, "start_time": 300, "radiant_win": True,
             "radiant_name": "Team A", "dire_name": "Team B"},
            {"match_id": 19, "start_time": 90, "radiant_win": False,
             "radiant_name": "Team C", "dire_name": "Team D"},
        ]
        result = collect_paginated_pro_history(
            start_timestamp=100,
            end_timestamp=400,
            page_fetcher=lambda cursor: {"status": "OK", "matches": rows},
            max_pages=10,
            pause_seconds=0,
            page_size=100,
        )
        self.assertTrue(result["history_complete"])
        self.assertEqual(result["stop_reason"], "SHORT_FINAL_PAGE_AFTER_DATE_BOUNDARY")

    def test_empty_page_before_boundary_is_incomplete(self):
        result = collect_paginated_pro_history(
            start_timestamp=100,
            end_timestamp=400,
            page_fetcher=lambda cursor: {"status": "OK", "matches": []},
            max_pages=10,
            pause_seconds=0,
            page_size=100,
        )
        self.assertFalse(result["history_complete"])
        self.assertEqual(result["stop_reason"], "EMPTY_PAGE_BEFORE_DATE_BOUNDARY")


    def test_default_backfill_uses_top10_and_deep_history_limits(self):
        parameters = inspect.signature(run_initial_backfill).parameters
        self.assertEqual(parameters["max_pages"].default, 5000)
        self.assertEqual(parameters["team_limit"].default, 10)
        self.assertEqual(parameters["lookback_days"].default, 7300)

    def test_full_history_mode_marks_short_final_page_as_source_exhausted(self):
        rows = [
            {"match_id": 20, "start_time": 300, "radiant_win": True,
             "radiant_name": "Team A", "dire_name": "Team B"},
            {"match_id": 19, "start_time": 250, "radiant_win": False,
             "radiant_name": "Team C", "dire_name": "Team D"},
        ]
        result = collect_paginated_pro_history(
            start_timestamp=0,
            end_timestamp=400,
            page_fetcher=lambda cursor: {"status": "OK", "matches": rows},
            max_pages=10,
            pause_seconds=0,
            page_size=100,
        )
        self.assertTrue(result["history_complete"])
        self.assertEqual(result["stop_reason"], "SOURCE_EXHAUSTED")

    def test_full_history_mode_marks_empty_page_as_source_exhausted(self):
        result = collect_paginated_pro_history(
            start_timestamp=0,
            end_timestamp=400,
            page_fetcher=lambda cursor: {"status": "OK", "matches": []},
            max_pages=10,
            pause_seconds=0,
        )
        self.assertTrue(result["history_complete"])
        self.assertEqual(result["stop_reason"], "SOURCE_EXHAUSTED")



    def test_normalizers_reject_boolean_match_ids_and_timestamps(self):
        team_row = {
            "match_id": 1, "start_time": True, "radiant": True,
            "radiant_win": True, "opposing_team_name": "Team Beta",
        }
        pro_row = {
            "match_id": True, "start_time": 1000, "radiant_win": True,
            "radiant_name": "Team Alpha", "dire_name": "Team Beta",
        }
        self.assertIsNone(normalize_team_match(team_row, "Team Alpha"))
        self.assertIsNone(normalize_pro_match(pro_row))
        pro_row["match_id"] = 1
        pro_row["start_time"] = True
        self.assertIsNone(normalize_pro_match(pro_row))

    def test_deduplicate_matches_skips_invalid_start_times_and_rejects_team_id_conflicts(self):
        base = {
            "match_id": "9001", "start_time": 1700000000,
            "radiant_name": "Team Alpha", "dire_name": "Team Beta",
            "radiant_team_id": "10", "dire_team_id": "20",
            "radiant_win": True,
        }
        invalid = dict(base, match_id="bad-time", start_time=float("inf"))
        conflict = dict(base, radiant_team_id="99")
        matches, conflicts = deduplicate_matches([invalid, base, conflict])
        self.assertEqual(matches, [])
        self.assertEqual(conflicts, 1)

    def test_deduplicate_matches_merges_missing_team_ids_from_richer_source(self):
        base = {
            "match_id": "9002", "start_time": 1700000000,
            "radiant_name": "Team Alpha", "dire_name": "Team Beta",
            "radiant_team_id": "", "dire_team_id": "",
            "radiant_win": False,
        }
        richer = dict(base, radiant_team_id="10", dire_team_id="20")
        matches, conflicts = deduplicate_matches([base, richer])
        self.assertEqual(conflicts, 0)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["radiant_team_id"], "10")
        self.assertEqual(matches[0]["dire_team_id"], "20")

    def test_paginated_history_does_not_use_boolean_values_as_cursor_ids(self):
        pages = []
        def page_fetcher(cursor):
            pages.append(cursor)
            return [{
                "match_id": True, "start_time": True, "radiant_win": True,
                "radiant_name": "Team Alpha", "dire_name": "Team Beta",
            }]

        result = collect_paginated_pro_history(
            0, 2_000_000_000, page_fetcher=page_fetcher,
            max_pages=2, pause_seconds=0, page_size=1,
        )
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["stop_reason"], "INVALID_CURSOR")
        self.assertEqual(pages, [None])


    def test_metrics_rejects_misaligned_labels_and_probabilities(self):
        from dota2.historical_calibration import _metrics
        with self.assertRaisesRegex(ValueError, "aligned"):
            _metrics([0, 1], [0.2])

    def test_metrics_rejects_non_finite_boolean_and_out_of_range_probabilities(self):
        from dota2.historical_calibration import _metrics
        for probability in (float("nan"), float("inf"), -0.01, 1.01, True):
            with self.subTest(probability=probability):
                with self.assertRaisesRegex(ValueError, "Probabilities"):
                    _metrics([0], [probability])

    def test_metrics_rejects_non_binary_labels_and_invalid_bin_count(self):
        from dota2.historical_calibration import _metrics
        with self.assertRaisesRegex(ValueError, "binary"):
            _metrics([2], [0.5])
        with self.assertRaisesRegex(ValueError, "positive integer"):
            _metrics([0], [0.5], bins=0)

    def test_metrics_report_roc_auc_precision_recall_f1_and_confusion_matrix(self):
        from dota2.historical_calibration import _metrics

        metrics = _metrics([0, 0, 1, 1], [0.1, 0.4, 0.35, 0.8])

        self.assertEqual(metrics["classification_threshold"], 0.5)
        self.assertEqual(metrics["roc_auc"], 0.75)
        self.assertEqual(metrics["precision"], 1.0)
        self.assertEqual(metrics["recall"], 0.5)
        self.assertAlmostEqual(metrics["f1"], 2 / 3, places=6)
        self.assertEqual(metrics["confusion_matrix"], {
            "true_positive": 1,
            "false_positive": 0,
            "true_negative": 2,
            "false_negative": 1,
        })

    def test_roc_auc_is_undefined_when_holdout_has_one_class(self):
        from dota2.historical_calibration import _metrics

        self.assertIsNone(_metrics([1, 1], [0.7, 0.8])["roc_auc"])
        self.assertEqual(_metrics([0, 1], [0.5, 0.5])["roc_auc"], 0.5)

if __name__ == "__main__":
    unittest.main()
