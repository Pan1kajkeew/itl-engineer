import unittest

from dota2.checkpoints import due_game_checkpoints, pre_match_checkpoint
from dota2.fixtures import upcoming_fixtures
from dota2.identity import canonical_team
from dota2.live import normalize_live_game
from dota2.quality import age_seconds, evaluate_grade, freshness_status
from dota2.reconcile import build_map_records, build_live_map_links, build_fixture_map_candidates
from dota2.telegram_bot import is_target_match_details


class PipelineTests(unittest.TestCase):
    def test_team_identity(self):
        self.assertEqual(canonical_team("Yandex"), "Team Yandex")
        self.assertEqual(canonical_team("Team Liquid"), "Team Liquid")
        self.assertIsNone(canonical_team("Unknown"))

    def test_map_records_filter_and_deduplicate(self):
        rows = [
            {"match_id": 1, "radiant_name": "Team Yandex", "dire_name": "X",
             "start_time": 1796292000, "radiant_win": True, "duration": 2000},
            {"match_id": 1, "radiant_name": "Team Yandex", "dire_name": "X",
             "start_time": 1796292000, "radiant_win": True, "duration": 2000},
            {"match_id": 2, "radiant_name": "Other A", "dire_name": "Other B",
             "start_time": 1796292000, "radiant_win": False, "duration": 2000},
        ]
        maps = build_map_records(rows)
        self.assertEqual(len(maps), 1)
        self.assertEqual(maps[0]["map_id"], "1")
        self.assertEqual(maps[0]["map_winner"], "Team Yandex")
        self.assertEqual(maps[0]["quality_grade"], "C")

    def test_live_map_link_needs_exact_match_id_and_team_identity(self):
        maps = build_map_records([{
            "match_id": 123, "radiant_name": "Team Liquid", "dire_name": "Opponent",
            "start_time": 1796292000, "radiant_win": True, "duration": 2000,
        }])
        good = build_live_map_links([{
            "match_id": "123", "radiant_team": "Team Liquid", "dire_team": "Opponent",
            "game_time_seconds": 900, "game_minute": 15, "freshness": "FRESH",
            "data_age_seconds": 5,
        }], maps)[0]
        self.assertTrue(good["identity_confirmed"])
        self.assertEqual(good["quality_grade"], "C")  # same OpenDota source family

        bad = build_live_map_links([{
            "match_id": "123", "radiant_team": "Team Yandex", "dire_team": "Opponent",
            "game_time_seconds": 900, "game_minute": 15, "freshness": "FRESH",
            "data_age_seconds": 5,
        }], maps)[0]
        self.assertFalse(bad["identity_confirmed"])
        self.assertEqual(bad["quality_grade"], "D")

    def test_fixture_map_match_is_candidate_only(self):
        maps = build_map_records([{
            "match_id": 555, "radiant_name": "Team Liquid", "dire_name": "Opponent",
            "start_time": 1796292000, "radiant_win": True, "duration": 2000,
        }])
        fixtures = [{
            "id": "fixture-1",
            "teams": ["Team Liquid", "Opponent"],
            "scheduled_start_utc": "2026-12-03T10:00:00Z",
            "series_format": "BO3",
        }]
        result = build_fixture_map_candidates(fixtures, maps)
        self.assertEqual(result[0]["status"], "CANDIDATES_ONLY")
        self.assertEqual(result[0]["quality_grade"], "C")
        self.assertEqual(result[0]["candidate_maps"][0]["map_id"], "555")

    def test_live_signal_requires_known_fresh_timestamp_and_clock(self):
        captured = "2026-12-03T10:00:30Z"
        fresh = normalize_live_game({
            "match_id": 1, "radiant_name": "Team Yandex", "dire_name": "Other",
            "game_time_seconds": 910, "last_update_time": "2026-12-03T10:00:00Z",
            "delay_seconds": 5,
        }, captured)
        self.assertTrue(fresh["signal_eligible"])
        self.assertEqual(fresh["data_age_seconds"], 30)

        unknown = normalize_live_game({
            "match_id": 2, "radiant_name": "Team Liquid", "dire_name": "Other",
            "game_time_seconds": 910,
        }, captured)
        self.assertFalse(unknown["signal_eligible"])
        self.assertEqual(unknown["freshness"], "UNKNOWN")

        stale = normalize_live_game({
            "match_id": 3, "radiant_name": "Team Liquid", "dire_name": "Other",
            "game_time_seconds": 910, "last_update_time": "2026-12-03T09:59:00Z",
        }, captured)
        self.assertFalse(stale["signal_eligible"])
        self.assertEqual(stale["freshness"], "STALE")

    def test_live_team_id_resolution(self):
        live = normalize_live_game({
            "match_id": 77, "radiant_team_id": 777, "dire_name": "Other",
            "game_time_seconds": 600, "last_update_time": "2026-12-03T10:00:00Z",
        }, "2026-12-03T10:00:20Z", team_id_to_name={"777": "Team Liquid"})
        self.assertEqual(live["radiant_team"], "Team Liquid")
        self.assertTrue(live["signal_eligible"])

    def test_checkpoint_window_does_not_backfill(self):
        self.assertEqual(due_game_checkpoints(15 * 60 + 10, {0, 10}), [15])
        self.assertEqual(due_game_checkpoints(16 * 60 + 10, {0, 10}), [])
        self.assertEqual(due_game_checkpoints(20 * 60 + 5, {0, 10, 15}), [20])
        self.assertEqual(due_game_checkpoints(20 * 60 + 5, {0, 10, 15, 20}), [])

    def test_prematch_points(self):
        self.assertEqual(pre_match_checkpoint(15.0), 15)
        self.assertEqual(pre_match_checkpoint(5.0), 5)
        self.assertEqual(pre_match_checkpoint(0.0), 0)
        self.assertIsNone(pre_match_checkpoint(12.0))

    def test_freshness_helpers(self):
        self.assertEqual(age_seconds("2026-12-03T10:00:00Z", "2026-12-03T10:00:30Z"), 30)
        self.assertEqual(freshness_status(None, "2026-12-03T10:00:30Z"), "UNKNOWN")
        self.assertEqual(
            freshness_status("2026-12-03T09:59:00Z", "2026-12-03T10:00:30Z"),
            "STALE",
        )

    def test_match_details_are_restricted_to_target_teams(self):
        self.assertTrue(is_target_match_details({
            "radiant_name": "Team Liquid",
            "dire_name": "Opponent",
        }))
        self.assertTrue(is_target_match_details({
            "radiant_name": "Opponent",
            "dire_name": "Team Yandex",
        }))
        self.assertFalse(is_target_match_details({
            "radiant_name": "Other A",
            "dire_name": "Other B",
        }))


if __name__ == "__main__":
    unittest.main()
