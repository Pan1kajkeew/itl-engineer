from __future__ import annotations

import unittest
from unittest.mock import patch

from dota2.collector import _build_collector_health, _build_runtime_scheduler_health
from dota2.scheduler_health import LAST_SUCCESSFUL_SCHEDULE_KEY


class MemoryStore:
    def __init__(self, value=None):
        self.value = value

    def get_state(self, key, default=None):
        if key == LAST_SUCCESSFUL_SCHEDULE_KEY:
            return self.value
        return default


class CollectorSchedulerHealthSourceTests(unittest.TestCase):

    def test_empty_successful_provider_responses_do_not_mask_stale_schedule_health(self):
        previous_success = "2026-12-08T11:40:00Z"
        store = MemoryStore(previous_success)
        collector_health = _build_collector_health(
            store,
            "2026-12-08T12:00:00Z",
            {"GITHUB_EVENT_NAME": "schedule"},
            {"status": "OK", "matches": [], "meta": {"http_status": 200}},
            {"status": "OK", "matches": [], "meta": {"http_status": 200}},
        )

        self.assertEqual(collector_health["scheduler"]["status"], "STALE")
        self.assertEqual(
            collector_health["scheduler"]["reason_code"],
            "SCHEDULE_GAP_EXCEEDED",
        )
        self.assertEqual(collector_health["scheduler"]["age_seconds"], 1200)
        self.assertEqual(
            collector_health["scheduler"]["estimated_missed_intervals"],
            3,
        )
        self.assertEqual(
            collector_health["providers"]["OpenDotaProMatches"],
            {
                "status": "OK",
                "meta": {"http_status": 200},
                "records_received": 0,
            },
        )
        self.assertEqual(
            collector_health["providers"]["OpenDotaLive"]["status"],
            "OK",
        )
        self.assertEqual(
            collector_health["providers"]["OpenDotaLive"]["records_received"],
            0,
        )
        self.assertEqual(store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY), previous_success)


    def test_schedule_run_uses_restored_local_state_and_current_run_metadata(self):
        store = MemoryStore("2026-12-08T12:00:00Z")
        captured = "2026-12-08T12:05:00Z"
        environ = {
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_RUN_ID": "current-run-123",
            "GITHUB_RUN_NUMBER": "99",
        }
        with patch("dota2.collector.fetch_authoritative_scheduler_health") as remote:
            result = _build_runtime_scheduler_health(store, captured, environ)

        remote.assert_not_called()
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["current_run_id"], "current-run-123")
        self.assertEqual(result["current_run_number"], "99")
        self.assertEqual(result["observed_trigger"], "schedule")


    def test_schedule_run_exposes_native_cron_and_fallback_health(self):
        store = MemoryStore("2026-12-08T12:00:00Z")
        captured = "2026-12-08T12:05:00Z"
        environ = {
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_RUN_ID": "current-schedule-123",
            "GITHUB_RUN_NUMBER": "100",
            "GITHUB_TOKEN": "test-token",
        }
        remote_result = {
            "status": "FRESH",
            "reason_code": "LAST_SUCCESS_WITHIN_ALLOWED_GAP",
            "remote_lookup_status": "OK",
            "last_successful_run_event": "repository_dispatch",
            "native_schedule_status": "STALE",
            "native_schedule_reason_code": "SCHEDULE_GAP_EXCEEDED",
            "fallback_dispatch_status": "FRESH",
            "latest_schedule_run_status": "completed",
            "latest_schedule_run_conclusion": "cancelled",
            "latest_schedule_run_created_at": "2026-12-09T17:57:40Z",
            "effective_cadence_source": "repository_dispatch",
        }
        with patch(
            "dota2.collector.fetch_authoritative_scheduler_health",
            return_value=remote_result,
        ) as remote:
            result = _build_runtime_scheduler_health(store, captured, environ)
        remote.assert_called_once_with(now=captured, environ=environ)
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["native_schedule_status"], "STALE")
        self.assertEqual(result["fallback_dispatch_status"], "FRESH")
        self.assertEqual(result["observed_trigger"], "schedule")
        self.assertTrue(result["current_run_is_schedule"])
        self.assertEqual(result["current_run_id"], "current-schedule-123")
        self.assertEqual(result["last_successful_trigger_action"], "dota2-schedule-fallback")
        self.assertEqual(result["scheduler_diagnostics_source"], "GITHUB_ACTIONS_WORKFLOW_RUNS")

    def test_fallback_run_exposes_native_schedule_status_without_changing_owner(self):
        store = MemoryStore("2026-12-08T12:00:00Z")
        captured = "2026-12-08T12:05:00Z"
        environ = {
            "GITHUB_EVENT_NAME": "repository_dispatch",
            "GITHUB_EVENT_ACTION": "dota2-schedule-fallback",
            "GITHUB_RUN_ID": "fallback-123",
            "GITHUB_TOKEN": "test-token",
        }
        remote_result = {
            "status": "FRESH",
            "remote_lookup_status": "OK",
            "last_successful_run_event": "repository_dispatch",
            "native_schedule_status": "STALE",
            "fallback_dispatch_status": "FRESH",
            "effective_cadence_source": "repository_dispatch",
        }
        with patch(
            "dota2.collector.fetch_authoritative_scheduler_health",
            return_value=remote_result,
        ) as remote:
            result = _build_runtime_scheduler_health(store, captured, environ)
        remote.assert_called_once_with(now=captured, environ=environ)
        self.assertTrue(result["current_run_is_fallback"])
        self.assertFalse(result["current_run_is_schedule"])
        self.assertEqual(result["native_schedule_status"], "STALE")
        self.assertEqual(result["fallback_dispatch_status"], "FRESH")

    def test_remote_history_failure_keeps_local_cadence_but_fails_closed_on_split(self):
        store = MemoryStore("2026-12-08T12:00:00Z")
        captured = "2026-12-08T12:05:00Z"
        environ = {
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_RUN_ID": "current-schedule-123",
            "GITHUB_TOKEN": "test-token",
        }
        remote_result = {
            "status": "UNKNOWN",
            "remote_lookup_status": "ERROR",
            "remote_error_type": "TimeoutError",
            "native_schedule_status": "UNKNOWN",
            "fallback_dispatch_status": "UNKNOWN",
        }
        with patch(
            "dota2.collector.fetch_authoritative_scheduler_health",
            return_value=remote_result,
        ):
            result = _build_runtime_scheduler_health(store, captured, environ)
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["native_schedule_status"], "UNKNOWN")
        self.assertEqual(result["fallback_dispatch_status"], "UNKNOWN")
        self.assertEqual(result["remote_lookup_status"], "ERROR")
        self.assertEqual(result["scheduler_diagnostics_source"], "LOCAL_ENCRYPTED_RUNTIME_STATE_FALLBACK")

    def test_render_push_and_manual_runs_use_authoritative_remote_history(self):
        store = MemoryStore()
        remote_result = {
            "status": "STALE",
            "reason_code": "SCHEDULE_GAP_EXCEEDED",
            "remote_lookup_status": "OK",
            "authoritative_source": "GitHubActionsWorkflowRuns",
        }
        captured = "2026-12-08T16:30:00Z"
        for event in ("", "render", "push", "workflow_dispatch", "pull_request"):
            environ = {"GITHUB_EVENT_NAME": event} if event else {}
            with self.subTest(event=event), patch(
                "dota2.collector.fetch_authoritative_scheduler_health",
                return_value=remote_result,
            ) as remote:
                result = _build_runtime_scheduler_health(store, captured, environ)
            remote.assert_called_once_with(now=captured, environ=environ)
            self.assertEqual(result["status"], "STALE")
            self.assertEqual(result["authoritative_source"], "GitHubActionsWorkflowRuns")


if __name__ == "__main__":
    unittest.main()
