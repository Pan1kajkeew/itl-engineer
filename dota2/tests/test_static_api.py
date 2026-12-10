from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dota2.static_api import ENDPOINTS, publish_static_api


class StaticApiTests(unittest.TestCase):
    def test_builds_versioned_json_endpoints_from_one_snapshot(self):
        snapshot = {
            "snapshot_id": "snapshot-test-001",
            "captured_at_utc": "2026-12-09T12:00:00+00:00",
            "scheduler_health": {
                "status": "FRESH", "reason_code": "TEST",
                "native_schedule_status": "STALE",
                "fallback_dispatch_status": "FRESH",
                "effective_cadence_source": "repository_dispatch",
            },
            "source_health": {},
            "provider_budgets": {"OpenDota": {"status": "OK", "requests_month": 12}},
            "target_teams": [{"name": "Team Yandex"}],
            "series_fixtures": [],
            "post_match_details": [],
            "live_games": [],
            "map_records": [],
            "decision": {"series": "WAIT"},
            "runtime_health": {"status": "NOT_REQUIRED"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            result = publish_static_api(snapshot, tmp)
            self.assertEqual(result["status"], "PUBLISHED")
            self.assertEqual(result["snapshot_id"], snapshot["snapshot_id"])
            self.assertEqual(result["endpoint_count"], len(ENDPOINTS) + 1)
            for name in ENDPOINTS:
                payload = json.loads((Path(tmp) / f"{name}.json").read_text(encoding="utf-8"))
                self.assertEqual(payload["snapshot_id"], snapshot["snapshot_id"])
                self.assertEqual(payload["api_version"], "1.0.0")
            freshness = json.loads((Path(tmp) / "freshness.json").read_text(encoding="utf-8"))
            self.assertEqual(freshness["scheduler"]["status"], "FRESH")
            self.assertEqual(freshness["scheduler"]["native_schedule_status"], "STALE")
            self.assertEqual(freshness["scheduler"]["fallback_dispatch_status"], "FRESH")
            self.assertEqual(freshness["runtime_worker"]["status"], "NOT_REQUIRED")
            quality = json.loads((Path(tmp) / "quality.json").read_text(encoding="utf-8"))
            self.assertEqual(quality["provider_budgets"]["OpenDota"]["requests_month"], 12)
            self.assertTrue((Path(tmp) / "openapi.json").is_file())

    def test_rejects_missing_snapshot_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                publish_static_api({"captured_at_utc": "2026-12-09T12:00:00Z"}, tmp)


if __name__ == "__main__":
    unittest.main()
