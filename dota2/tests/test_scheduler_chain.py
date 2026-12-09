from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dota2.scheduler_chain import (
    BOOTSTRAP_COMMIT_MARKER,
    CHAIN_EVENT_TYPE,
    evaluate_chain_guard,
    fetch_latest_dispatch,
    queue_next_cycle,
    run_guard,
)


class _Response:
    def __init__(self, payload=b"", status=200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self.payload


class SchedulerChainTests(unittest.TestCase):
    def test_schedule_without_recent_dispatch_seeds_chain(self):
        result = evaluate_chain_guard("schedule", now_epoch=1000, latest_dispatch=None)
        self.assertTrue(result["run_collector"])
        self.assertTrue(result["continue_chain"])
        self.assertEqual(result["cycle_anchor_epoch"], 1000)
        self.assertEqual(result["reason"], "seed_chain_from_native_or_manual_trigger")

    def test_schedule_with_recent_queued_dispatch_does_not_create_another_successor(self):
        result = evaluate_chain_guard(
            "schedule",
            now_epoch=1600,
            latest_dispatch={
                "created_at": "1970-01-01T00:21:40Z",
                "status": "queued",
            },
        )
        self.assertFalse(result["run_collector"])
        self.assertFalse(result["continue_chain"])
        self.assertEqual(result["cycle_anchor_epoch"], 1300)
        self.assertEqual(result["reason"], "recent_dispatch_already_owns_chain")

    def test_schedule_with_recent_successful_dispatch_does_not_duplicate_successor(self):
        result = evaluate_chain_guard(
            "schedule",
            now_epoch=1600,
            latest_dispatch={
                "created_at": "1970-01-01T00:21:40Z",
                "status": "completed",
                "conclusion": "success",
            },
        )
        self.assertFalse(result["run_collector"])
        self.assertFalse(result["continue_chain"])
        self.assertEqual(result["reason"], "recent_successful_dispatch_has_successor")

    def test_schedule_reseeds_after_recent_cancelled_dispatch(self):
        result = evaluate_chain_guard(
            "schedule",
            now_epoch=1600,
            latest_dispatch={
                "created_at": "1970-01-01T00:21:40Z",
                "status": "completed",
                "conclusion": "cancelled",
            },
        )
        self.assertTrue(result["run_collector"])
        self.assertTrue(result["continue_chain"])
        self.assertEqual(result["cycle_anchor_epoch"], 1600)
        self.assertEqual(result["reason"], "reseed_after_failed_recent_dispatch")

    def test_schedule_fails_closed_when_recent_dispatch_state_is_unknown(self):
        result = evaluate_chain_guard(
            "schedule",
            now_epoch=1600,
            latest_dispatch={"created_at": "1970-01-01T00:21:40Z"},
        )
        self.assertFalse(result["run_collector"])
        self.assertFalse(result["continue_chain"])
        self.assertEqual(result["reason"], "recent_dispatch_state_unknown_no_duplicate")

    def test_old_dispatch_does_not_prevent_a_new_seed(self):
        result = evaluate_chain_guard(
            "workflow_dispatch",
            now_epoch=2000,
            latest_dispatch={"created_at": "1970-01-01T00:10:00Z"},
        )
        self.assertTrue(result["run_collector"])
        self.assertTrue(result["continue_chain"])
        self.assertEqual(result["reason"], "seed_chain_from_native_or_manual_trigger")

    def test_repository_dispatch_continues_only_the_approved_chain_event(self):
        accepted = evaluate_chain_guard(
            "repository_dispatch", CHAIN_EVENT_TYPE, now_epoch=3000
        )
        rejected = evaluate_chain_guard(
            "repository_dispatch", "unrelated-event", now_epoch=3000
        )
        self.assertTrue(accepted["run_collector"])
        self.assertTrue(accepted["continue_chain"])
        self.assertFalse(rejected["run_collector"])
        self.assertFalse(rejected["continue_chain"])

    def test_marked_merge_bootstraps_but_regular_push_is_smoke_test_only(self):
        marked = evaluate_chain_guard(
            "push",
            now_epoch=4000,
            push_message=f"{BOOTSTRAP_COMMIT_MARKER} enable resilient cadence",
        )
        regular = evaluate_chain_guard(
            "push", now_epoch=4000, push_message="ordinary application change"
        )
        self.assertTrue(marked["run_collector"])
        self.assertTrue(marked["continue_chain"])
        self.assertTrue(regular["run_collector"])
        self.assertFalse(regular["continue_chain"])

    def test_regular_push_does_not_queue_second_successor_when_dispatch_is_active(self):
        result = evaluate_chain_guard(
            "push",
            now_epoch=4600,
            latest_dispatch={
                "created_at": "1970-01-01T01:11:40Z",
                "status": "in_progress",
            },
            push_message="ordinary application change",
        )
        self.assertFalse(result["run_collector"])
        self.assertFalse(result["continue_chain"])
        self.assertEqual(result["cycle_anchor_epoch"], 4300)
        self.assertEqual(
            result["reason"],
            "recent_dispatch_already_owns_chain_for_push",
        )

    def test_regular_push_reseeds_after_recent_cancelled_dispatch(self):
        result = evaluate_chain_guard(
            "push",
            now_epoch=4600,
            latest_dispatch={
                "created_at": "1970-01-01T01:11:40Z",
                "status": "completed",
                "conclusion": "cancelled",
            },
            push_message="ordinary application change",
        )
        self.assertTrue(result["run_collector"])
        self.assertTrue(result["continue_chain"])
        self.assertEqual(result["cycle_anchor_epoch"], 4600)
        self.assertEqual(
            result["reason"],
            "reseed_after_failed_recent_dispatch_for_push",
        )

    def test_push_guard_api_failure_fails_open_and_preserves_cadence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            event_path = Path(temp_dir) / "event.json"
            output = Path(temp_dir) / "github_output.txt"
            event_path.write_text(
                json.dumps({"head_commit": {"message": "ordinary main push"}}),
                encoding="utf-8",
            )
            env = {
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_EVENT_PATH": str(event_path),
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_OUTPUT": str(output),
            }

            def broken_opener(*_args, **_kwargs):
                raise OSError("GitHub API unavailable")

            result = run_guard(env, opener=broken_opener, now_epoch=7000)
            written = output.read_text(encoding="utf-8")
        self.assertTrue(result["run_collector"])
        self.assertTrue(result["continue_chain"])
        self.assertEqual(result["chain_guard_lookup_error"], "OSError")
        self.assertIn("continue_chain=true", written)

    def test_unsupported_trigger_does_not_start_collector_or_chain(self):
        result = evaluate_chain_guard("pull_request", now_epoch=5000)
        self.assertFalse(result["run_collector"])
        self.assertFalse(result["continue_chain"])

    def test_guard_api_failure_fails_open_and_writes_github_outputs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "github_output.txt"
            env = {
                "GITHUB_EVENT_NAME": "schedule",
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_OUTPUT": str(output),
            }

            def broken_opener(*_args, **_kwargs):
                raise OSError("GitHub API unavailable")

            result = run_guard(
                env, opener=broken_opener, now_epoch=6000
            )
            written = output.read_text(encoding="utf-8")
        self.assertTrue(result["run_collector"])
        self.assertTrue(result["continue_chain"])
        self.assertEqual(result["chain_guard_lookup_error"], "OSError")
        self.assertIn("run_collector=true", written)
        self.assertIn("continue_chain=true", written)
        self.assertIn("cycle_anchor_epoch=6000", written)

    def test_fetch_latest_dispatch_uses_read_only_workflow_runs_endpoint(self):
        calls = []
        response = {
            "workflow_runs": [{
                "id": 123,
                "event": "repository_dispatch",
                "created_at": "2026-12-09T05:00:00Z",
            }]
        }

        def opener(request, timeout):
            calls.append((request, timeout))
            return _Response(json.dumps(response).encode("utf-8"), status=200)

        rows = fetch_latest_dispatch(
            environ={
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "DOTA2_SCHEDULER_WORKFLOW_ID": "439535751",
            },
            opener=opener,
        )
        self.assertEqual(rows["id"], 123)
        request, timeout = calls[0]
        self.assertEqual(request.method, "GET")
        query = parse_qs(urlparse(request.full_url).query)
        self.assertEqual(query["event"], ["repository_dispatch"])
        self.assertEqual(query["per_page"], ["1"])
        self.assertEqual(timeout, 15)

    def test_queue_next_cycle_waits_until_anchor_plus_interval(self):
        calls = []
        sleeps = []

        def opener(request, timeout):
            calls.append((request, timeout))
            if request.method == "GET":
                return _Response(json.dumps({"workflow_runs": []}).encode("utf-8"), status=200)
            return _Response(b"", status=204)

        payload = queue_next_cycle(
            1000,
            environ={
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_RUN_ID": "42",
                "GITHUB_EVENT_NAME": "repository_dispatch",
                "DOTA2_SCHEDULE_INTERVAL_SECONDS": "300",
            },
            opener=opener,
            now_epoch=1200,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(sleeps, [100.0])
        self.assertEqual(payload["event_type"], CHAIN_EVENT_TYPE)
        self.assertEqual(payload["client_payload"]["parent_run_id"], "42")
        self.assertEqual([request.method for request, _ in calls], ["GET", "POST"])
        request, timeout = next(
            (request, timeout) for request, timeout in calls
            if request.method == "POST"
        )
        posted = json.loads(request.data.decode("utf-8"))
        self.assertEqual(posted["event_type"], CHAIN_EVENT_TYPE)
        self.assertEqual(timeout, 15)

    def test_queue_next_cycle_does_not_sleep_after_due_time(self):
        sleeps = []

        def opener(request, timeout):
            if request.method == "GET":
                return _Response(json.dumps({"workflow_runs": []}).encode("utf-8"), status=200)
            return _Response(b"", status=204)

        queue_next_cycle(
            1000,
            environ={
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "DOTA2_SCHEDULE_INTERVAL_SECONDS": "300",
            },
            opener=opener,
            now_epoch=1500,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(sleeps, [])


    def test_queue_skips_when_another_dispatch_is_already_queued(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.method)
            payload = {"workflow_runs": [{
                "id": 55,
                "status": "queued",
                "conclusion": None,
                "created_at": "1970-01-01T00:21:00Z",
            }]}
            return _Response(json.dumps(payload).encode("utf-8"), status=200)

        result = queue_next_cycle(
            1000,
            environ={
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_RUN_ID": "42",
                "GITHUB_EVENT_NAME": "push",
                "DOTA2_SCHEDULE_INTERVAL_SECONDS": "300",
            },
            opener=opener,
            now_epoch=1200,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(result["status"], "SKIPPED")
        self.assertEqual(result["reason"], "another_dispatch_already_queued_or_running")
        self.assertEqual(calls, ["GET"])

    def test_queue_skips_when_another_recent_dispatch_succeeded(self):
        payload = {"workflow_runs": [{
            "id": 56,
            "status": "completed",
            "conclusion": "success",
            "created_at": "1970-01-01T00:21:00Z",
        }]}
        calls = []

        def opener(request, timeout):
            calls.append(request.method)
            return _Response(json.dumps(payload).encode("utf-8"), status=200)

        result = queue_next_cycle(
            1000,
            environ={
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_RUN_ID": "42",
                "DOTA2_SCHEDULE_INTERVAL_SECONDS": "300",
            },
            opener=opener,
            now_epoch=1200,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(result["status"], "SKIPPED")
        self.assertEqual(result["reason"], "recent_successful_dispatch_has_queued_successor")
        self.assertEqual(calls, ["GET"])

    def test_queue_allows_current_dispatch_to_enqueue_its_own_successor(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.method)
            if request.method == "GET":
                payload = {"workflow_runs": [{
                    "id": 42,
                    "status": "in_progress",
                    "conclusion": None,
                    "created_at": "1970-01-01T00:21:00Z",
                }]}
                return _Response(json.dumps(payload).encode("utf-8"), status=200)
            return _Response(b"", status=204)

        result = queue_next_cycle(
            1000,
            environ={
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_RUN_ID": "42",
                "GITHUB_EVENT_NAME": "repository_dispatch",
                "DOTA2_SCHEDULE_INTERVAL_SECONDS": "300",
            },
            opener=opener,
            now_epoch=1200,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(result["event_type"], CHAIN_EVENT_TYPE)
        self.assertEqual(calls, ["GET", "POST"])

    def test_queue_reseeds_after_recent_cancelled_dispatch(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.method)
            if request.method == "GET":
                payload = {"workflow_runs": [{
                    "id": 57,
                    "status": "completed",
                    "conclusion": "cancelled",
                    "created_at": "1970-01-01T00:21:00Z",
                }]}
                return _Response(json.dumps(payload).encode("utf-8"), status=200)
            return _Response(b"", status=204)

        result = queue_next_cycle(
            1000,
            environ={
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_RUN_ID": "42",
                "DOTA2_SCHEDULE_INTERVAL_SECONDS": "300",
            },
            opener=opener,
            now_epoch=1200,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(result["event_type"], CHAIN_EVENT_TYPE)
        self.assertEqual(calls, ["GET", "POST"])

    def test_queue_fails_closed_when_dispatch_preflight_is_unavailable(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.method)
            raise OSError("GitHub API unavailable")

        with self.assertRaises(OSError):
            queue_next_cycle(
                1000,
                environ={
                    "GITHUB_REPOSITORY": "owner/repo",
                    "GITHUB_TOKEN": "test-token",
                    "GITHUB_RUN_ID": "42",
                    "DOTA2_SCHEDULE_INTERVAL_SECONDS": "300",
                },
                opener=opener,
                now_epoch=1200,
                sleep_fn=lambda _: None,
            )
        self.assertEqual(calls, ["GET"])

if __name__ == "__main__":
    unittest.main()
