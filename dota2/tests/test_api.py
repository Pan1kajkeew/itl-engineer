import unittest
from unittest.mock import patch
from datetime import datetime, timezone

from dota2.api import API_VERSION, build_freshness, build_response, load_api_response


class Dota2tyApiContractTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
        self.authoritative_scheduler = {
            "status": "FRESH",
            "reason_code": "LAST_SUCCESS_WITHIN_ALLOWED_GAP",
            "last_successful_run_at_utc": "2026-12-08T19:59:00Z",
            "authoritative_source": "GitHubActionsWorkflowRuns",
            "remote_lookup_status": "OK",
        }
        self.scheduler_patch = patch(
            "dota2.api.fetch_authoritative_scheduler_health",
            return_value=self.authoritative_scheduler,
        )
        self.scheduler_mock = self.scheduler_patch.start()
        self.addCleanup(self.scheduler_patch.stop)
        self.snapshot = {
            "schema_version": 3,
            "snapshot_id": "snap-1",
            "captured_at_utc": "2026-12-08T19:55:00Z",
            "scheduler_health": {"status": "STALE", "reason_code": "SCHEDULE_GAP_EXCEEDED"},
            "runtime_health": {"status": "UNKNOWN", "reason_code": "RENDER_RUNTIME_NOT_REPORTED"},
            "target_teams": ["Team Yandex", "Team Liquid"],
            "top_150_teams": [{"name": "Team Yandex", "team_id": "9823272"}],
            "series_fixtures": [{"id": "series-1", "teams": ["Team Yandex", "Team Liquid"]}],
            "live_games": [],
            "map_records": [],
            "decision": {"series": "WAIT", "recommended_team": None},
            "team_analysis": {"fixture_lean": []},
            "bookmaker_data_used": False,
            "source_health": {"OpenDotaLive": {"status": "OK"}},
            "provider_budgets": {"OpenDota": {"status": "OK", "requests_month": 123}},
            "data_quality": {"grade": "B"},
            "post_match_details": [{
                "status": "OK",
                "match": {
                    "match_id": 1001,
                    "series_id": 77,
                    "start_time": 1796674322,
                    "radiant_name": "Team Yandex",
                    "dire_name": "Team Liquid",
                    "players": [
                        {"account_id": 11, "name": "Player A", "personaname": "Alias A", "player_slot": 0, "hero_id": 1, "lane_role": 1, "is_roaming": False, "kills": 5, "purchase_log": [{"time": 60, "key": "boots"}]},
                        {"account_id": 12, "name": "Player B", "personaname": "Alias B", "player_slot": 1, "hero_id": 2, "lane_role": 2},
                        {"account_id": 13, "name": "Player C", "personaname": "Alias C", "player_slot": 2, "hero_id": 3, "lane_role": 3},
                        {"account_id": 14, "name": "Player D", "personaname": "Alias D", "player_slot": 3, "hero_id": 4, "lane_role": 4},
                        {"account_id": 15, "name": "Player E", "personaname": "Alias E", "player_slot": 4, "hero_id": 5, "lane_role": 1},
                        {"account_id": 21, "name": "Player F", "personaname": "Alias F", "player_slot": 128, "hero_id": 6},
                        {"account_id": 22, "name": "Player G", "personaname": "Alias G", "player_slot": 129, "hero_id": 7},
                        {"account_id": 23, "name": "Player H", "personaname": "Alias H", "player_slot": 130, "hero_id": 8},
                        {"account_id": 24, "name": "Player I", "personaname": "Alias I", "player_slot": 131, "hero_id": 9},
                        {"account_id": 25, "name": "Player J", "personaname": "Alias J", "player_slot": 132, "hero_id": 10}
                    ]
                }
            }]
        }

    def test_freshness_uses_authoritative_scheduler_not_frozen_snapshot_status(self):
        # The snapshot deliberately contains an old STALE status. The API must
        # use the same request-time Actions history helper as Telegram /status.
        result = build_freshness(self.snapshot, self.now, 900)
        self.assertEqual(result["data_freshness"], "FRESH")
        self.assertEqual(result["scheduler"]["status"], "FRESH")
        self.assertEqual(
            result["scheduler"]["authoritative_source"],
            "GitHubActionsWorkflowRuns",
        )
        self.assertEqual(result["runtime_worker"]["status"], "UNKNOWN")
        self.assertEqual(result["age_seconds"], 300)
        self.scheduler_mock.assert_called_once_with(now=self.now)

    def test_source_freshness_is_per_source_and_recomputed_at_request_time(self):
        snapshot = dict(self.snapshot)
        snapshot["source_health"] = {
            "OpenDotaTeams": {
                "status": "OK",
                "cache": "HIT",
                "fetched_at_utc": "2026-12-08T16:00:00Z",
            },
            "OpenDotaProMatches": {
                "status": "OK",
                "meta": {"fetched_at_utc": "2026-12-08T19:44:59Z"},
                "records_received": 100,
            },
            "OpenDotaLive": {
                "status": "ERROR",
                "meta": {"fetched_at_utc": "2026-12-08T20:00:00Z"},
            },
            "PandaScoreSchedule": {
                "status": "PARTIAL",
                "fetched_at_utc": "2026-12-09T12:00:00Z",
            },
            "OpenDotaMatchDetails": {
                "status": "PARTIAL",
                "requested": 8,
                "successful": 3,
                "fetched_at_utc": "2026-12-08T19:59:30Z",
            },
        }
        result = build_freshness(snapshot, self.now)
        self.assertEqual(result["sources"]["OpenDotaTeams"]["status"], "FRESH")
        self.assertEqual(result["sources"]["OpenDotaProMatches"]["status"], "STALE")
        self.assertEqual(result["sources"]["OpenDotaLive"]["status"], "UNKNOWN")
        self.assertEqual(result["sources"]["PandaScoreSchedule"]["status"], "UNKNOWN")
        self.assertEqual(result["sources"]["OpenDotaMatchDetails"]["status"], "FRESH")

        status, quality = build_response("/api/v1/quality", snapshot, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(
            quality["source_health"]["OpenDotaProMatches"]["response_status"],
            "OK",
        )
        self.assertEqual(
            quality["source_health"]["OpenDotaProMatches"]["status"],
            "STALE",
        )
        self.assertEqual(quality["provider_budgets"]["OpenDota"]["requests_month"], 123)
        self.assertEqual(
            quality["source_freshness"]["OpenDotaTeams"]["stale_after_seconds"],
            43200,
        )

    def test_stale_snapshot_is_not_reported_fresh(self):
        result = build_freshness(self.snapshot, self.now, 120)
        self.assertEqual(result["data_freshness"], "STALE")

    def test_missing_or_invalid_timestamp_is_unknown(self):
        for value in (None, "bad-time"):
            snapshot = dict(self.snapshot, captured_at_utc=value)
            self.assertEqual(build_freshness(snapshot, self.now)["data_freshness"], "UNKNOWN")

    def test_future_timestamp_is_unknown(self):
        snapshot = dict(self.snapshot, captured_at_utc="2026-12-08T20:01:00Z")
        self.assertEqual(build_freshness(snapshot, self.now)["data_freshness"], "UNKNOWN")

    def test_health_is_process_health_even_when_snapshot_unavailable(self):
        status, body = build_response("/health", None, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "OK")

    def test_unavailable_snapshot_fails_closed_for_data_endpoints(self):
        status, body = build_response("/api/v1/teams", None, now=self.now, load_error="HTTPError")
        self.assertEqual(status, 503)
        self.assertEqual(body["status"], "UNKNOWN")

    def test_teams_endpoint_uses_canonical_snapshot_rows(self):
        status, body = build_response("/api/v1/teams", self.snapshot, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(body["target_teams"], ["Team Yandex", "Team Liquid"])
        self.assertEqual(body["top_150_teams"][0]["team_id"], "9823272")

    def test_series_endpoint_returns_canonical_series(self):
        status, body = build_response("/api/v1/series", self.snapshot, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(body["series"][0]["id"], "series-1")

    def test_decisions_never_invents_probability(self):
        status, body = build_response("/api/v1/decisions", self.snapshot, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(body["decision"]["series"], "WAIT")
        self.assertFalse(body["bookmaker_data_used"])
        self.assertNotIn("probability", body["decision"])

    def test_players_endpoint_groups_by_account_id_and_keeps_match_observations(self):
        status, body = build_response("/api/v1/players", self.snapshot, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["players"]), 10)
        player = next(row for row in body["players"] if row["account_id"] == 11)
        self.assertEqual(player["identity_status"], "ACCOUNT_ID_CONFIRMED")
        self.assertEqual(player["observations"][0]["team"], "Team Yandex")
        self.assertEqual(player["observations"][0]["purchase_log"][0]["key"], "boots")
        self.assertIn("not a verified position", player["observations"][0]["role_evidence"]["interpretation"])

    def test_rosters_are_per_match_lineups_not_current_team_rosters(self):
        status, body = build_response("/api/v1/rosters", self.snapshot, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(body["roster_scope"], "Observed per-match lineups only; not a current-team roster claim.")
        radiant = next(row for row in body["rosters"] if row["team"] == "Team Yandex")
        dire = next(row for row in body["rosters"] if row["team"] == "Team Liquid")
        self.assertEqual(radiant["roster_status"], "COMPLETE")
        self.assertEqual(radiant["player_count"], 5)
        self.assertEqual(radiant["players"][0]["account_id"], 11)
        self.assertEqual(dire["side"], "dire")

    def test_openapi_documents_player_and_roster_routes(self):
        from dota2.api import OPENAPI
        self.assertIn("/api/v1/players", OPENAPI["paths"])
        self.assertIn("/api/v1/rosters", OPENAPI["paths"])

    def test_unknown_route_is_not_found(self):
        status, body = build_response("/api/v1/not-real", self.snapshot, now=self.now)
        self.assertEqual(status, 404)
        self.assertEqual(body["status"], "NOT_FOUND")

    def test_api_contract_is_versioned(self):
        status, body = build_response("/api/v1/freshness", self.snapshot, now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(body["api_version"], API_VERSION)


    def test_process_health_does_not_fetch_remote_snapshot(self):
        class Provider:
            def load(self):
                raise AssertionError("process health must not fetch the snapshot")

        status, body = load_api_response("/health", Provider(), now=self.now)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "OK")


if __name__ == "__main__":
    unittest.main()
