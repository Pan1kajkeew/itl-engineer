import unittest

from dota2.analysis import build_elo, build_form
from dota2.identity import canonical_team, tracked_team_names, tracked_teams_by_tier
from dota2.telegram_bot import _main_keyboard


class TeamConfigTests(unittest.TestCase):
    def test_eight_configured_teams_and_aliases(self):
        expected = {
            "Team Yandex": "Yandex",
            "Team Liquid": "Liquid",
            "Team Spirit": "Spirit",
            "PARIVISION": "PARI",
            "1win Team": "1win",
            "Aurora Gaming": "Aurora",
            "LGD Gaming": "LGD",
            "GamerLegion": "Gamer Legion",
        }
        self.assertEqual(len(tracked_team_names()), 8)
        for canonical, alias in expected.items():
            self.assertIn(canonical, tracked_team_names())
            self.assertEqual(canonical_team(alias), canonical)

    def test_core_and_extended_groups(self):
        groups = tracked_teams_by_tier()
        self.assertEqual(len(groups["core"]), 4)
        self.assertEqual(len(groups["extended"]), 4)

    def test_form_includes_all_tracked_teams(self):
        rows = [{
            "match_id": 1,
            "radiant_name": "Team Spirit",
            "dire_name": "PARIVISION",
            "start_time": 1796292000,
            "radiant_win": True,
        }]
        form = build_form(rows)
        self.assertEqual(form["Team Spirit"]["wins"], 1)
        self.assertEqual(form["PARIVISION"]["losses"], 1)
        self.assertIn("Aurora Gaming", form)

    def test_inline_keyboard_exposes_user_and_admin_actions(self):
        user_menu = _main_keyboard(admin=False)
        admin_menu = _main_keyboard(admin=True)
        user_callbacks = {
            button["callback_data"]
            for row in user_menu["inline_keyboard"]
            for button in row
        }
        admin_callbacks = {
            button["callback_data"]
            for row in admin_menu["inline_keyboard"]
            for button in row
        }
        self.assertIn("panel:teams", user_callbacks)
        self.assertIn("panel:snapshot", user_callbacks)
        self.assertIn("panel:bundle", user_callbacks)
        self.assertIn("panel:requests", admin_callbacks)
        self.assertIn("panel:users", admin_callbacks)

    def test_elo_keeps_opponents_for_context(self):
        rows = [{
            "match_id": 1,
            "radiant_name": "Team Liquid",
            "dire_name": "Opponent",
            "start_time": 1796292000,
            "radiant_win": True,
        }]
        ratings = build_elo(rows)
        self.assertIn("Team Liquid", ratings)
        self.assertIn("opponent", ratings)
        self.assertTrue(ratings["Team Liquid"]["tracked"])
        self.assertFalse(ratings["opponent"]["tracked"])


if __name__ == "__main__":
    unittest.main()
