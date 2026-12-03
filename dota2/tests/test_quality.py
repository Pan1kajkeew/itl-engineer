import unittest
from dota2.quality import age_seconds, freshness_status, parse_time, quality_grade


class QualityTests(unittest.TestCase):
    def test_timezone_naive_timestamp_is_unknown(self):
        self.assertIsNone(parse_time("2026-12-03T10:00:00"))

    def test_timestamp_age(self):
        self.assertEqual(
            age_seconds("2026-12-03T10:00:00Z", "2026-12-03T10:00:30Z"),
            30
        )

    def test_stale_live_data(self):
        self.assertEqual(
            freshness_status("2026-12-03T10:00:00Z", "2026-12-03T10:01:01Z"),
            "STALE"
        )

    def test_future_timestamp_not_fresh(self):
        self.assertEqual(
            freshness_status("2026-12-03T10:01:00Z", "2026-12-03T10:00:00Z"),
            "FUTURE_TIMESTAMP"
        )

    def test_single_source_never_grade_a_or_b(self):
        self.assertEqual(
            quality_grade(source_count=1, exact_map_result_verified=False),
            "C"
        )

    def test_conflict_is_grade_d(self):
        self.assertEqual(quality_grade(conflicts=["winner_mismatch"]), "D")


if __name__ == "__main__":
    unittest.main()
