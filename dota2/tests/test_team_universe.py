from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from dota2.team_universe import normalize_top_teams
from dota2.identity import canonical_team, set_dynamic_teams, set_model_top_teams, tracked_team_names, tracked_teams_by_tier


class TeamUniverseTests(unittest.TestCase):
    def tearDown(self):
        set_dynamic_teams([])
        set_model_top_teams([])

    def test_normalizes_and_sorts_top_150_by_opendota_rating(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        payload = [
            {"team_id": 1, "name": "Low", "tag": "LOW", "rating": 1100, "last_match_time": int((now - timedelta(days=2)).timestamp())},
            {"team_id": 2, "name": "High", "tag": "HI", "rating": 1400, "last_match_time": int((now - timedelta(days=4)).timestamp())},
            {"team_id": 3, "name": "Old", "tag": "OLD", "rating": 1300, "last_match_time": int((now - timedelta(days=300)).timestamp())},
            {"team_id": 2, "name": "Duplicate", "rating": 1500},
            {"team_id": 4, "name": "No rating", "last_match_time": int(now.timestamp())},
        ]
        rows = normalize_top_teams(payload, limit=150, now=now)
        self.assertEqual([x["name"] for x in rows], ["High", "Old", "Low"])
        self.assertEqual(rows[0]["rank"], 1)
        self.assertEqual(rows[0]["activity_status"], "ACTIVE")
        self.assertEqual(rows[1]["activity_status"], "INACTIVE")
        self.assertEqual(len({x["team_id"] for x in rows}), len(rows))


    def test_active_top150_filters_inactive_and_deduplicates_names(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        payload = [
            {"team_id": 10, "name": "Team Alpha", "rating": 1500,
             "last_match_time": int((now - timedelta(days=2)).timestamp())},
            {"team_id": 11, "name": "Old Team", "rating": 1700,
             "last_match_time": int((now - timedelta(days=300)).timestamp())},
            {"team_id": 12, "name": "LGD Gaming", "rating": 1300,
             "last_match_time": int((now - timedelta(days=30)).timestamp())},
            {"team_id": 13, "name": "LGD Gaming", "rating": 1250,
             "last_match_time": int((now - timedelta(days=3)).timestamp())},
            {"team_id": 14, "name": "Team Beta", "rating": 1400,
             "last_match_time": int((now - timedelta(days=1)).timestamp())},
        ]
        rows = normalize_top_teams(payload, limit=150, now=now, active_only=True)
        self.assertEqual({row["name"] for row in rows}, {"Team Alpha", "LGD Gaming", "Team Beta"})
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row["activity_status"] == "ACTIVE" for row in rows))
        lgd = next(row for row in rows if row["name"] == "LGD Gaming")
        self.assertEqual(lgd["team_id"], "13")
        self.assertEqual([row["name"] for row in rows], ["Team Alpha", "Team Beta", "LGD Gaming"])

    def test_dynamic_directory_adds_150_without_losing_pinned_focus_teams(self):
        dynamic = [
            {"team_id": "1", "name": "Team Alpha", "tag": "ALP"},
            {"team_id": "2", "name": "Team Beta", "tag": "BET"},
        ]
        set_dynamic_teams(dynamic)
        names = tracked_team_names()
        self.assertIn("Team Yandex", names)
        self.assertIn("Team Liquid", names)
        self.assertIn("Team Alpha", names)
        self.assertEqual(len(names), 10)
        self.assertEqual(len(tracked_teams_by_tier()["top150"]), 2)
        self.assertEqual(canonical_team("ALP"), "Team Alpha")

    def test_detail_rotation_only_selects_active_teams_and_advances_cursor(self):
        from dota2.team_universe import select_rotating_detail_teams

        teams = [
            {"name": "Alpha", "activity_status": "ACTIVE"},
            {"name": "Beta", "activity_status": "INACTIVE"},
            {"name": "Gamma", "activity_status": "ACTIVE"},
            {"name": "Delta", "activity_status": "ACTIVE"},
        ]
        selected, next_cursor = select_rotating_detail_teams(teams, cursor=2, limit=2)
        self.assertEqual(selected, ["Delta", "Alpha"])
        self.assertEqual(next_cursor, 1)

    def test_detail_rotation_handles_empty_or_zero_limit(self):
        from dota2.team_universe import select_rotating_detail_teams

        self.assertEqual(select_rotating_detail_teams([], cursor=0, limit=3), ([], 0))
        self.assertEqual(
            select_rotating_detail_teams([{"name": "A", "activity_status": "INACTIVE"}], 0, 3),
            ([], 0),
        )


    def test_historical_top10_is_tracked_without_changing_live_top150(self):
        set_dynamic_teams([
            {"team_id": "1", "name": "Team Alpha", "tag": "ALP"},
        ])
        set_model_top_teams([
            {"rank": 1, "team_id": "10", "name": "Team Yandex"},
            {"rank": 2, "team_id": "11", "name": "TEAM VISION"},
            {"rank": 3, "team_id": "12", "name": "Team Liquid"},
        ])
        self.assertEqual(
            tracked_team_names("historical_top10"),
            ["Team Yandex", "TEAM VISION", "Team Liquid"],
        )
        self.assertIn("TEAM VISION", tracked_team_names())
        self.assertEqual(tracked_team_names("top150"), ["Team Alpha"])
        self.assertEqual(canonical_team("TEAM VISION"), "TEAM VISION")
        self.assertIn("TEAM VISION", tracked_teams_by_tier()["historical_top10"])

    def test_static_aliases_are_never_overridden_by_directory(self):
        set_dynamic_teams([{"team_id": "100", "name": "Liquid", "tag": "LIQ"}])
        self.assertEqual(canonical_team("Liquid"), "Team Liquid")
        self.assertIn("Team Liquid", tracked_team_names())

    def test_unknown_dynamic_tags_are_not_aliased_when_ambiguous(self):
        set_dynamic_teams([
            {"team_id": "1", "name": "Team Alpha", "tag": "DUP"},
            {"team_id": "2", "name": "Team Beta", "tag": "DUP"},
        ])
        self.assertIsNone(canonical_team("DUP"))



    def test_malformed_win_loss_counts_do_not_abort_top_team_normalization(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        rows = normalize_top_teams(
            [{
                "team_id": 21, "name": "Team Resilient", "rating": 1200,
                "wins": "not-a-number", "losses": None,
                "last_match_time": int(now.timestamp()),
            }],
            now=now,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["wins"], 0)
        self.assertEqual(rows[0]["losses"], 0)

    def test_future_cache_timestamp_is_not_treated_as_fresh(self):
        from dota2.team_universe import CACHE_KEY, refresh_top_teams

        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        cached = {
            "fetched_at_utc": "2099-01-01T00:00:00Z",
            "teams": [{
                "team_id": "1", "name": "Cached Team", "rating": 1000,
                "wins": 1, "losses": 1, "activity_status": "ACTIVE",
            }],
        }

        class Store:
            def __init__(self):
                self.value = {CACHE_KEY: cached}
                self.writes = []

            def get_state(self, key, default=None):
                return self.value.get(key, default)

            def set_state(self, key, value):
                self.value[key] = value
                self.writes.append((key, value))

        store = Store()
        calls = []
        def fetcher():
            calls.append(True)
            return {
                "status": "OK",
                "teams": [{
                    "team_id": 2, "name": "Fresh Team", "rating": 1300,
                    "last_match_time": int(now.timestamp()),
                }],
                "meta": {"fetched_at_utc": now.isoformat()},
            }

        result = refresh_top_teams(store, now=now, fetcher=fetcher, limit=1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["cache"], "REFRESHED")
        self.assertEqual(result["teams"][0]["name"], "Fresh Team")

    def test_malformed_cached_team_rows_trigger_refresh_instead_of_crashing(self):
        from dota2.team_universe import CACHE_KEY, refresh_top_teams

        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        cached = {"fetched_at_utc": now.isoformat(), "teams": [None, "bad-row"]}

        class Store:
            def __init__(self):
                self.value = {CACHE_KEY: cached}

            def get_state(self, key, default=None):
                return self.value.get(key, default)

            def set_state(self, key, value):
                self.value[key] = value

        store = Store()
        result = refresh_top_teams(
            store,
            now=now,
            fetcher=lambda: {
                "status": "OK",
                "teams": [{
                    "team_id": 3, "name": "Recovered Team", "rating": 1100,
                    "last_match_time": int(now.timestamp()),
                }],
                "meta": {"fetched_at_utc": now.isoformat()},
            },
            limit=1,
        )
        self.assertEqual(result["cache"], "REFRESHED")
        self.assertEqual(result["teams"][0]["name"], "Recovered Team")

if __name__ == "__main__":
    unittest.main()
