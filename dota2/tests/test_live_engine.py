from __future__ import annotations

import unittest

from dota2.live import normalize_live_game, tracked_live_games
from dota2.live_engine import assess_live_game


def live_game(**overrides):
    game = {
        "match_id": "match-123",
        "radiant_team": "Team Yandex",
        "dire_team": "Team Liquid",
        "tracked_teams": ["Team Yandex", "Team Liquid"],
        "signal_eligible": True,
        "freshness": "FRESH",
        "data_age_seconds": 12,
        "source_delay_seconds": 5,
        "game_time_seconds": 1500,
        "radiant_score": 22,
        "dire_score": 18,
        "radiant_lead": 6200,
        "captured_at_utc": "2026-12-03T17:05:00+00:00",
    }
    game.update(overrides)
    return game


def previous_state(**overrides):
    value = {
        "captured_at_utc": "2026-12-03T17:00:00+00:00",
        "direction": "radiant",
        "gold_lead": 5400,
        "kill_diff": 3,
        "game_time_seconds": 1200,
    }
    value.update(overrides)
    return value


class LiveEngineTests(unittest.TestCase):
    def test_requires_two_fresh_observations_before_candidate(self):
        result = assess_live_game(live_game())
        self.assertEqual(result["status"], "WAIT")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["candidate_team"], "Team Yandex")
        self.assertIn("observation", result)

    def test_confirmed_aligned_advantage_returns_lean(self):
        result = assess_live_game(live_game(), previous_state())
        self.assertEqual(result["status"], "LEAN")
        self.assertEqual(result["team"], "Team Yandex")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["candidate_team"], "Team Yandex")
        self.assertIsNone(result["recommended_team"])
        self.assertFalse(result["bet_allowed"])
        self.assertEqual(result["market"], "current_map_winner")
        self.assertEqual(result["direction"], "radiant")
        self.assertEqual(result["confirmation_gap_seconds"], 300)

    def test_large_persistent_edge_returns_strong_lean(self):
        result = assess_live_game(
            live_game(radiant_lead=9200, radiant_score=25, dire_score=18),
            previous_state(gold_lead=8100, kill_diff=5),
        )
        self.assertEqual(result["status"], "STRONG_LEAN")

    def test_stale_data_is_not_eligible(self):
        result = assess_live_game(live_game(data_age_seconds=61), previous_state())
        self.assertEqual(result["status"], "NOT_ELIGIBLE")
        self.assertEqual(result["decision"], "PASS")

    def test_misaligned_gold_and_kills_does_not_signal(self):
        result = assess_live_game(
            live_game(radiant_lead=6200, radiant_score=16, dire_score=20),
            previous_state(direction="radiant"),
        )
        self.assertEqual(result["status"], "WAIT")
        self.assertIsNone(result["direction"])

    def test_wrong_team_side_is_not_selected(self):
        result = assess_live_game(
            live_game(
                radiant_team="Untracked Team",
                tracked_teams=["Team Liquid"],
            ),
            previous_state(),
        )
        self.assertEqual(result["status"], "WAIT")
        self.assertEqual(result["decision"], "WAIT")
        self.assertIsNone(result["team"])

    def test_confirmation_must_be_within_three_to_fifteen_minutes(self):
        result = assess_live_game(
            live_game(),
            previous_state(captured_at_utc="2026-12-03T16:44:00+00:00"),
        )
        self.assertEqual(result["status"], "WAIT")

    def test_numeric_probability_is_never_emitted(self):
        result = assess_live_game(live_game(), previous_state())
        self.assertNotIn("probability", result)
        self.assertNotIn("win_probability", result)

    def test_non_finite_live_metrics_fail_closed(self):
        invalid_values = (
            ("data_age_seconds", float("nan")),
            ("data_age_seconds", float("inf")),
            ("source_delay_seconds", float("nan")),
            ("source_delay_seconds", -1),
            ("game_time_seconds", float("inf")),
            ("game_time_seconds", float("nan")),
            ("radiant_score", float("nan")),
            ("radiant_score", float("inf")),
            ("dire_score", float("-inf")),
            ("radiant_lead", float("nan")),
            ("radiant_lead", float("inf")),
        )
        for field, value in invalid_values:
            with self.subTest(field=field, value=value):
                result = assess_live_game(live_game(**{field: value}), previous_state())
                self.assertNotIn(result["status"], {"LEAN", "STRONG_LEAN"})
                self.assertIsNone(result.get("recommended_team"))
                self.assertFalse(result.get("bet_allowed", False))

    def test_live_normalizer_rejects_boolean_and_non_finite_timestamps(self):
        captured = "2026-12-03T17:05:00+00:00"
        game = {
            "match_id": 123,
            "radiant_name": "Team Yandex",
            "dire_name": "Team Liquid",
            "last_update_time": captured,
            "game_time_seconds": float("inf"),
            "start_time": float("nan"),
        }
        normalized = normalize_live_game(game, captured)
        self.assertIsNone(normalized["game_time_seconds"])
        self.assertIsNone(normalized["source_start_time"])
        self.assertFalse(normalized["signal_eligible"])

        game["game_time_seconds"] = True
        normalized = normalize_live_game(game, captured)
        self.assertIsNone(normalized["game_time_seconds"])

    def test_tracked_live_games_fails_closed_on_malformed_payload(self):
        captured = "2026-12-03T17:05:00+00:00"
        self.assertEqual(tracked_live_games(None, captured), [])
        self.assertEqual(tracked_live_games({"matches": None}, captured), [])
        self.assertEqual(tracked_live_games({"matches": {}}, captured), [])
        self.assertEqual(tracked_live_games({"matches": [None, "invalid"]}, captured), [])

    def test_negative_kill_scores_do_not_create_live_signal(self):
        result = assess_live_game(
            live_game(radiant_score=-1, dire_score=0),
            previous_state(),
        )
        self.assertEqual(result["status"], "WAIT")
        self.assertIsNone(result.get("recommended_team"))
        self.assertFalse(result.get("bet_allowed", False))


if __name__ == "__main__":
    unittest.main()
