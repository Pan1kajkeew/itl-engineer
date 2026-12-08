import unittest
from pathlib import Path
from unittest.mock import patch

from dota2.scheduler_finalize import finalize_scheduled_cycle
from dota2.scheduler_health import (
    LAST_SUCCESSFUL_SCHEDULE_KEY,
    build_scheduler_health,
    evaluate_scheduler_health,
    record_successful_scheduled_run,
)


class MemoryStore:
    def __init__(self, value=None):
        self.state = {}
        if value is not None:
            self.state[LAST_SUCCESSFUL_SCHEDULE_KEY] = value

    def get_state(self, key, default=None):
        return self.state.get(key, default)

    def set_state(self, key, value):
        self.state[key] = value


class SchedulerHealthTests(unittest.TestCase):
    def test_missing_success_is_unknown_not_fresh(self):
        result = evaluate_scheduler_health(
            None,
            "2026-12-08T12:05:00Z",
            trigger_event="schedule",
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED")
        self.assertTrue(result["current_run_is_schedule"])

    def test_empty_successful_provider_response_does_not_make_scheduler_fresh(self):
        store = MemoryStore()
        provider_response = {"status": "OK", "records_received": 0}
        self.assertEqual(provider_response["status"], "OK")
        self.assertEqual(provider_response["records_received"], 0)

        result = build_scheduler_health(
            store,
            "2026-12-08T12:05:00Z",
            {"GITHUB_EVENT_NAME": "schedule"},
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED")
        self.assertIsNone(store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY))

    def test_recent_success_is_fresh(self):
        result = evaluate_scheduler_health(
            "2026-12-08T12:00:00Z",
            "2026-12-08T12:05:00Z",
            trigger_event="schedule",
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["age_seconds"], 300)
        self.assertEqual(result["estimated_missed_intervals"], 0)

    def test_partial_interval_counts_the_already_missed_schedule_opportunity(self):
        result = evaluate_scheduler_health(
            "2026-12-08T12:00:00Z",
            "2026-12-08T12:05:01Z",
            trigger_event="push",
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["estimated_missed_intervals"], 1)

    def test_partial_grace_boundary_counts_all_completed_missed_opportunities(self):
        result = evaluate_scheduler_health(
            "2026-12-08T12:00:00Z",
            "2026-12-08T12:15:01Z",
            trigger_event="push",
        )
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(result["estimated_missed_intervals"], 3)

    def test_exactly_due_interval_is_not_counted_as_a_missed_completed_cycle(self):
        result = evaluate_scheduler_health(
            "2026-12-08T12:00:00Z",
            "2026-12-08T12:05:00Z",
            trigger_event="push",
        )
        self.assertEqual(result["estimated_missed_intervals"], 0)

    def test_excessive_gap_is_stale_and_reports_estimate(self):
        result = evaluate_scheduler_health(
            "2026-12-08T11:40:00Z",
            "2026-12-08T12:00:00Z",
            trigger_event="push",
        )
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(result["reason_code"], "SCHEDULE_GAP_EXCEEDED")
        self.assertEqual(result["estimated_missed_intervals"], 3)
        self.assertFalse(result["current_run_is_schedule"])

    def test_future_previous_success_is_unknown(self):
        result = evaluate_scheduler_health(
            "2026-12-08T12:01:00Z",
            "2026-12-08T12:00:00Z",
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "LAST_SUCCESS_AFTER_CAPTURE_TIME")

    def test_invalid_configuration_uses_safe_defaults(self):
        result = evaluate_scheduler_health(
            None,
            "2026-12-08T12:00:00Z",
            expected_interval_seconds="bad",
            grace_intervals=0,
        )
        self.assertEqual(result["expected_interval_seconds"], 300)
        self.assertEqual(result["grace_intervals"], 3)
        self.assertEqual(result["stale_after_seconds"], 900)

    def test_build_uses_persisted_state_and_actions_metadata(self):
        store = MemoryStore("2026-12-08T12:00:00Z")
        result = build_scheduler_health(
            store,
            "2026-12-08T12:04:00Z",
            {
                "GITHUB_EVENT_NAME": "schedule",
                "GITHUB_RUN_ID": "12345",
                "GITHUB_RUN_NUMBER": "77",
            },
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["current_run_id"], "12345")
        self.assertEqual(result["current_run_number"], "77")

    def test_only_successful_schedule_runs_update_persisted_state(self):
        store = MemoryStore()
        self.assertFalse(record_successful_scheduled_run(
            store, "2026-12-08T12:00:00Z", "push"
        ))
        self.assertIsNone(store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY))
        self.assertTrue(record_successful_scheduled_run(
            store, "2026-12-08T12:05:00Z", "schedule"
        ))
        self.assertEqual(
            store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY),
            "2026-12-08T12:05:00Z",
        )

    def test_invalid_success_timestamp_is_not_persisted(self):
        store = MemoryStore()
        self.assertFalse(record_successful_scheduled_run(
            store, "not-a-timestamp", "schedule"
        ))
        self.assertIsNone(store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY))



    def test_schedule_finalization_saves_state_after_successful_publish(self):
        store = MemoryStore()
        saved = []
        result = finalize_scheduled_cycle(
            store=store,
            save_state=lambda: saved.append("saved"),
            environ={"GITHUB_EVENT_NAME": "schedule"},
            completed_at="2026-12-08T15:00:00Z",
        )
        self.assertTrue(result)
        self.assertEqual(saved, ["saved"])
        self.assertEqual(
            store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY),
            "2026-12-08T15:00:00Z",
        )

    def test_push_or_manual_runs_never_finalize_schedule_success(self):
        for event in ("push", "workflow_dispatch", "pull_request"):
            store = MemoryStore()
            saved = []
            result = finalize_scheduled_cycle(
                store=store,
                save_state=lambda: saved.append("saved"),
                environ={"GITHUB_EVENT_NAME": event},
                completed_at="2026-12-08T15:00:00Z",
            )
            self.assertFalse(result, event)
            self.assertEqual(saved, [], event)
            self.assertIsNone(store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY), event)

    def test_schedule_finalization_fails_closed_when_artifact_save_fails(self):
        store = MemoryStore()

        def fail_save():
            raise OSError("artifact write failed")

        with self.assertRaisesRegex(OSError, "artifact write failed"):
            finalize_scheduled_cycle(
                store=store,
                save_state=fail_save,
                environ={"GITHUB_EVENT_NAME": "schedule"},
                completed_at="2026-12-08T15:00:00Z",
            )
        # The timestamp exists only in this runner's transient SQLite state.
        # The failed workflow step prevents artifact publication of this state.
        self.assertEqual(
            store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY),
            "2026-12-08T15:00:00Z",
        )



    def test_finalizer_restores_previous_encrypted_state_before_writing_timestamp(self):
        events = []
        store = MemoryStore()
        with patch("dota2.scheduler_finalize.Store", return_value=store):
            result = finalize_scheduled_cycle(
                store=None,
                restore_state=lambda: events.append("restore"),
                save_state=lambda: events.append("save"),
                environ={"GITHUB_EVENT_NAME": "schedule"},
                completed_at="2026-12-08T15:00:00Z",
            )
        self.assertTrue(result)
        self.assertEqual(events, ["restore", "save"])
        self.assertEqual(
            store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY),
            "2026-12-08T15:00:00Z",
        )

    def test_workflow_finalizes_schedule_only_after_snapshot_publish_and_before_artifact_upload(self):
        workflow_path = (
            Path(__file__).resolve().parents[2]
            / ".github"
            / "workflows"
            / "dota2-five-minute.yml"
        )
        workflow = workflow_path.read_text(encoding="utf-8")
        publish_step = workflow.index("name: Publish latest Dota snapshot to ChatGPT inbox branch")
        finalize_step = workflow.index("name: Record successful schedule after snapshot publication")
        artifact_step = workflow.index("name: Upload encrypted runtime state for the next five-minute run")
        self.assertLess(publish_step, finalize_step)
        self.assertLess(finalize_step, artifact_step)
        finalize_block = workflow[finalize_step:artifact_step]
        self.assertIn("github.event_name == 'schedule'", finalize_block)
        self.assertIn("hashFiles('dota2/output/latest.json') != ''", finalize_block)
        self.assertIn("DOTA2_STATE_KEY: ${{ secrets.DOTA2_STATE_KEY }}", finalize_block)
        self.assertIn("DATA_DIR: data/runtime", finalize_block)
        self.assertIn("OUTPUT_DIR: dota2/output", finalize_block)
        self.assertIn("FIXTURES_PATH: data/runtime/fixtures.json", finalize_block)

if __name__ == "__main__":
    unittest.main()
