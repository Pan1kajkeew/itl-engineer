from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from dota2.forecast_audit import audit_map_forecast
from dota2.store import Store


class ForecastAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"DATA_DIR": self.temp_dir.name})
        self.env.start()
        self.store = Store()

    def tearDown(self):
        self.env.stop()
        self.temp_dir.cleanup()

    def test_exact_prematch_forecast_is_found_even_if_a_later_observation_exists(self):
        self.store.save_map_forecasts(
            [{
                "match_id": "9121880935",
                "status": "CALIBRATED",
                "radiant_team": "Team A",
                "dire_team": "Team B",
                "radiant_win_probability": 0.62,
                "dire_win_probability": 0.38,
            }],
            "2026-12-05T17:20:00+00:00",
        )
        self.store.save_map_forecasts(
            [{
                "match_id": "9121880935",
                "status": "CALIBRATED",
                "radiant_team": "Team A",
                "dire_team": "Team B",
                "radiant_win_probability": 0.58,
                "dire_win_probability": 0.42,
                "game_time_seconds": 900,
            }],
            "2026-12-05T18:10:00+00:00",
        )

        audit = audit_map_forecast(
            self.store,
            {"map_id": "9121880935", "start_time": 1796493300},
        )
        self.assertEqual(audit["status"], "PREMATCH_FORECAST_FOUND")
        self.assertTrue(audit["prediction_available"])
        self.assertEqual(audit["probability"], {"radiant": 0.62, "dire": 0.38})
        self.assertEqual(audit["timing"], "BEFORE_MAP_START")

    def test_post_start_observation_is_not_mislabeled_as_prematch_prediction(self):
        self.store.save_map_forecasts(
            [{
                "match_id": "9121880935",
                "status": "CALIBRATED",
                "radiant_team": "Team A",
                "dire_team": "Team B",
                "radiant_win_probability": 0.58,
                "dire_win_probability": 0.42,
                "game_time_seconds": 900,
            }],
            "2026-12-05T18:10:00+00:00",
        )
        audit = audit_map_forecast(
            self.store,
            {"map_id": "9121880935", "start_time": 1796493300},
        )
        self.assertEqual(audit["status"], "POST_START_BASELINE_ONLY")
        self.assertFalse(audit["prediction_available"])

    def test_missing_forecast_is_reported_as_missing_capture_not_model_miss(self):
        audit = audit_map_forecast(
            self.store,
            {"map_id": "9121880935", "start_time": 1796493300},
        )
        self.assertEqual(audit["status"], "NO_FORECAST_OBSERVATION_ARCHIVED")
        self.assertFalse(audit["prediction_available"])
        self.assertIn("missing pre-match capture", audit["reason"])

    def test_invalid_or_non_normalized_probabilities_are_not_counted_as_predictions(self):
        for index, (radiant, dire) in enumerate(
            ((float("nan"), 0.4), (0.7, 0.4), (1.0, 0.0), (False, 1.0))
        ):
            self.store.save_map_forecasts(
                [{
                    "match_id": f"invalid-probability-{index}",
                    "status": "CALIBRATED",
                    "radiant_team": "Team A",
                    "dire_team": "Team B",
                    "radiant_win_probability": radiant,
                    "dire_win_probability": dire,
                }],
                "2026-12-05T17:20:00+00:00",
            )
            audit = audit_map_forecast(
                self.store,
                {"map_id": f"invalid-probability-{index}", "start_time": 1796493300},
            )
            self.assertEqual(audit["status"], "PREMATCH_ATTEMPT_BLOCKED")
            self.assertFalse(audit["prediction_available"])
            self.assertIsNone(audit["probability"])

    def test_prestart_but_blocked_model_attempt_is_preserved(self):
        self.store.save_map_forecasts(
            [{
                "match_id": "9121880935",
                "status": "WAIT_MODEL_NOT_CALIBRATED",
                "radiant_team": "Team A",
                "dire_team": "Team B",
                "game_time_seconds": 0,
            }],
            "2026-12-05T17:20:00+00:00",
        )
        audit = audit_map_forecast(
            self.store,
            {"map_id": "9121880935", "start_time": 1796493300},
        )
        self.assertEqual(audit["status"], "PREMATCH_ATTEMPT_BLOCKED")
        self.assertEqual(audit["forecast_status"], "WAIT_MODEL_NOT_CALIBRATED")

    def test_conflicting_forecast_at_same_timestamp_cannot_replace_original(self):
        captured_at = "2026-12-05T17:20:00+00:00"
        self.store.save_map_forecasts(
            [{
                "match_id": "9121880935",
                "captured_at_utc": captured_at,
                "status": "CALIBRATED",
                "radiant_team": "Team A",
                "dire_team": "Team B",
                "radiant_win_probability": 0.62,
                "dire_win_probability": 0.38,
            }],
            captured_at,
        )
        self.store.save_map_forecasts(
            [{
                "dire_win_probability": 0.38,
                "radiant_win_probability": 0.62,
                "dire_team": "Team B",
                "radiant_team": "Team A",
                "status": "CALIBRATED",
                "captured_at_utc": captured_at,
                "match_id": "9121880935",
            }],
            captured_at,
        )

        with self.assertRaisesRegex(ValueError, "Conflicting map forecast observation"):
            self.store.save_map_forecasts(
                [{
                    "match_id": "9121880935",
                    "captured_at_utc": captured_at,
                    "status": "CALIBRATED",
                    "radiant_team": "Team A",
                    "dire_team": "Team B",
                    "radiant_win_probability": 0.51,
                    "dire_win_probability": 0.49,
                }],
                captured_at,
            )

        audit = audit_map_forecast(
            self.store,
            {"map_id": "9121880935", "start_time": 1796493300},
        )
        self.assertEqual(audit["probability"], {"radiant": 0.62, "dire": 0.38})
        self.assertEqual(audit["observations_found"], 1)


if __name__ == "__main__":
    unittest.main()
