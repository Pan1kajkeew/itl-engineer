import unittest

from dota2.telegram_bot import (
    _scheduler_health_for_request,
    _scheduler_status_line,
    _source_freshness_label,
)


class TelegramSchedulerStatusTests(unittest.TestCase):
    def test_status_line_includes_status_age_missed_cycles_and_reason(self):
        line = _scheduler_status_line({
            "status": "STALE",
            "observed_trigger": "push",
            "last_successful_run_at_utc": "2026-12-08T10:27:31Z",
            "age_seconds": 20546,
            "estimated_missed_intervals": 68,
            "reason_code": "SCHEDULE_GAP_EXCEEDED",
        })
        self.assertIn("STALE", line)
        self.assertIn("trigger: push", line)
        self.assertIn("age: 20546s", line)
        self.assertIn("missed: 68", line)
        self.assertIn("reason: SCHEDULE_GAP_EXCEEDED", line)

    def test_status_line_shows_lower_bounds_when_exact_age_is_unavailable(self):
        line = _scheduler_status_line({
            "status": "STALE",
            "observed_trigger": "external-monitor",
            "reason_code": "NO_SUCCESS_WITHIN_RECENT_HISTORY_WINDOW",
            "age_seconds": None,
            "estimated_missed_intervals": None,
            "last_successful_run_age_lower_bound_seconds": 29700,
            "estimated_missed_intervals_lower_bound": 99,
        })
        self.assertIn("STALE", line)
        self.assertIn("age: ≥29700s", line)
        self.assertIn("missed: ≥99", line)
        self.assertIn("reason: NO_SUCCESS_WITHIN_RECENT_HISTORY_WINDOW", line)

    def test_exact_age_and_missed_count_take_precedence_over_lower_bounds(self):
        line = _scheduler_status_line({
            "status": "STALE",
            "age_seconds": 1800,
            "estimated_missed_intervals": 5,
            "last_successful_run_age_lower_bound_seconds": 29700,
            "estimated_missed_intervals_lower_bound": 99,
        })
        self.assertIn("age: 1800s", line)
        self.assertIn("missed: 5", line)
        self.assertNotIn("≥", line)

    def test_request_time_reclassifies_a_snapshot_that_has_become_stale(self):
        snapshot_scheduler = {
            "status": "FRESH",
            "observed_trigger": "schedule",
            "last_successful_run_at_utc": "2026-12-08T10:27:31Z",
            "age_seconds": 300,
            "estimated_missed_intervals": 0,
        }
        current = _scheduler_health_for_request(
            snapshot_scheduler,
            "2026-12-08T16:13:21Z",
        )
        self.assertEqual(current["status"], "STALE")
        self.assertEqual(current["reason_code"], "SCHEDULE_GAP_EXCEEDED")
        self.assertEqual(current["age_seconds"], 20750)
        self.assertEqual(current["estimated_missed_intervals"], 69)

    def test_source_status_line_displays_request_time_freshness_and_threshold(self):
        line = _source_freshness_label({
            "status": "FRESH",
            "freshness": {
                "status": "STALE",
                "age_seconds": 901,
                "stale_after_seconds": 900,
            },
        })
        self.assertEqual(line, "STALE (age 901s / limit 900s)")

    def test_source_status_line_fails_closed_when_age_is_missing(self):
        self.assertEqual(
            _source_freshness_label({"status": "UNKNOWN"}),
            "UNKNOWN (age UNKNOWN)",
        )

    def test_unknown_status_does_not_invent_age_or_missed_count(self):
        line = _scheduler_status_line({})
        self.assertIn("UNKNOWN", line)
        self.assertIn("age: UNKNOWN", line)
        self.assertIn("missed: UNKNOWN", line)
        self.assertIn("reason: UNKNOWN", line)


if __name__ == "__main__":
    unittest.main()
