from __future__ import annotations

import math
import unittest

from dota2.analysis import _valid_history_matches, build_elo, build_form


class AnalysisInputValidationTests(unittest.TestCase):
    def _valid_matches(self):
        return [
            {
                "match_id": "1",
                "start_time": 100,
                "radiant_name": "Team Yandex",
                "dire_name": "Team Liquid",
                "radiant_win": True,
            },
            {
                "match_id": "2",
                "start_time": 200,
                "radiant_name": "Team Liquid",
                "dire_name": "Team Yandex",
                "radiant_win": False,
            },
        ]

    def test_history_normalizer_ignores_malformed_rows_and_timestamps(self):
        rows = self._valid_matches() + [
            None,
            "not-a-row",
            {"start_time": True, "radiant_name": "Team Yandex", "dire_name": "Team Liquid", "radiant_win": True},
            {"start_time": float("nan"), "radiant_name": "Team Yandex", "dire_name": "Team Liquid", "radiant_win": True},
            {"start_time": float("inf"), "radiant_name": "Team Yandex", "dire_name": "Team Liquid", "radiant_win": True},
            {"start_time": "invalid", "radiant_name": "Team Yandex", "dire_name": "Team Liquid", "radiant_win": True},
            {"start_time": 300, "radiant_name": "Team Yandex", "dire_name": "Team Yandex", "radiant_win": True},
            {"start_time": 400, "radiant_name": "Team Yandex", "dire_name": "Team Liquid", "radiant_win": "true"},
        ]
        cleaned = _valid_history_matches(rows)
        self.assertEqual([row["match_id"] for row in cleaned], ["1", "2"])
        self.assertTrue(all(isinstance(row["start_time"], int) for row in cleaned))

    def test_build_form_and_elo_ignore_malformed_history(self):
        rows = self._valid_matches() + [None, "bad", {"start_time": float("nan")}]
        form = build_form(rows, teams=["Team Yandex"])
        elo = build_elo(rows)
        self.assertTrue(elo)
        self.assertTrue(form)
        self.assertEqual(sum(row["games"] for row in form.values()) >= 2, True)
        self.assertTrue(all(math.isfinite(value["rating"]) for value in elo.values()))

    def test_build_form_uses_safe_default_for_invalid_window(self):
        for value in (True, 0, -1, float("inf"), float("nan"), "bad"):
            result = build_form(self._valid_matches(), window=value, teams=["Team Yandex"])
            self.assertTrue(result)
            self.assertEqual(next(iter(result.values()))["window_limit"], 20)

    def test_build_elo_rejects_invalid_k_factor(self):
        rows = self._valid_matches()
        for value in (True, 0, -1, 100.1, float("inf"), float("nan"), "bad"):
            with self.subTest(k=value):
                self.assertEqual(build_elo(rows, k=value), {})

    def test_build_elo_remains_finite_with_long_rating_gaps(self):
        rows = []
        for index in range(1000):
            rows.append({
                "match_id": str(index),
                "start_time": index + 1,
                "radiant_name": "Team Alpha",
                "dire_name": "Team Beta",
                "radiant_win": index % 2 == 0,
            })
        ratings = build_elo(rows)
        self.assertTrue(ratings)
        self.assertTrue(all(math.isfinite(row["rating"]) for row in ratings.values()))


if __name__ == "__main__":
    unittest.main()
