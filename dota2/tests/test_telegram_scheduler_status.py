import unittest

from dota2.telegram_bot import _scheduler_status_line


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

    def test_unknown_status_does_not_invent_age_or_missed_count(self):
        line = _scheduler_status_line({})
        self.assertIn("UNKNOWN", line)
        self.assertIn("age: UNKNOWN", line)
        self.assertIn("missed: UNKNOWN", line)
        self.assertIn("reason: UNKNOWN", line)


if __name__ == "__main__":
    unittest.main()
