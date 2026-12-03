import unittest

from dota2.quality import evaluate_grade, normalize_name, parse_time
from dota2.reconcile import reconcile, canonical_team


class QualityTests(unittest.TestCase):
    def test_aliases(self):
        self.assertEqual(canonical_team("Team Liquid"), "team liquid")
        self.assertEqual(canonical_team("Yandex"), "team yandex")
        self.assertEqual(canonical_team("Unknown"), "unknown")

    def test_timestamp_without_timezone_is_unknown(self):
        self.assertIsNone(parse_time("2026-12-03T10:00:00"))

    def test_grade_requires_two_sources(self):
        self.assertEqual(evaluate_grade({"source_count": 1, "teams": ["team liquid"], "start_time": "x"}), "B")

    def test_reconcile_match(self):
        p = [{
            "id": 1, "name": "Liquid vs X", "begin_at": "2026-12-03T10:00:00Z",
            "status": "finished",
            "opponents": [{"opponent": {"id": 10, "name": "Team Liquid"}}, {"opponent": {"id": 20, "name": "CyberHero"}}],
            "results": [{"team_id": 10, "score": 2}, {"team_id": 20, "score": 0}]
        }]
        o = [{
            "match_id": 99, "start_time": 1796292000,
            "radiant_name": "Team Liquid", "dire_name": "CyberHero",
            "radiant_win": True, "duration": 2000
        }]
        # The full opponent identity is matched, not only the tracked team.
        result = reconcile(p, o)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["quality_grade"], "A")


if __name__ == "__main__":
    unittest.main()
