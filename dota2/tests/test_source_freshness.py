import unittest
from datetime import datetime, timedelta, timezone

from dota2.source_freshness import (
    SOURCE_FRESHNESS_THRESHOLDS_SECONDS,
    build_source_freshness,
    classify_source_freshness,
    enrich_source_health,
)


class SourceFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)

    def test_team_directory_uses_its_twelve_hour_cache_policy(self):
        fetched = (self.now - timedelta(hours=4)).isoformat()
        result = classify_source_freshness(
            "OpenDotaTeams",
            {"status": "OK", "cache": "HIT", "fetched_at_utc": fetched},
            self.now,
        )
        self.assertEqual(SOURCE_FRESHNESS_THRESHOLDS_SECONDS["OpenDotaTeams"], 43200)
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["age_seconds"], 14400)
        self.assertEqual(result["stale_after_seconds"], 43200)

    def test_expired_team_cache_fallback_is_stale(self):
        result = classify_source_freshness(
            "OpenDotaTeams",
            {
                "status": "STALE_CACHE",
                "cache": "STALE_FALLBACK",
                "cache_age_seconds": 50000,
                "fetched_at_utc": (self.now - timedelta(hours=14)).isoformat(),
            },
            self.now,
        )
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(result["reason_code"], "STALE_CACHE_FALLBACK")
        self.assertEqual(result["age_seconds"], 50000)

    def test_operational_feed_becomes_stale_after_its_own_threshold(self):
        fetched = (self.now - timedelta(seconds=901)).isoformat()
        result = classify_source_freshness(
            "OpenDotaProMatches",
            {"status": "OK", "meta": {"fetched_at_utc": fetched}},
            self.now,
        )
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(result["age_seconds"], 901)
        self.assertEqual(result["stale_after_seconds"], 900)

    def test_missing_timestamp_or_failed_response_is_unknown(self):
        missing = classify_source_freshness(
            "OpenDotaLive", {"status": "OK"}, self.now
        )
        failed = classify_source_freshness(
            "OpenDotaLive",
            {"status": "ERROR", "meta": {"fetched_at_utc": self.now.isoformat()}},
            self.now,
        )
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["reason_code"], "FETCH_TIMESTAMP_MISSING")
        self.assertEqual(failed["status"], "UNKNOWN")
        self.assertEqual(failed["reason_code"], "UPSTREAM_RESPONSE_NOT_COMPLETE")

    def test_partial_pandascore_schedule_is_unknown_not_fresh(self):
        result = classify_source_freshness(
            "PandaScoreSchedule",
            {
                "status": "PARTIAL",
                "fetched_at_utc": self.now.isoformat(),
                "upcoming_status": "OK",
                "running_status": "ERROR",
            },
            self.now,
        )
        self.assertEqual(result["status"], "UNKNOWN")

    def test_partial_match_details_can_be_fresh_but_coverage_stays_visible(self):
        result = classify_source_freshness(
            "OpenDotaMatchDetails",
            {
                "status": "PARTIAL",
                "successful": 3,
                "requested": 8,
                "fetched_at_utc": self.now.isoformat(),
            },
            self.now,
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["response_status"], "PARTIAL")

    def test_future_timestamp_fails_closed_to_unknown(self):
        result = classify_source_freshness(
            "OpenDotaLive",
            {
                "status": "OK",
                "meta": {"fetched_at_utc": (self.now + timedelta(seconds=10)).isoformat()},
            },
            self.now,
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "FETCH_TIMESTAMP_IN_FUTURE")

    def test_request_time_reclassifies_snapshot_source_after_threshold(self):
        health = {
            "OpenDotaProMatches": {
                "status": "OK",
                "meta": {"fetched_at_utc": (self.now - timedelta(minutes=5)).isoformat()},
            }
        }
        first = build_source_freshness(health, self.now)
        later = build_source_freshness(
            health, self.now + timedelta(minutes=11)
        )
        self.assertEqual(first["OpenDotaProMatches"]["status"], "FRESH")
        self.assertEqual(later["OpenDotaProMatches"]["status"], "STALE")

    def test_enrichment_preserves_response_status_and_replaces_snapshot_status(self):
        health = {
            "OpenDotaLive": {
                "status": "OK",
                "meta": {"fetched_at_utc": self.now.isoformat()},
            }
        }
        enriched = enrich_source_health(health, self.now)
        row = enriched["OpenDotaLive"]
        self.assertEqual(row["status"], "FRESH")
        self.assertEqual(row["response_status"], "OK")
        self.assertEqual(row["freshness"]["status"], "FRESH")


if __name__ == "__main__":
    unittest.main()
