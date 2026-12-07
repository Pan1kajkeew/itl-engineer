from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from dota2.series_model import (
    _mean,
    _normalize_players,
    build_series_examples,
    normalize_series_match_detail,
    select_completed_series,
    _fit_series_model,
)


class SeriesModelTests(unittest.TestCase):
    def _series_maps(self):
        return [
            {"match_id": "101", "series_id": "77", "series_type": 1, "leagueid": 9,
             "start_time": 100, "radiant_name": "Team Alpha", "dire_name": "Team Beta",
             "radiant_win": True},
            {"match_id": "102", "series_id": "77", "series_type": 1, "leagueid": 9,
             "start_time": 110, "radiant_name": "Team Alpha", "dire_name": "Team Beta",
             "radiant_win": False},
            {"match_id": "103", "series_id": "77", "series_type": 1, "leagueid": 9,
             "start_time": 120, "radiant_name": "Team Alpha", "dire_name": "Team Beta",
             "radiant_win": True},
        ]

    def test_selects_completed_bo3_as_one_series(self):
        rows = select_completed_series(self._series_maps(), now=200, lookback_days=365)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["first_match_id"], "101")
        self.assertEqual(rows[0]["winner_team"], "Team Alpha")
        self.assertEqual(rows[0]["map_count"], 3)
        self.assertEqual([row["match_id"] for row in rows[0]["map_rows"]], ["101", "102", "103"])

    def test_never_infers_missing_series_identity(self):
        rows = self._series_maps()
        for row in rows:
            row["series_id"] = None
        self.assertEqual(select_completed_series(rows, now=200, lookback_days=365), [])

    def test_incomplete_bo5_is_not_a_completed_series(self):
        rows = self._series_maps()
        for row in rows:
            row["series_type"] = 2
        self.assertEqual(select_completed_series(rows, now=200, lookback_days=365), [])

    def test_rank_tier_is_not_converted_to_mmr(self):
        players = []
        for slot in range(10):
            players.append({
                "account_id": slot + 1,
                "player_slot": slot if slot < 5 else slot + 123,
                "rank_tier": 75,
                "gold_per_min": 600 - slot * 10,
                "xp_per_min": 700,
                "lane_role": (slot % 5) + 1 if slot % 5 < 4 else 4,
            })
        parsed = _normalize_players(
            {"players": players},
            {"radiant_name": "Team Alpha", "dire_name": "Team Beta"},
        )
        self.assertTrue(parsed)
        self.assertTrue(all(row["mmr"] is None for row in parsed))
        self.assertTrue(all(row["rank_tier"] == 75 for row in parsed))

    def test_missing_means_remain_unknown(self):
        self.assertIsNone(_mean([None, None], None))
        self.assertEqual(_mean([None, 10], None), 10.0)

    def test_series_feature_builder_does_not_read_current_map_performance(self):
        teams = ["Team Alpha"] * 5 + ["Team Beta"] * 5
        players = []
        for index, team in enumerate(teams):
            players.append({
                "account_id": str(index + 1),
                "team_name": team,
                "position": (index % 5) + 1,
                "position_source": "DIRECT",
                "rank_tier": 75,
                "mmr": None,
                "gold_per_min": 500,
                "xp_per_min": 600,
                "kills": 4,
                "deaths": 2,
                "assists": 8,
                "won_map": index < 5,
            })
        observations = []
        series_rows = []
        for sequence in range(3):
            start = 100 + sequence * 100
            key = f"1:{sequence + 1}:team alpha:team beta"
            match_id = str(sequence + 1)
            series_rows.append({
                "series_key": key, "series_id": str(sequence + 1),
                "start_time": start, "radiant_name": "Team Alpha",
                "dire_name": "Team Beta", "first_match_id": match_id,
                "winner_team": "Team Alpha",
            })
            # Change these stats between observations. Only observations strictly
            # before the target series may influence its features.
            current_players = [
                dict(
                    player,
                    gold_per_min=(600 + (int(player["account_id"]) - 1) if int(player["account_id"]) <= 5
                                 else 300 + (int(player["account_id"]) - 6)) + sequence * 1000,
                )
                for player in players
            ]
            observations.append({
                "match_id": match_id, "series_key": key,
                "start_time": start, "players": current_players,
            })
        examples, skipped = build_series_examples(series_rows, observations)
        self.assertEqual(len(examples), 1)
        self.assertGreater(examples[0]["start_time"], 200)
        # With one earlier observation per player at the second series, the
        # minimum history gate still blocks it; the third series is the first
        # eligible sample and uses only the first two histories.
        self.assertAlmostEqual(examples[0]["features"][2], 0.3, places=3)
        self.assertIn("INSUFFICIENT_PRE_SERIES_PLAYER_HISTORY", skipped)

    def test_model_never_emits_probability_with_small_dataset(self):
        report = _fit_series_model([], now="2026-12-08T00:00:00Z")
        self.assertEqual(report["model_status"], "COLLECTING_PLAYER_HISTORY")
        self.assertFalse(report["numeric_probabilities_allowed"])
        self.assertIsNone(report["model"])


if __name__ == "__main__":
    unittest.main()
