import unittest

from dota2.checkpoints import due_game_checkpoints, pre_match_checkpoint
from dota2.fixtures import upcoming_fixtures
from dota2.identity import canonical_team
from dota2.live import normalize_live_game
from dota2.quality import freshness_status
from dota2.reconcile import build_fixture_map_candidates, build_map_records


class PipelineTests(unittest.TestCase):
    def test_unknown_timestamp_is_not_fresh(self):
        self.assertEqual(freshness_status(None, "2026-12-03T10:00:00Z"), "UNKNOWN")

    def test_stale_after_60_seconds(self):
        self.assertEqual(
            freshness_status("2026-12-03T10:00:00Z", "2026-12-03T10:01:01Z"),
            "STALE",
        )

    def test_live_signal_requires_clock_and_timestamp(self):
        fresh = normalize_live_game({
            "match_id": 1, "radiant_name": "Team Yandex", "dire_name": "Other",
            "game_time": 600, "last_update_time": "2026-12-03T10:00:00Z",
            "delay_seconds": 10,
        }, "2026-12-03T10:00:20Z")
        unknown = normalize_live_game({
            "match_id": 2, "radiant_name": "Team Liquid", "dire_name": "Other",
            "game_time": 600,
        }, "2026-12-03T10:00:20Z")
        self.assertTrue(fresh["signal_eligible"])
        self.assertFalse(unknown["signal_eligible"])
        self.assertEqual(unknown["freshness"], "UNKNOWN")

    def test_team_identity_never_inferred_from_just_id(self):
        self.assertEqual(canonical_team("Yandex"), "Team Yandex")
        self.assertIsNone(canonical_team("Unknown Team"))

    def test_game_checkpoint_thresholds(self):
        self.assertEqual(due_game_checkpoints(20 * 60, {0, 10, 15}), [20])
        self.assertEqual(due_game_checkpoints(20 * 60, {0, 10, 15, 20}), [])
        self.assertEqual(pre_match_checkpoint(15.0), 15)
        self.assertEqual(pre_match_checkpoint(5.0), 5)
        self.assertEqual(pre_match_checkpoint(0.0), 0)

    def test_series_and_maps_are_separate(self):
        maps = build_map_records([{
            "match_id": 99, "radiant_name": "Team Yandex", "dire_name": "Rival",
            "start_time": 1796292000, "radiant_win": True, "duration": 2000,
        }])
        self.assertEqual(len(maps), 1)
        self.assertEqual(maps[0]["map_id"], "99")
        self.assertIsNone(maps[0]["series_id"])
        self.assertEqual(maps[0]["quality_grade"], "B")

        # A manual series fixture is not treated as an individual map.
        fixtures = [{
            "id": "fx1",
            "teams": ["Team Yandex", "Rival"],
            "scheduled_start_utc": "2026-12-03T10:00:00Z",
        }]
        candidates = build_fixture_map_candidates(fixtures, maps)
        self.assertEqual(candidates[0]["quality_grade"], "C")
        self.assertEqual(candidates[0]["status"], "CANDIDATES_ONLY")


if __name__ == "__main__":
    unittest.main()
