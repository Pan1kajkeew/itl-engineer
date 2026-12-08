from __future__ import annotations

import json
import unittest
import urllib.error
from unittest.mock import patch

from dota2.scheduler_remote import (
    clear_scheduler_remote_cache,
    fetch_authoritative_scheduler_health,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class SchedulerRemoteTests(unittest.TestCase):
    def setUp(self):
        clear_scheduler_remote_cache()

    def tearDown(self):
        clear_scheduler_remote_cache()

    def _run(self, run_id, number, event, status, conclusion, created, completed=None):
        return {
            "id": run_id,
            "run_number": number,
            "event": event,
            "status": status,
            "conclusion": conclusion,
            "created_at": created,
            "completed_at": completed,
        }

    def test_uses_last_successful_schedule_completion_and_ignores_push_runs(self):
        payload = {
            "workflow_runs": [
                self._run(
                    999, 90, "push", "completed", "success",
                    "2026-12-08T12:06:00Z", "2026-12-08T12:06:30Z",
                ),
                self._run(
                    998, 89, "schedule", "completed", "failure",
                    "2026-12-08T12:00:00Z", "2026-12-08T12:00:20Z",
                ),
                self._run(
                    997, 88, "schedule", "completed", "success",
                    "2026-12-08T11:55:00Z", "2026-12-08T11:55:40Z",
                ),
            ]
        }
        calls = []

        def opener(request, timeout):
            calls.append((request.full_url, timeout))
            return FakeResponse(payload)

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:00:40Z",
            environ={"DOTA2_SCHEDULER_REPOSITORY": "owner/repo", "DOTA2_SCHEDULER_WORKFLOW_ID": "123"},
            opener=opener,
            cache_seconds=0,
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("event=schedule", calls[0][0])
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["last_successful_run_at_utc"], "2026-12-08T11:55:40Z")
        self.assertEqual(result["last_successful_run_id"], "997")
        self.assertEqual(result["latest_schedule_run_id"], "998")
        self.assertEqual(result["latest_schedule_run_conclusion"], "failure")
        self.assertTrue(result["latest_schedule_failure_visible"])
        self.assertEqual(result["authoritative_source"], "GitHubActionsWorkflowRuns")

    def test_no_successful_schedule_is_unknown_even_if_push_succeeded(self):
        payload = {
            "workflow_runs": [
                self._run(
                    999, 90, "push", "completed", "success",
                    "2026-12-08T12:06:00Z", "2026-12-08T12:06:30Z",
                ),
                self._run(
                    998, 89, "schedule", "completed", "failure",
                    "2026-12-08T12:00:00Z", "2026-12-08T12:00:20Z",
                ),
            ]
        }
        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:01:00Z",
            environ={},
            opener=lambda request, timeout: FakeResponse(payload),
            cache_seconds=0,
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED")
        self.assertEqual(result["latest_schedule_run_conclusion"], "failure")

    def test_old_success_becomes_stale_while_remote_run_list_is_cached(self):
        payload = {
            "workflow_runs": [
                self._run(
                    997, 88, "schedule", "completed", "success",
                    "2026-12-08T11:55:00Z", "2026-12-08T11:55:40Z",
                )
            ]
        }
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            return FakeResponse(payload)

        env = {
            "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
            "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
        }
        first = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:00:40Z",
            environ=env,
            opener=opener,
            cache_seconds=30,
        )
        second = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:20:41Z",
            environ=env,
            opener=opener,
            cache_seconds=30,
        )
        self.assertEqual(first["status"], "FRESH")
        self.assertEqual(second["status"], "STALE")
        self.assertEqual(second["reason_code"], "SCHEDULE_GAP_EXCEEDED")
        self.assertEqual(second["remote_lookup_status"], "CACHED")
        self.assertEqual(len(calls), 1)


    def test_paginates_past_100_failed_schedules_to_find_last_success(self):
        newest_failures = [
            self._run(
                2000 - index,
                200 - index,
                "schedule",
                "completed",
                "failure",
                "2026-12-08T12:00:00Z",
                "2026-12-08T12:00:20Z",
            )
            for index in range(100)
        ]
        prior_success = self._run(
            1800,
            1,
            "schedule",
            "completed",
            "success",
            "2026-12-07T00:00:00Z",
            "2026-12-07T00:00:30Z",
        )
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            page = int(request.full_url.rsplit("page=", 1)[1])
            rows = newest_failures if page == 1 else [prior_success]
            return FakeResponse({"workflow_runs": rows})

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:20:00Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
            },
            opener=opener,
            cache_seconds=0,
        )

        self.assertEqual(len(calls), 2)
        self.assertIn("page=1", calls[0])
        self.assertIn("page=2", calls[1])
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(result["reason_code"], "SCHEDULE_GAP_EXCEEDED")
        self.assertEqual(result["last_successful_run_id"], "1800")
        self.assertEqual(result["latest_schedule_run_id"], "2000")

    def test_pagination_exhaustion_without_any_success_is_unknown(self):
        failed_runs = [
            self._run(
                3000 - index,
                300 - index,
                "schedule",
                "completed",
                "failure",
                "2026-12-08T12:00:00Z",
                "2026-12-08T12:00:20Z",
            )
            for index in range(100)
        ]
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            page = int(request.full_url.rsplit("page=", 1)[1])
            rows = failed_runs if page == 1 else []
            return FakeResponse({"workflow_runs": rows})

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:20:00Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
            },
            opener=opener,
            cache_seconds=0,
        )

        self.assertEqual(len(calls), 2)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED")
        self.assertEqual(result["latest_schedule_run_id"], "3000")



    def test_default_cache_ttl_avoids_render_rate_limit_pressure(self):
        payload = {
            "workflow_runs": [
                self._run(
                    997, 88, "schedule", "completed", "success",
                    "2026-12-08T11:55:00Z", "2026-12-08T11:55:40Z",
                )
            ]
        }
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            return FakeResponse(payload)

        env = {
            "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
            "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
        }
        # The default 300-second TTL must keep repeated /status requests
        # from generating a GitHub API call on every request.
        with patch(
            "dota2.scheduler_remote.time.monotonic",
            side_effect=[1000.0, 1000.0, 1060.0],
        ):
            first = fetch_authoritative_scheduler_health(
                now="2026-12-08T12:00:40Z",
                environ=env,
                opener=opener,
            )
            second = fetch_authoritative_scheduler_health(
                now="2026-12-08T12:01:40Z",
                environ=env,
                opener=opener,
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(first["remote_lookup_status"], "OK")
        self.assertEqual(second["remote_lookup_status"], "CACHED")
        self.assertEqual(second["status"], "FRESH")
        self.assertEqual(second["last_successful_run_id"], "997")

    def test_github_api_failure_fails_closed_to_unknown(self):
        def opener(request, timeout):
            raise urllib.error.URLError("temporary network failure")

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:00:40Z",
            environ={"DOTA2_SCHEDULER_REPOSITORY": "owner/repo", "DOTA2_SCHEDULER_WORKFLOW_ID": "123"},
            opener=opener,
            cache_seconds=0,
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "SCHEDULE_SOURCE_UNAVAILABLE")
        self.assertEqual(result["remote_lookup_status"], "ERROR")
        self.assertEqual(result["remote_error_type"], "URLError")

    def test_invalid_repo_or_workflow_configuration_fails_closed(self):
        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:00:40Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "not-a-valid-repo-path",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "abc",
            },
            cache_seconds=0,
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "SCHEDULE_SOURCE_NOT_CONFIGURED")


if __name__ == "__main__":
    unittest.main()
