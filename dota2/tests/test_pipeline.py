import unittest
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch


from dota2.checkpoints import due_game_checkpoints, pre_match_checkpoint
from dota2.collector import _series_collection_error
from dota2.fixtures import upcoming_fixtures
from dota2.identity import canonical_team
from dota2.live import normalize_live_game
from dota2.quality import age_seconds, evaluate_grade, freshness_status
from dota2.reconcile import build_map_records, build_live_map_links, build_fixture_map_candidates
from dota2.telegram_bot import is_target_match_details
from dota2.schedule import normalize_pandascore_fixture, sync_pandascore_fixtures


class PipelineTests(unittest.TestCase):
    def test_series_collection_error_preserves_keyerror_detail(self):
        report = _series_collection_error(KeyError("first_match_id"))
        self.assertEqual(report["model_status"], "COLLECTION_ERROR")
        self.assertFalse(report["numeric_probabilities_allowed"])
        self.assertEqual(report["error"]["type"], "KeyError")
        self.assertEqual(report["error"]["message"], "'first_match_id'")
        self.assertIn("KeyError: 'first_match_id'", report["blockers"][0])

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
        self.assertEqual(pre_match_checkpoint(13.0), 15)
        self.assertEqual(pre_match_checkpoint(7.5), 5)
        self.assertIsNone(pre_match_checkpoint(11.0))
        self.assertIsNone(pre_match_checkpoint(13.0, tolerance_seconds=30))
        self.assertIsNone(pre_match_checkpoint(-1.0))
        self.assertIsNone(pre_match_checkpoint(-2.4))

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

    def test_pandascore_fixture_normalization(self):
        scheduled = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        match = {
            "id": 987,
            "status": "not_started",
            "scheduled_at": scheduled,
            "modified_at": scheduled,
            "number_of_games": 3,
            "opponents": [
                {"opponent": {"name": "Team Yandex"}},
                {"opponent": {"name": "Opponent"}},
            ],
            "league": {"name": "Test League"},
            "tournament": {"name": "Playoffs"},
            "rescheduled": False,
            "games": [{"id": 55501, "position": 1, "status": "not_started"}],
        }
        fixture = normalize_pandascore_fixture(match)
        self.assertEqual(fixture["id"], "pandascore-987")
        self.assertEqual(fixture["series_format"], "BO3")
        self.assertEqual(fixture["verification"], "PANDASCORE_FIXTURE_RECORD_ONLY")
        self.assertEqual(fixture["status"], "not_started")
        self.assertEqual(fixture["games"][0]["pandascore_game_id"], "55501")
        self.assertEqual(fixture["games"][0]["map_number"], 1)

    def test_pandascore_fixture_accepts_all_configured_tracked_teams(self):
        scheduled = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        for team in ("Team Spirit", "PARIVISION", "1win Team", "Aurora Gaming",
                     "LGD Gaming", "GamerLegion"):
            fixture = normalize_pandascore_fixture({
                "id": 987,
                "status": "not_started",
                "scheduled_at": scheduled,
                "number_of_games": 3,
                "opponents": [
                    {"opponent": {"name": team}},
                    {"opponent": {"name": "Opponent"}},
                ],
            })
            self.assertIsNotNone(fixture, team)
            self.assertEqual(fixture["teams"][0], team)

    def test_pandascore_keeps_fixture_when_series_format_is_unknown(self):
        record = {
            "id": 919,
            "status": "not_started",
            "begin_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
            "number_of_games": None,
            "opponents": [
                {"opponent": {"name": "Team Liquid"}},
                {"opponent": {"name": "Opponent"}},
            ],
        }
        fixture = normalize_pandascore_fixture(record)
        self.assertIsNotNone(fixture)
        self.assertEqual(fixture["series_format"], "UNKNOWN")

    def test_pandascore_rejects_untracked_or_unknown_schedule(self):
        base = {
            "id": 1,
            "status": "not_started",
            "scheduled_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
            "number_of_games": 3,
            "opponents": [
                {"opponent": {"name": "Team A"}},
                {"opponent": {"name": "Team B"}},
            ],
        }
        self.assertIsNone(normalize_pandascore_fixture(base))
        no_time = dict(base, id=2, scheduled_at=None, begin_at=None)
        no_time["opponents"] = [
            {"opponent": {"name": "Team Liquid"}},
            {"opponent": {"name": "Team B"}},
        ]
        self.assertIsNone(normalize_pandascore_fixture(no_time))

    def test_pandascore_sync_is_idempotent_and_preserves_manual_fixtures(self):
        scheduled = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        match = {
            "id": 321,
            "status": "not_started",
            "scheduled_at": scheduled,
            "number_of_games": 5,
            "opponents": [
                {"opponent": {"name": "Team Liquid"}},
                {"opponent": {"name": "Opponent"}},
            ],
        }
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixtures.json"
            path.write_text('{"fixtures":[{"id":"manual-1","teams":["Team Yandex","Other"]}]}', encoding="utf-8")
            with patch("dota2.schedule.FIXTURES_PATH", path), \
                 patch("dota2.fixtures.FIXTURES_PATH", path), \
                 patch("dota2.schedule.fetch_upcoming_matches", return_value={"status":"OK","matches":[match]}), \
                 patch("dota2.schedule.fetch_running_matches", return_value={"status":"OK","matches":[]}):
                first = sync_pandascore_fixtures()
                second = sync_pandascore_fixtures()
                from dota2.fixtures import read_fixtures
                rows = read_fixtures()
            self.assertEqual(first["created"], 1)
            self.assertEqual(second["created"], 0)
            self.assertEqual(second["updated"], 0)
            self.assertEqual({x["id"] for x in rows}, {"manual-1", "pandascore-321"})

    def test_partial_pandascore_failure_does_not_delete_saved_fixtures(self):
        existing = {
            "fixtures": [
                {"id": "manual-1", "teams": ["Team Yandex", "Opponent"]},
                {"id": "pandascore-555", "teams": ["Team Liquid", "Opponent"]},
            ]
        }
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixtures.json"
            original = __import__("json").dumps(existing)
            path.write_text(original, encoding="utf-8")
            with patch("dota2.schedule.FIXTURES_PATH", path), \
                 patch("dota2.fixtures.FIXTURES_PATH", path), \
                 patch("dota2.schedule.fetch_upcoming_matches", return_value={"status":"ERROR","matches":[]}), \
                 patch("dota2.schedule.fetch_running_matches", return_value={"status":"OK","matches":[]}):
                result = sync_pandascore_fixtures()
            self.assertEqual(result["status"], "PARTIAL")
            self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
