from __future__ import annotations

import json
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from dota2.scheduler_watchdog import check_scheduler_watchdog


class FakeResponse:
    def __init__(self, payload=None):
        self.payload = payload or {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class SchedulerWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.now = "2026-12-08T12:20:00Z"
        self.env = {
            "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
            "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
            "DOTA2_SCHEDULER_GITHUB_TOKEN": "test-token",
            "DOTA2_SCHEDULER_STALE_AFTER_SECONDS": "420",
            "DOTA2_SCHEDULER_RETRY_COOLDOWN_SECONDS": "300",
        }

    def _run(self, run_id, event, status, conclusion, created, updated=None):
        return {
            "id": run_id, "event": event, "status": status,
            "conclusion": conclusion, "created_at": created,
            "updated_at": updated or created,
        }

    def _opener(self, rows, calls):
        def opener(request, timeout):
            calls.append(request)
            parsed = urlsplit(request.full_url)
            if request.method == "POST":
                calls.append(json.loads(request.data.decode("utf-8")))
                return FakeResponse()
            event = parse_qs(parsed.query).get("event", [""])[0]
            return FakeResponse({
                "workflow_runs": [row for row in rows if row.get("event") == event]
            })
        return opener

    def test_recent_native_schedule_success_does_not_dispatch(self):
        rows = [self._run(
            10, "schedule", "completed", "success",
            "2026-12-08T12:15:00Z", "2026-12-08T12:15:30Z",
        )]
        calls = []
        result = check_scheduler_watchdog(self.now, self.env, self._opener(rows, calls))
        self.assertEqual(result["action"], "healthy")
        self.assertEqual(result["last_successful_run_event"], "schedule")
        self.assertEqual(len(calls), 2)

    def test_stale_schedule_dispatches_one_recovery_event(self):
        rows = [self._run(
            9, "schedule", "completed", "success",
            "2026-12-08T12:00:00Z", "2026-12-08T12:00:30Z",
        )]
        calls = []
        result = check_scheduler_watchdog(self.now, self.env, self._opener(rows, calls))
        self.assertEqual(result["action"], "dispatched")
        self.assertEqual(result["event_type"], "dota2-schedule-fallback")
        posts = [item for item in calls if isinstance(item, dict)]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["event_type"], "dota2-schedule-fallback")


    @patch("dota2.scheduler_watchdog.get_render_snapshot_health")
    def test_fresh_render_snapshot_suppresses_unneeded_actions_fallback(self, render_health):
        render_health.return_value = {
            "status": "FRESH",
            "reason_code": "RENDER_SNAPSHOT_WITHIN_ALLOWED_GAP",
            "snapshot_id": "render-snapshot-1",
            "captured_at_utc": "2026-12-08T12:19:00Z",
            "age_seconds": 60,
        }
        rows = [self._run(
            9, "schedule", "completed", "success",
            "2026-12-08T11:00:00Z", "2026-12-08T11:00:30Z",
        )]
        calls = []
        result = check_scheduler_watchdog(self.now, self.env, self._opener(rows, calls))
        self.assertEqual(result["action"], "healthy")
        self.assertEqual(result["reason"], "render_persistent_snapshot_fresh")
        self.assertEqual(result["effective_cadence_source"], "render_snapshot")
        self.assertEqual(result["render_snapshot"]["snapshot_id"], "render-snapshot-1")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(call.method == "GET" for call in calls))

    def test_active_native_run_prevents_duplicate_dispatch(self):
        rows = [self._run(
            11, "schedule", "in_progress", None,
            "2026-12-08T12:15:00Z", "2026-12-08T12:19:00Z",
        )]
        calls = []
        result = check_scheduler_watchdog(self.now, self.env, self._opener(rows, calls))
        self.assertEqual(result["action"], "skip")
        self.assertEqual(result["reason"], "collector_workflow_already_running_or_queued")
        self.assertEqual(len(calls), 2)

    def test_recent_fallback_attempt_obeys_retry_cooldown(self):
        rows = [
            self._run(9, "schedule", "completed", "success",
                      "2026-12-08T12:00:00Z", "2026-12-08T12:00:30Z"),
            self._run(12, "repository_dispatch", "completed", "failure",
                      "2026-12-08T12:18:00Z", "2026-12-08T12:18:30Z"),
        ]
        calls = []
        result = check_scheduler_watchdog(self.now, self.env, self._opener(rows, calls))
        self.assertEqual(result["action"], "skip")
        self.assertEqual(result["reason"], "fallback_retry_cooldown")
        self.assertEqual(len(calls), 2)

    def test_recent_successful_fallback_counts_as_healthy(self):
        rows = [
            self._run(9, "schedule", "completed", "success",
                      "2026-12-08T12:00:00Z", "2026-12-08T12:00:30Z"),
            self._run(13, "repository_dispatch", "completed", "success",
                      "2026-12-08T12:19:00Z", "2026-12-08T12:19:30Z"),
        ]
        calls = []
        result = check_scheduler_watchdog(self.now, self.env, self._opener(rows, calls))
        self.assertEqual(result["action"], "healthy")
        self.assertEqual(result["last_successful_run_event"], "repository_dispatch")
        self.assertEqual(len(calls), 2)


    def test_existing_render_github_token_is_accepted_as_fallback(self):
        env = dict(self.env)
        env.pop("DOTA2_SCHEDULER_GITHUB_TOKEN")
        env["GITHUB_TOKEN"] = "existing-render-token"
        rows = [self._run(
            20, "schedule", "completed", "success",
            "2026-12-08T12:15:00Z", "2026-12-08T12:15:30Z",
        )]
        calls = []
        result = check_scheduler_watchdog(
            now=self.now,
            environ=env,
            opener=self._opener(rows, calls),
        )
        self.assertEqual(result["action"], "healthy")
        self.assertEqual(len(calls), 2)

    def test_api_failure_does_not_attempt_dispatch(self):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            raise OSError("network down")

        with self.assertRaises(OSError):
            check_scheduler_watchdog(self.now, self.env, opener)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
