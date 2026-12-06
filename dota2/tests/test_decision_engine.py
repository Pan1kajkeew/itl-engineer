from __future__ import annotations

import unittest

from dota2.analysis import analyze_fixtures, build_form
from dota2.decision_engine import assess_series_fixture


class DirectionalDecisionTests(unittest.TestCase):
    def setUp(self):
        self.captured = "2026-12-06T10:00:00Z"
        self.fixture = {
            "id": "series-1",
            "teams": ["Team Yandex", "Natus Vincere"],
            "series_format": "BO3",
            "scheduled_start_utc": "2026-12-06T11:00:00Z",
            "status": "not_started",
            "verification": "PANDASCORE_FIXTURE_RECORD_ONLY",
        }

    def strong_history(self):
        rows = []
        for index in range(6):
            rows.append({
                "match_id": f"y-{index}",
                "radiant_name": "Team Yandex",
                "dire_name": f"Opponent Y{index}",
                "start_time": 1796000000 + index * 100,
                "radiant_win": True,
            })
            rows.append({
                "match_id": f"n-{index}",
                "radiant_name": f"Opponent N{index}",
                "dire_name": "Natus Vincere",
                "start_time": 1796000500 + index * 100,
                "radiant_win": True,
            })
        return rows

    def test_strong_directional_edge_names_team_and_series_market(self):
        result = analyze_fixtures(
            self.strong_history(),
            [self.fixture],
            captured_at=self.captured,
            history_source_status="OK",
        )
        pick = result["fixture_lean"][0]
        self.assertEqual(pick["decision"], "WAIT")
        self.assertEqual(pick["candidate_team"], "Team Yandex")
        self.assertIsNone(pick["recommended_team"])
        self.assertFalse(pick["bet_allowed"])
        self.assertEqual(pick["market"], "series_winner")
        self.assertEqual(pick["market_label"], "победитель серии BO3")
        self.assertGreaterEqual(len(pick["evidence"]), 2)
        self.assertEqual(pick["model_status"], "NOT_CALIBRATED")
        self.assertIsNone(pick["numeric_probability"])
        self.assertFalse(pick["is_calibrated_probability"])

    def test_low_opponent_sample_still_names_candidate_team(self):
        fixture = dict(self.fixture, teams=["LGD Gaming", "CyberHero"])
        form = {
            "LGD Gaming": {"games": 7, "wins": 4, "win_rate": 4 / 7},
            "cyberhero": {"games": 2, "wins": 0, "win_rate": 0.0},
        }
        elo = {
            "LGD Gaming": {"rating": 1517.0, "matches_in_sample": 7},
            "cyberhero": {"rating": 1468.2, "matches_in_sample": 2},
        }
        result = assess_series_fixture(
            fixture=fixture,
            matches=[],
            form=form,
            elo=elo,
            captured_at=self.captured,
            history_source_status="OK",
        )
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["candidate_team"], "LGD Gaming")
        self.assertIsNone(result["recommended_team"])
        self.assertIn("минимум 6", " ".join(result["blockers"]))

    def test_map_market_is_not_copied_from_series_pick(self):
        result = analyze_fixtures(
            self.strong_history(),
            [self.fixture],
            captured_at=self.captured,
            history_source_status="OK",
        )
        self.assertEqual(result["decision"]["series"], "WAIT")
        self.assertEqual(result["decision"]["candidate_team"], "Team Yandex")
        self.assertIsNone(result["decision"]["recommended_team"])
        self.assertEqual(result["map_decision"]["decision"], "WAIT")
        self.assertIsNone(result["map_decision"]["recommended_team"])

    def test_insufficient_sample_returns_wait_not_blank_no_pick(self):
        short = self.strong_history()[:4]
        result = analyze_fixtures(
            short,
            [self.fixture],
            captured_at=self.captured,
            history_source_status="OK",
        )
        pick = result["fixture_lean"][0]
        self.assertEqual(pick["decision"], "WAIT")
        self.assertIsNone(pick["recommended_team"])
        self.assertTrue(pick["blockers"])

    def test_failed_history_source_passes_instead_of_guessing(self):
        result = analyze_fixtures(
            self.strong_history(),
            [self.fixture],
            captured_at=self.captured,
            history_source_status="ERROR",
        )
        pick = result["fixture_lean"][0]
        self.assertEqual(pick["decision"], "PASS")
        self.assertIsNone(pick["recommended_team"])

    def test_past_start_with_not_started_status_waits_for_status_reconciliation(self):
        fixture = dict(self.fixture, scheduled_start_utc="2026-12-06T09:00:00Z")
        result = analyze_fixtures(
            self.strong_history(),
            [fixture],
            captured_at=self.captured,
            history_source_status="OK",
        )
        self.assertEqual(result["fixture_lean"][0]["decision"], "WAIT")
        self.assertIn("плановое начало", " ".join(result["fixture_lean"][0]["blockers"]).lower())


if __name__ == "__main__":
    unittest.main()
