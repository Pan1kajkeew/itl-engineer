import unittest
from datetime import datetime, timezone

from dota2.api import API_VERSION, build_freshness, build_response, load_api_response


class Dota2tyApiContractTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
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
            "data_quality": {"grade": "B"},
        }

    def test_freshness_keeps_scheduler_separate_from_snapshot_freshness(self):
        result = build_freshness(self.snapshot, self.now, 900)
        self.assertEqual(result["data_freshness"], "FRESH")
        self.assertEqual(result["scheduler"]["status"], "STALE")
        self.assertEqual(result["runtime_worker"]["status"], "UNKNOWN")
        self.assertEqual(result["age_seconds"], 300)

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
