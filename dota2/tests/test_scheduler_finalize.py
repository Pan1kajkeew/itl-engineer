from __future__ import annotations

import unittest

from dota2.scheduler_finalize import _finalized_scheduler_fields


class SchedulerFinalizeDiagnosticsTests(unittest.TestCase):
    def test_native_schedule_success_refreshes_only_native_trigger_health(self):
        scheduler = {
            "status": "STALE",
            "native_schedule_status": "STALE",
            "fallback_dispatch_status": "FRESH",
            "last_successful_fallback_run_at_utc": "2026-12-10T11:00:00Z",
        }
        result = _finalized_scheduler_fields(
            scheduler,
            "2026-12-10T11:25:00Z",
            {
                "GITHUB_EVENT_NAME": "schedule",
                "GITHUB_RUN_ID": "schedule-123",
                "GITHUB_RUN_NUMBER": "100",
            },
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["native_schedule_status"], "FRESH")
        self.assertEqual(result["fallback_dispatch_status"], "FRESH")
        self.assertEqual(result["last_successful_schedule_run_id"], "schedule-123")
        self.assertEqual(result["latest_schedule_run_conclusion"], "success")
        self.assertEqual(result["last_successful_fallback_run_at_utc"], "2026-12-10T11:00:00Z")
        self.assertEqual(result["effective_cadence_source"], "schedule")

    def test_fallback_success_refreshes_only_fallback_trigger_health(self):
        scheduler = {
            "status": "STALE",
            "native_schedule_status": "STALE",
            "fallback_dispatch_status": "STALE",
            "last_successful_schedule_run_at_utc": "2026-12-09T04:16:41Z",
        }
        result = _finalized_scheduler_fields(
            scheduler,
            "2026-12-10T11:25:00Z",
            {
                "GITHUB_EVENT_NAME": "repository_dispatch",
                "GITHUB_EVENT_ACTION": "dota2-schedule-fallback",
                "GITHUB_RUN_ID": "fallback-123",
                "GITHUB_RUN_NUMBER": "448",
            },
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["native_schedule_status"], "STALE")
        self.assertEqual(result["fallback_dispatch_status"], "FRESH")
        self.assertEqual(result["last_successful_fallback_run_id"], "fallback-123")
        self.assertEqual(result["latest_fallback_run_conclusion"], "success")
        self.assertEqual(result["last_successful_schedule_run_at_utc"], "2026-12-09T04:16:41Z")
        self.assertEqual(result["effective_cadence_source"], "repository_dispatch")


if __name__ == "__main__":
    unittest.main()
