from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from dota2.api import (
    API_SCHEMA_VERSION,
    Dota2ApiService,
    _scheduler_health_at_request,
    create_server,
)


class FakeStore:
    def __init__(self, snapshot=None):
        self.snapshot = snapshot

    def latest_snapshot(self):
        if self.snapshot is None:
            return None
        return "dota2/output/latest.json", json.dumps(self.snapshot)


def sample_snapshot():
    return {
        "schema_version": 3,
        "snapshot_id": "snapshot-123",
        "captured_at_utc": "2026-12-08T12:00:00Z",
        "target_teams": ["Team Yandex", "Team Liquid"],
        "top_150_teams": [
            {"team_id": "9823272", "name": "Team Yandex", "rank": 1},
            {"team_id": "2163", "name": "Team Liquid", "rank": 2},
        ],
        "historical_top10_teams": [
            {"team_id": "9823272", "name": "Team Yandex", "diagnostic_status": "SHARED_MODEL_DIAGNOSTIC_ONLY"}
        ],
        "series_fixtures": [
            {
                "id": "fixture-1",
                "teams": ["Team Yandex", "Team Liquid"],
                "series_format": "BO3",
                "verification": "PANDASCORE_FIXTURE_RECORD_ONLY",
            },
            {
                "id": "fixture-2",
                "teams": ["Team Spirit", "PARIVISION"],
                "series_format": "BO3",
            },
        ],
        "map_records": [
            {
                "map_id": "123456",
                "teams": ["Team Yandex", "Team Liquid"],
                "map_winner": "Team Yandex",
                "quality_grade": "C",
            }
        ],
        "live_games": [
            {
                "match_id": "live-1",
                "radiant_team": "Team Yandex",
                "dire_team": "Team Liquid",
                "freshness": "UNKNOWN",
                "signal_eligible": False,
            }
        ],
        "post_match_details": [
            {
                "status": "OK",
                "meta": {"fetched_at_utc": "2026-12-08T12:07:45Z"},
                "match": {
                    "match_id": "123456",
                    "players": [
                        {
                            "account_id": 777,
                            "personaname": "ObservedPlayer",
                            "hero_id": 1,
                            "player_slot": 0,
                            "lane_role": 1,
                            "gold_per_min": 500,
                            "xp_per_min": 600,
                        },
                        {
                            "account_id": 0,
                            "personaname": "AnonymousSlot",
                            "player_slot": 128,
                        },
                    ],
                },
            }
        ],
        "calibration_model": {
            "status": "CALIBRATED",
            "numeric_probabilities_allowed": True,
            "team_scope": "ONE_SHARED_GLOBAL_MAP_MODEL",
        },
        "series_calibration_model": {
            "status": "COLLECTING_PLAYER_HISTORY",
            "numeric_probabilities_allowed": False,
            "sample_counts": {"usable_series_examples": 5},
            "blockers": ["Insufficient pre-series player history"],
        },
        "forecast": {
            "live_probability_model_status": "NOT_CALIBRATED",
            "series_model_status": "COLLECTING_PLAYER_HISTORY",
        },
        "map_probability_forecasts": [
            {
                "match_id": "123456",
                "status": "CALIBRATED",
                "radiant_team": "Team Yandex",
                "dire_team": "Team Liquid",
                "radiant_win_probability": 0.53,
                "dire_win_probability": 0.47,
            },
            {
                "match_id": "789",
                "status": "NOT_CALIBRATED",
                "radiant_win_probability": 0.90,
                "dire_win_probability": 0.10,
            },
        ],
        "decision": {
            "series": "WAIT",
            "recommended_team": None,
            "current_map": "WAIT",
            "map_recommended_team": None,
            "reason": ["No fixture passes all decision gates."],
        },
        "data_quality": {"tracked_history_maps": 1, "live_games": 1},
        "source_health": {
            "OpenDotaLive": {
                "status": "OK",
                "meta": {"fetched_at_utc": "2020-01-01T00:00:00Z"},
            },
            "PandaScoreSchedule": {"status": "OK"},
        },
        "bookmaker_data_used": False,
    }


class Dota2ApiServiceTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = sample_snapshot()
        self.service = Dota2ApiService(store=FakeStore(self.snapshot), token="api-test-token")

    def get(self, path, query=None, token="api-test-token"):
        auth = f"Bearer {token}" if token else None
        return self.service.handle_get(path, query=query or {}, authorization=auth)

    def test_health_and_ready_endpoints(self):
        status, data = self.get("/healthz", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")

        status, data = self.get("/readyz", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ready")
        self.assertEqual(data["snapshot_id"], "snapshot-123")

    def test_versioned_snapshot_envelope_uses_existing_snapshot(self):
        status, payload = self.get("/v1/snapshot")
        self.assertEqual(status, 200)
        self.assertEqual(payload["api_version"], "v1")
        self.assertEqual(payload["schema_version"], API_SCHEMA_VERSION)
        self.assertEqual(payload["meta"]["snapshot_schema_version"], 3)
        self.assertEqual(payload["data"]["snapshot_id"], "snapshot-123")

    def test_teams_keep_runtime_directory_and_historical_cohorts_separate(self):
        status, payload = self.get("/v1/teams")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["tracked"], ["Team Yandex", "Team Liquid"])
        self.assertEqual(len(payload["data"]["directory"]), 2)
        self.assertEqual(len(payload["data"]["historical_top10"]), 1)
        self.assertIn("not equivalent", payload["data"]["cohort_semantics"]["tracked"])

    def test_players_preserve_identity_provenance(self):
        status, payload = self.get("/v1/players")
        self.assertEqual(status, 200)
        rows = payload["data"]
        confirmed = next(row for row in rows if row["display_name"] == "ObservedPlayer")
        anonymous = next(row for row in rows if row["display_name"] == "AnonymousSlot")
        self.assertEqual(confirmed["player_id"], "777")
        self.assertEqual(confirmed["identity_status"], "ACCOUNT_ID_CONFIRMED")
        self.assertEqual(confirmed["observed_at_utc"], "2026-12-08T12:07:45Z")
        self.assertEqual(confirmed["detail_fetched_at_utc"], "2026-12-08T12:07:45Z")
        self.assertEqual(confirmed["snapshot_captured_at_utc"], "2026-12-08T12:00:00Z")
        self.assertIsNone(anonymous["player_id"])
        self.assertEqual(anonymous["identity_status"], "MATCH_LOCAL_ONLY")

    def test_player_observed_at_falls_back_to_snapshot_only_without_detail_timestamp(self):
        changed = sample_snapshot()
        del changed["post_match_details"][0]["meta"]
        service = Dota2ApiService(store=FakeStore(changed), token="api-test-token")
        status, payload = service.handle_get(
            "/v1/players",
            authorization="Bearer api-test-token",
        )
        self.assertEqual(status, 200)
        player = next(row for row in payload["data"] if row["display_name"] == "ObservedPlayer")
        self.assertEqual(player["observed_at_utc"], "2026-12-08T12:00:00Z")
        self.assertIsNone(player["detail_fetched_at_utc"])

    def test_missing_roster_intervals_are_reported_not_fabricated(self):
        status, payload = self.get("/v1/rosters")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["items"], [])
        self.assertEqual(
            payload["data"]["coverage_status"],
            "NOT_AVAILABLE_IN_CURRENT_SNAPSHOT",
        )

    def test_series_filter_and_id_lookup(self):
        status, payload = self.get("/v1/series", query={"team": ["Yandex"]})
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["data"]), 1)
        self.assertEqual(payload["data"][0]["id"], "fixture-1")

        status, payload = self.get("/v1/series/fixture-2")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["id"], "fixture-2")

        status, payload = self.get("/v1/series/unknown")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "SERIES_NOT_FOUND")

    def test_matches_use_exact_existing_map_id(self):
        status, payload = self.get("/v1/matches/123456")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["map_id"], "123456")

        status, payload = self.get("/v1/matches/other")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "MATCH_NOT_FOUND")

    def test_live_endpoint_does_not_invent_live_probability(self):
        status, payload = self.get("/v1/live")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"][0]["signal_eligible"], False)
        self.assertNotIn("win_probability", payload["data"][0])

    def test_forecast_endpoint_only_exposes_calibrated_map_baseline(self):
        status, payload = self.get("/v1/forecast")
        self.assertEqual(status, 200)
        data = payload["data"]
        self.assertEqual(data["map"]["probability_type"], "PREMATCH_MAP_BASELINE_ONLY")
        self.assertEqual(len(data["map"]["forecasts"]), 1)
        self.assertEqual(data["map"]["forecasts"][0]["match_id"], "123456")
        self.assertFalse(data["series"]["numeric_probabilities_allowed"])
        self.assertIsNone(data["series"]["numeric_probability"])
        self.assertEqual(data["live"]["status"], "NOT_CALIBRATED")
        self.assertFalse(data["live"]["numeric_probabilities_allowed"])

    def test_uncalibrated_map_model_suppresses_numeric_forecasts(self):
        changed = sample_snapshot()
        changed["calibration_model"]["numeric_probabilities_allowed"] = False
        service = Dota2ApiService(store=FakeStore(changed), token="api-test-token")
        status, payload = service.handle_get(
            "/v1/forecast", authorization="Bearer api-test-token"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["map"]["forecasts"], [])

    def test_decision_preserves_wait_and_no_bookmaker_data(self):
        status, payload = self.get("/v1/decision")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["decision"]["series"], "WAIT")
        self.assertEqual(payload["data"]["decision"]["current_map"], "WAIT")
        self.assertFalse(payload["data"]["bookmaker_data_used"])

    def test_api_scheduler_status_uses_same_authoritative_source_as_telegram(self):
        snapshot_scheduler = {
            "status": "FRESH",
            "last_successful_run_at_utc": "2026-12-08T10:27:31Z",
        }
        authoritative = {
            "status": "STALE",
            "reason_code": "SCHEDULE_GAP_EXCEEDED",
            "age_seconds": 20750,
            "estimated_missed_intervals": 69,
            "authoritative_source": "GitHubActionsWorkflowRuns",
            "remote_lookup_status": "OK",
        }
        with patch("dota2.api.fetch_authoritative_scheduler_health", return_value=authoritative) as fetch:
            current = _scheduler_health_at_request(
                snapshot_scheduler,
                "2026-12-08T16:13:21Z",
            )
        fetch.assert_called_once_with(now="2026-12-08T16:13:21Z")
        self.assertEqual(current["status"], "STALE")
        self.assertEqual(current["reason_code"], "SCHEDULE_GAP_EXCEEDED")
        self.assertEqual(current["age_seconds"], 20750)
        self.assertEqual(current["estimated_missed_intervals"], 69)
        self.assertEqual(current["authoritative_source"], "GitHubActionsWorkflowRuns")
        self.assertEqual(current["snapshot_recorded_status"], "FRESH")


    def test_freshness_never_equates_provider_ok_with_fresh_timestamp(self):
        status, payload = self.get("/v1/freshness")
        self.assertEqual(status, 200)
        sources = payload["data"]["sources"]
        self.assertEqual(sources["OpenDotaLive"]["provider_status"], "OK")
        self.assertEqual(sources["OpenDotaLive"]["freshness"], "STALE")
        self.assertEqual(sources["PandaScoreSchedule"]["freshness"], "UNKNOWN")
        self.assertEqual(payload["data"]["scheduler"]["status"], "UNKNOWN")

    def test_quality_endpoint_returns_existing_quality_and_provenance(self):
        status, payload = self.get("/v1/quality")
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["data_quality"]["tracked_history_maps"], 1)
        self.assertIn("OpenDotaLive", payload["data"]["source_health"])

    def test_pagination_validation(self):
        status, payload = self.get("/v1/series", query={"limit": ["not-a-number"]})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "INVALID_QUERY")

        status, payload = self.get("/v1/series", query={"limit": ["999"]})
        self.assertEqual(status, 400)

        status, payload = self.get("/v1/series", query={"offset": ["-1"]})
        self.assertEqual(status, 400)

    def test_bearer_auth_is_required_when_configured(self):
        status, payload = self.service.handle_get("/v1/teams", authorization=None)
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "UNAUTHORIZED")

        status, payload = self.service.handle_get(
            "/v1/teams",
            authorization="Bearer wrong-token",
        )
        self.assertEqual(status, 401)

    def test_openapi_is_versioned(self):
        status, payload = self.get("/openapi.json")
        self.assertEqual(status, 200)
        self.assertEqual(payload["info"]["version"], "v1")
        self.assertIn("/v1/decision", payload["paths"])

    def test_missing_snapshot_is_not_ready(self):
        service = Dota2ApiService(store=FakeStore(None), token="api-test-token")
        status, payload = service.handle_get("/readyz", authorization=None)
        self.assertEqual(status, 503)
        self.assertEqual(payload["status"], "not_ready")

        status, payload = service.handle_get(
            "/v1/decision",
            authorization="Bearer api-test-token",
        )
        self.assertEqual(status, 503)
        self.assertEqual(payload["status"], "UNKNOWN")

    def test_public_bind_requires_bearer_token(self):
        with patch.dict(os.environ, {"DOTA2_API_TOKEN": ""}):
            with self.assertRaisesRegex(RuntimeError, "DOTA2_API_TOKEN is required"):
                create_server(host="0.0.0.0", port=8080, store=FakeStore(self.snapshot))

    def test_unknown_endpoint_is_not_found(self):
        status, payload = self.get("/v1/not-a-route")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "ENDPOINT_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
