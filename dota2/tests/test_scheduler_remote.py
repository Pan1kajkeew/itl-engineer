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


    @patch("dota2.scheduler_remote.Store")
    def test_render_snapshot_health_uses_only_confirmed_bridge_publication(self, store_class):
        store_class.return_value.get_state.side_effect = lambda key, default=None: {
            "render_worker_last_published_at_utc": "2026-12-08T12:18:00Z",
            "render_worker_last_published_snapshot_id": "render-snapshot-2",
        }.get(key, default)
        from dota2.scheduler_remote import get_render_snapshot_health
        result = get_render_snapshot_health(
            now="2026-12-08T12:20:00Z",
            stale_after_seconds=420,
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["snapshot_id"], "render-snapshot-2")
        self.assertEqual(result["age_seconds"], 120)

    @patch("dota2.scheduler_remote.Store")
    def test_local_snapshot_without_bridge_publication_is_not_fresh(self, store_class):
        store_class.return_value.get_state.return_value = None
        from dota2.scheduler_remote import get_render_snapshot_health
        result = get_render_snapshot_health(
            now="2026-12-08T12:20:00Z",
            stale_after_seconds=420,
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "NO_RENDER_SNAPSHOT_PUBLISHED")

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
        self.assertEqual(len(calls), 2)
        self.assertIn("event=schedule", calls[0][0])
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["last_successful_run_at_utc"], "2026-12-08T11:55:40Z")
        self.assertEqual(result["last_successful_run_id"], "997")
        self.assertEqual(result["latest_schedule_run_id"], "998")
        self.assertEqual(result["latest_schedule_run_conclusion"], "failure")
        self.assertTrue(result["latest_schedule_failure_visible"])
        self.assertEqual(result["authoritative_source"], "GitHubActionsWorkflowRuns")

    def test_uses_updated_at_when_completed_successful_run_omits_completed_at(self):
        completed = self._run(
            997, 88, "schedule", "completed", "success",
            "2026-12-08T11:55:00Z",
        )
        del completed["completed_at"]
        completed["updated_at"] = "2026-12-08T11:55:40Z"

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:00:40Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
            },
            opener=lambda request, timeout: FakeResponse({
                "workflow_runs": [completed],
            }),
            cache_seconds=0,
        )

        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(
            result["last_successful_run_at_utc"],
            "2026-12-08T11:55:40Z",
        )
        self.assertEqual(result["last_successful_run_id"], "997")
        self.assertEqual(
            result["latest_schedule_run_completed_at"],
            "2026-12-08T11:55:40Z",
        )
        self.assertEqual(
            result["latest_schedule_run_updated_at"],
            "2026-12-08T11:55:40Z",
        )


    def test_fallback_dispatch_keeps_effective_cadence_fresh_but_native_schedule_stale(self):
        payload = {
            "workflow_runs": [
                self._run(
                    1200, 100, "schedule", "completed", "success",
                    "2026-12-08T11:55:00Z", "2026-12-08T11:55:30Z",
                ),
                self._run(
                    1201, 101, "repository_dispatch", "completed", "success",
                    "2026-12-08T12:13:00Z", "2026-12-08T12:13:30Z",
                ),
            ]
        }
        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:16:00Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
            },
            opener=lambda request, timeout: FakeResponse(payload),
            cache_seconds=0,
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["effective_cadence_source"], "repository_dispatch")
        self.assertEqual(result["last_successful_run_id"], "1201")
        self.assertEqual(result["native_schedule_status"], "STALE")
        self.assertEqual(result["fallback_dispatch_status"], "FRESH")

    def test_in_progress_schedule_updated_at_is_not_treated_as_completion(self):
        running = self._run(
            998, 89, "schedule", "in_progress", None,
            "2026-12-08T12:00:00Z",
        )
        del running["completed_at"]
        running["updated_at"] = "2026-12-08T12:00:20Z"

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:01:00Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
            },
            opener=lambda request, timeout: FakeResponse({
                "workflow_runs": [running],
            }),
            cache_seconds=0,
        )

        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(
            result["reason_code"],
            "NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED",
        )
        self.assertIsNone(result["last_successful_run_at_utc"])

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
        self.assertEqual(len(calls), 2)


    def test_full_recent_page_without_success_is_stale_without_paging(self):
        from datetime import datetime, timedelta, timezone

        newest = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        newest_failures = []
        for index in range(100):
            created = newest - timedelta(minutes=5 * index)
            completed = created + timedelta(seconds=20)
            newest_failures.append(self._run(
                2000 - index,
                200 - index,
                "schedule",
                "completed",
                "failure",
                created.isoformat().replace("+00:00", "Z"),
                completed.isoformat().replace("+00:00", "Z"),
            ))
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            return FakeResponse({"workflow_runs": newest_failures})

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
        self.assertIn("per_page=100", calls[0])
        self.assertIn("page=1", calls[0])
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(result["reason_code"], "NO_SUCCESS_WITHIN_RECENT_HISTORY_WINDOW")
        self.assertTrue(result["recent_history_window_full"])
        self.assertIsNone(result["last_successful_run_id"])
        self.assertEqual(result["latest_schedule_run_id"], "2000")
        self.assertGreater(result["last_successful_run_age_lower_bound_seconds"], 0)
        self.assertGreater(result["estimated_missed_intervals_lower_bound"], 0)

    def test_partial_failed_history_without_any_success_remains_unknown(self):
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
            for index in range(99)
        ]

        def opener(request, timeout):
            return FakeResponse({"workflow_runs": failed_runs})

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:20:00Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
            },
            opener=opener,
            cache_seconds=0,
        )

        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED")
        self.assertFalse(result["recent_history_window_full"])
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

        self.assertEqual(len(calls), 2)
        self.assertEqual(first["remote_lookup_status"], "OK")
        self.assertEqual(second["remote_lookup_status"], "CACHED")
        self.assertEqual(second["status"], "FRESH")
        self.assertEqual(second["last_successful_run_id"], "997")

    def test_api_failure_is_negatively_cached_to_avoid_retry_storms(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            raise urllib.error.URLError("temporary network failure")

        env = {
            "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
            "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
        }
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
        self.assertEqual(first["remote_lookup_status"], "ERROR")
        self.assertEqual(second["remote_lookup_status"], "CACHED")
        self.assertEqual(second["status"], "UNKNOWN")
        self.assertEqual(second["reason_code"], "SCHEDULE_SOURCE_UNAVAILABLE")
        self.assertEqual(second["remote_error_type"], "URLError")


    def test_dedicated_scheduler_token_takes_precedence_over_bridge_token(self):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            return FakeResponse({"workflow_runs": []})

        result = fetch_authoritative_scheduler_health(
            now="2026-12-08T12:20:00Z",
            environ={
                "DOTA2_SCHEDULER_REPOSITORY": "owner/repo",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "123",
                "DOTA2_SCHEDULER_GITHUB_TOKEN": "scheduler-token",
                "GITHUB_TOKEN": "bridge-token",
            },
            opener=opener,
            cache_seconds=0,
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].get_header("Authorization"), "Bearer scheduler-token")
        self.assertEqual(calls[1].get_header("Authorization"), "Bearer scheduler-token")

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
