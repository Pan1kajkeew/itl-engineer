from __future__ import annotations

import unittest

from dota2.odds_comparison import compare_two_way_prices


class OddsComparisonTests(unittest.TestCase):
    def test_calculates_overround_and_devig_market_probabilities(self):
        result = compare_two_way_prices(
            "Team A",
            "Team B",
            {"BetBoom": {"team_a": 1.70, "team_b": 2.20}},
        )
        row = result["prices"]["BetBoom"]
        self.assertEqual(row["status"], "OK")
        self.assertAlmostEqual(row["overround"], 0.04278, places=4)
        self.assertAlmostEqual(row["devig_probability"]["team_a"], 0.5641, places=3)
        self.assertFalse(result["bookmaker_data_used_by_model"])
        self.assertIsNone(row["model_comparison"])

    def test_model_comparison_requires_calibrated_status(self):
        pending = compare_two_way_prices(
            "Team A", "Team B",
            {"PARI": {"team_a": 1.8, "team_b": 2.0}},
            model_probability_a=0.62,
            model_status="NOT_CALIBRATED",
        )
        self.assertIsNone(pending["prices"]["PARI"]["model_comparison"])
        calibrated = compare_two_way_prices(
            "Team A", "Team B",
            {"PARI": {"team_a": 1.8, "team_b": 2.0}},
            model_probability_a=0.62,
            model_status="CALIBRATED",
        )
        self.assertAlmostEqual(
            calibrated["prices"]["PARI"]["model_comparison"]["market_edge_percentage_points"],
            9.37,
            places=1,
        )
        self.assertTrue(calibrated["prices"]["PARI"]["used_by_model"] is False)

    def test_invalid_decimal_odds_are_not_converted(self):
        result = compare_two_way_prices(
            "Team A", "Team B",
            {"BetBoom": {"team_a": 1.0, "team_b": None}},
        )
        self.assertEqual(result["prices"]["BetBoom"]["status"], "INVALID_OR_MISSING_ODDS")

    def test_invalid_team_or_probability_is_rejected(self):
        with self.assertRaises(ValueError):
            compare_two_way_prices("A", "A", {})
        with self.assertRaises(ValueError):
            compare_two_way_prices("A", "B", {}, model_probability_a=1.0)


if __name__ == "__main__":
    unittest.main()
