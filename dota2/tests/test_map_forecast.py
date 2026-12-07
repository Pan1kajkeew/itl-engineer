from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from dota2.map_forecast import (
    audit_completed_map,
    build_confirmed_live_map_baselines,
)
from dota2.store import Store


def _model_report():
    return {
        "model_status": "CALIBRATED",
        "numeric_probabilities_allowed": True,
        "trained_at_utc": "2026-12-06T23:07:19+00:00",
        "model": {
            "base_weights": [0.0, 0.25, 0.35, 0.15],
            "platt_weights": [0.0, 1.0],
        },
        "latest_team_state": {
            "Team Yandex": {
                "rating": 1560.0,
                "recent_form": 0.70,
                "maps_seen": 120,
                "maps_last_90d": 20,
            },
            "Team Liquid": {
                "rating": 1510.0,
                "recent_form": 0.55,
                "maps_seen": 150,
                "maps_last_90d": 24,
            },
        },
    }


def _live_game(**overrides):
    game = {
        "match_id": "900001",
        "map_id": "900001",
        "map_number": 2,
        "radiant_team": "Team Yandex",
        "dire_team": "Team Liquid",
        "freshness": "FRESH",
        "signal_eligible": True,
        "data_age_seconds": 12,
        "captured_at_utc": "2026-12-07T10:00:00+00:00",
        "game_time_seconds": 1800,
        "radiant_score": 15,
        "dire_score": 12,
        "radiant_lead": 2300,
        "picks_bans": [{"hero_id": 1, "is_pick": True}],
    }
    game.update(overrides)
    return game


class MapForecastTests(unittest.TestCase):
    def test_exact_fresh_live_map_gets_prematch_baseline_only(self):
        rows = build_confirmed_live_map_baselines(
            [_live_game()],
            _model_report(),
            stale_after=60,
        )
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], "CALIBRATED")
        self.assertEqual(row["match_id"], "900001")
        self.assertEqual(row["map_number"], 2)
        self.assertGreater(row["radiant_win_probability"], 0.5)
        self.assertAlmostEqual(
            row["radiant_win_probability"] + row["dire_win_probability"],
            1.0,
            places=5,
        )
        self.assertEqual(row["forecast_type"], "PREMATCH_TEAM_FORM_BASELINE_FOR_CONFIRMED_LIVE_MAP")
        self.assertFalse(row["live_state_used"])
        self.assertFalse(row["bet_allowed"])
        self.assertEqual(row["decision"], "WAIT")
        self.assertFalse(row["bookmaker_data_used"])

    def test_stale_live_identity_does_not_get_numeric_probability(self):
        rows = build_confirmed_live_map_baselines(
            [_live_game(data_age_seconds=61)],
            _model_report(),
            stale_after=60,
        )
        self.assertEqual(rows[0]["status"], "WAIT_LIVE_IDENTITY_NOT_FRESH")
        self.assertIsNone(rows[0]["probability"])

    def test_unconfirmed_match_id_does_not_get_numeric_probability(self):
        rows = build_confirmed_live_map_baselines(
            [_live_game(match_id=None, map_id=None)],
            _model_report(),
        )
        self.assertEqual(rows[0]["status"], "WAIT_UNCONFIRMED_MAP_ID")
        self.assertIsNone(rows[0]["probability"])

    def test_unknown_team_side_does_not_get_numeric_probability(self):
        rows = build_confirmed_live_map_baselines(
            [_live_game(dire_team=None)],
            _model_report(),
        )
        self.assertEqual(rows[0]["status"], "WAIT_UNKNOWN_TEAM_SIDES")
        self.assertIsNone(rows[0]["probability"])

    def test_uncalibrated_model_keeps_probability_blocked(self):
        report = _model_report()
        report["model_status"] = "CALIBRATION_FAILED"
        report["numeric_probabilities_allowed"] = False
        rows = build_confirmed_live_map_baselines([_live_game()], report)
        self.assertEqual(rows[0]["status"], "WAIT_MODEL_NOT_CALIBRATED")
        self.assertIsNone(rows[0]["probability"])

    def test_insufficient_team_history_keeps_probability_blocked(self):
        report = _model_report()
        report["latest_team_state"]["Team Liquid"]["maps_seen"] = 2
        rows = build_confirmed_live_map_baselines([_live_game()], report)
        self.assertEqual(rows[0]["status"], "WAIT_INSUFFICIENT_TEAM_HISTORY")
        self.assertIsNone(rows[0]["probability"])


    def test_map_audit_scores_only_the_archived_probability_for_same_sides(self):
        forecast = {
            "match_id": "900001",
            "status": "CALIBRATED",
            "observed_at_utc": "2026-12-07T10:00:00+00:00",
            "trained_at_utc": "2026-12-06T23:07:19+00:00",
            "forecast_type": "PREMATCH_TEAM_FORM_BASELINE_FOR_CONFIRMED_LIVE_MAP",
            "radiant_team": "Team Yandex",
            "dire_team": "Team Liquid",
            "radiant_win_probability": 0.7,
            "dire_win_probability": 0.3,
        }
        result = {
            "map_id": "900001",
            "radiant_team": "Team Yandex",
            "dire_team": "Team Liquid",
            "radiant_win": True,
            "map_winner": "Team Yandex",
        }
        audit = audit_completed_map(result, forecast)
        self.assertEqual(audit["status"], "AUDITABLE")
        self.assertTrue(audit["correct"])
        self.assertAlmostEqual(audit["brier_score"], 0.09)
        self.assertAlmostEqual(audit["log_loss"], -__import__("math").log(0.7), places=7)

    def test_map_audit_blocks_same_id_when_radiant_dire_sides_differ(self):
        forecast = {
            "status": "CALIBRATED",
            "radiant_team": "Team Yandex",
            "dire_team": "Team Liquid",
            "radiant_win_probability": 0.7,
            "dire_win_probability": 0.3,
        }
        result = {
            "map_id": "900001",
            "radiant_team": "Team Liquid",
            "dire_team": "Team Yandex",
            "radiant_win": True,
            "map_winner": "Team Liquid",
        }
        audit = audit_completed_map(result, forecast)
        self.assertEqual(audit["status"], "FORECAST_IDENTITY_MISMATCH")
        self.assertFalse(audit["accuracy_scored"])

    def test_map_audit_distinguishes_no_archive_and_withheld_forecast(self):
        result = {
            "map_id": "900001",
            "radiant_team": "Team Yandex",
            "dire_team": "Team Liquid",
            "radiant_win": True,
        }
        self.assertEqual(
            audit_completed_map(result, None)["status"],
            "NO_ARCHIVED_FORECAST",
        )
        withheld = audit_completed_map(result, {
            "status": "WAIT_MODEL_NOT_CALIBRATED",
            "radiant_team": "Team Yandex",
            "dire_team": "Team Liquid",
        })
        self.assertEqual(withheld["status"], "FORECAST_WITHHELD")
        self.assertFalse(withheld["accuracy_scored"])

    def test_store_replaces_wait_with_first_calibrated_forecast_and_keeps_it_immutable(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"DATA_DIR": tmp}):
            store = Store()
            waiting = {
                "match_id": "900001",
                "status": "WAIT_MODEL_NOT_CALIBRATED",
                "observed_at_utc": "2026-12-07T09:00:00+00:00",
            }
            calibrated = {
                "match_id": "900001",
                "status": "CALIBRATED",
                "observed_at_utc": "2026-12-07T09:05:00+00:00",
                "radiant_team": "Team Yandex",
                "dire_team": "Team Liquid",
                "radiant_win_probability": 0.7,
                "dire_win_probability": 0.3,
            }
            corrected_later = dict(calibrated, radiant_win_probability=0.9, dire_win_probability=0.1)
            store.save_map_forecasts([waiting])
            store.save_map_forecasts([calibrated])
            store.save_map_forecasts([corrected_later])
            saved = store.get_map_forecast("900001")
            self.assertEqual(saved["observed_at_utc"], calibrated["observed_at_utc"])
            self.assertEqual(saved["radiant_win_probability"], 0.7)

    def test_map_forecast_captures_observation_time(self):
        rows = build_confirmed_live_map_baselines(
            [_live_game()],
            _model_report(),
            stale_after=60,
        )
        self.assertEqual(rows[0]["observed_at_utc"], "2026-12-07T10:00:00+00:00")
        self.assertEqual(rows[0]["game_time_seconds"], 1800)


if __name__ == "__main__":
    unittest.main()
