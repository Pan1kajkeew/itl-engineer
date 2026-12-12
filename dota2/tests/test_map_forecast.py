from __future__ import annotations

import unittest

from dota2.map_forecast import build_confirmed_live_map_baselines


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

    def test_live_map_baseline_rejects_non_finite_age_and_bad_age_policy(self):
        for age in (float("nan"), float("inf"), float("-inf")):
            rows = build_confirmed_live_map_baselines([_live_game(data_age_seconds=age)], _model_report())
            self.assertEqual(rows[0]["status"], "WAIT_LIVE_IDENTITY_NOT_FRESH")
            self.assertIsNone(rows[0]["probability"])
        rows = build_confirmed_live_map_baselines([_live_game()], _model_report(), stale_after=float("nan"))
        self.assertEqual(rows[0]["status"], "WAIT_INVALID_STALE_AGE_POLICY")
        self.assertIsNone(rows[0]["probability"])

    def test_map_baseline_never_emits_inconsistent_probability_pair(self):
        report = _model_report()
        report["model"]["base_weights"] = [0.0, float("nan"), 0.35, 0.15]
        rows = build_confirmed_live_map_baselines([_live_game()], report)
        self.assertEqual(rows[0]["status"], "WAIT_INVALID_MODEL")
        self.assertIsNone(rows[0]["probability"])


if __name__ == "__main__":
    unittest.main()
