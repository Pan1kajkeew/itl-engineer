import unittest

from dota2.checkpoints import due_game_checkpoints, pre_match_checkpoint
from dota2.live import normalize_live_game
from dota2.quality import age_seconds, freshness_status
from dota2.reconcile import build_series_records, build_map_records, build_series_map_candidates


class PipelineTests(unittest.TestCase):
    def test_unknown_timestamp_is_not_fresh(self):
        self.assertEqual(freshness_status(None, "2026-12-03T10:00:00Z"), "UNKNOWN")

    def test_stale_after_60_seconds(self):
        self.assertEqual(
            freshness_status("2026-12-03T10:00:00Z", "2026-12-03T10:01:01Z"),
            "STALE"
        )

    def test_live_signal_requires_clock_and_timestamp(self):
        fresh = normalize_live_game({
            "match_id": 1, "radiant_name": "Team Yandex", "dire_name": "Other",
            "game_time": 600, "last_update_time": 1796292000, "delay_seconds": 10
        }, "2026-12-03T00:00:00Z")
        unknown = normalize_live_game({
            "match_id": 2, "radiant_name": "Team Liquid", "dire_name": "Other",
            "game_time": 600
        }, "2026-12-03T00:00:00Z")
        self.assertFalse(unknown["signal_eligible"])
        by_id = normalize_live_game({
            "match_id": 3, "radiant_team_id": 777, "dire_name": "Other",
            "game_time": 600, "last_update_time": "2026-12-03T00:00:00Z"
        }, "2026-12-03T00:00:20Z", team_id_to_name={"777": "Team Liquid"})
        self.assertEqual(by_id["radiant_team"], "Team Liquid")
        self.assertTrue(by_id["signal_eligible"])
        self.assertIn(fresh["freshness"], ("FRESH", "STALE", "FUTURE_TIMESTAMP"))

    def test_game_checkpoint_buckets(self):
        self.assertEqual(due_game_checkpoints(20 * 60, {0, 10, 15, 20}), [29, 33, 40, 45, 50, 60])
        self.assertEqual(due_game_checkpoints(20 * 60, {0, 10, 15}), [20, 29, 33, 40, 45, 50, 60])

    def test_pre_match_schedule_points(self):
        self.assertEqual(pre_match_checkpoint(15.0), 15)
        self.assertEqual(pre_match_checkpoint(5.0), 5)
        self.assertEqual(pre_match_checkpoint(0.0), 0)

    def test_series_and_maps_are_separate(self):
        series = build_series_records([{
            "match_id": "p1", "name": "Yandex vs Rival", "status": "finished",
            "begin_at": "2026-12-03T10:00:00Z",
            "opponents": [
                {"team_id": 1, "name": "Team Yandex"},
                {"team_id": 2, "name": "Rival"}
            ],
            "results": [{"team_id": 1, "score": 2}, {"team_id": 2, "score": 0}]
        }])
        maps = build_map_records([{
            "match_id": 99, "radiant_name": "Team Yandex", "dire_name": "Rival",
            "start_time": 1796292000, "radiant_win": True, "duration": 2000
        }])
        candidates = build_series_map_candidates(series, maps)
        self.assertEqual(len(series), 1)
        self.assertEqual(len(maps), 1)
        self.assertIsNone(maps[0]["series_id"])
        self.assertEqual(candidates[0]["quality_grade"], "C")
        self.assertEqual(candidates[0]["status"], "CANDIDATES_ONLY")


if __name__ == "__main__":
    unittest.main()
