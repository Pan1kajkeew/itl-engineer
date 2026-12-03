import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dota2.checkpoints import due_game_checkpoints
from dota2.fixtures import add_fixture, read_fixtures, remove_fixture
from dota2.identity import canonical_team
from dota2.live import normalize_live_game
from dota2.quality import age_seconds, evaluate_grade, freshness_status, parse_time
from dota2.reconcile import build_map_records, build_live_map_links


class Dota2Tests(unittest.TestCase):
    def test_canonical_team_aliases(self):
        self.assertEqual(canonical_team("Yandex"), "Team Yandex")
        self.assertEqual(canonical_team("Team Liquid"), "Team Liquid")
        self.assertIsNone(canonical_team("Other team"))

    def test_naive_timestamp_is_unknown(self):
        self.assertIsNone(parse_time("2026-12-03T10:00:00"))

    def test_age_and_freshness(self):
        self.assertEqual(
            age_seconds("2026-12-03T10:00:00Z", "2026-12-03T10:00:30Z"),
            30,
        )
        self.assertEqual(
            freshness_status("2026-12-03T10:00:00Z", "2026-12-03T10:02:00Z", 60),
            "STALE",
        )
        self.assertEqual(freshness_status(None, "2026-12-03T10:00:00Z"), "UNKNOWN")

    def test_grade_a_needs_independent_sources_and_result(self):
        base = {
            "source_count": 2,
            "identity_confirmed": True,
            "result_confirmed": True,
            "independent_source_families": 1,
            "teams": ["Team Yandex", "Opponent"],
            "start_time": 1796292000,
            "conflicts": [],
        }
        self.assertEqual(evaluate_grade(base), "C")
        base["independent_source_families"] = 2
        self.assertEqual(evaluate_grade(base), "A")

    def test_live_normalization_and_staleness(self):
        game = {
            "match_id": 100,
            "radiant_name": "Team Yandex",
            "dire_name": "Other",
            "game_time_seconds": 900,
            "last_update_time": 1796292000,
            "delay_seconds": 5,
            "radiant_score": 8,
            "dire_score": 4,
        }
        live = normalize_live_game(game, "2026-12-03T10:00:30Z", 60)
        self.assertEqual(live["match_id"], "100")
        self.assertEqual(live["freshness"], "FRESH")
        self.assertTrue(live["signal_eligible"])
        game["delay_seconds"] = 90
        live = normalize_live_game(game, "2026-12-03T10:00:30Z", 60)
        self.assertEqual(live["freshness"], "STALE")
        self.assertFalse(live["signal_eligible"])

    def test_checkpoints_are_only_due_once(self):
        self.assertEqual(
            due_game_checkpoints(15 * 60 + 10, {0, 10, 15}),
            [20] if 15 * 60 + 10 >= 20 * 60 else [],
        )
        self.assertEqual(due_game_checkpoints(20 * 60 + 5, {0, 10, 15}), [20])

    def test_map_link_requires_match_id_and_matching_teams(self):
        history = [{
            "match_id": 123,
            "radiant_name": "Team Liquid",
            "dire_name": "Opponent",
            "radiant_win": True,
            "duration": 2000,
            "start_time": 1796292000,
        }]
        maps = build_map_records(history)
        live = [{
            "match_id": "123",
            "radiant_team": "Team Liquid",
            "dire_team": "Opponent",
            "game_time_seconds": 900,
            "freshness": "FRESH",
            "data_age_seconds": 5,
        }]
        row = build_live_map_links(live, maps)[0]
        self.assertTrue(row["identity_confirmed"])
        self.assertFalse(row["result_confirmed"] is False)
        self.assertEqual(row["quality_grade"], "C")

    def test_fixture_add_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixtures.json"
            with patch("dota2.fixtures.FIXTURES_PATH", path):
                fixture, created = add_fixture(
                    "Team Liquid", "Opponent",
                    "2099-12-04T10:00:00Z", "BO3",
                    "Tournament organiser", "https://example.com/schedule"
                )
                self.assertTrue(created)
                self.assertEqual(len(read_fixtures()), 1)
                self.assertTrue(remove_fixture(fixture["id"]))
                self.assertEqual(read_fixtures(), [])


if __name__ == "__main__":
    unittest.main()
