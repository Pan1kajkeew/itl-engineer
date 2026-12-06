from __future__ import annotations

import unittest

from dota2.live_worker import _assess_live_with_stable_anchor


class MemoryStore:
    def __init__(self, value=None):
        self.value = value

    def get_state(self, key, default=None):
        return self.value if self.value is not None else default

    def set_state(self, key, value):
        self.value = value


def game(captured_at):
    return {
        "match_id": "live-123",
        "radiant_team": "Team Yandex",
        "dire_team": "Team Liquid",
        "tracked_teams": ["Team Yandex", "Team Liquid"],
        "signal_eligible": True,
        "freshness": "FRESH",
        "data_age_seconds": 10,
        "source_delay_seconds": 5,
        "game_time_seconds": 1500,
        "radiant_score": 22,
        "dire_score": 18,
        "radiant_lead": 6200,
        "captured_at_utc": captured_at,
    }


class LiveWorkerAnchorTests(unittest.TestCase):
    def test_anchor_is_not_overwritten_by_30_second_poll(self):
        old = {
            "captured_at_utc": "2026-12-06T17:00:00Z",
            "direction": "radiant",
            "gold_lead": 5400,
            "kill_diff": 3,
            "game_time_seconds": 1200,
        }
        store = MemoryStore(old)
        result = _assess_live_with_stable_anchor(
            game("2026-12-06T17:00:30Z"),
            "2026-12-06T17:00:30Z",
            store,
        )
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(store.value, old)

    def test_confirmed_persistent_edge_returns_bet_and_names_team(self):
        old = {
            "captured_at_utc": "2026-12-06T17:00:00Z",
            "direction": "radiant",
            "gold_lead": 5400,
            "kill_diff": 3,
            "game_time_seconds": 1200,
        }
        store = MemoryStore(old)
        result = _assess_live_with_stable_anchor(
            game("2026-12-06T17:05:00Z"),
            "2026-12-06T17:05:00Z",
            store,
        )
        self.assertEqual(result["decision"], "BET")
        self.assertEqual(result["recommended_team"], "Team Yandex")
        self.assertEqual(result["market"], "current_map_winner")
        self.assertEqual(store.value["captured_at_utc"], "2026-12-06T17:05:00Z")


if __name__ == "__main__":
    unittest.main()
