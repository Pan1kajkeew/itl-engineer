import unittest
from io import BytesIO
from urllib.error import HTTPError
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import dota2.fixtures as fixture_module
import os
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dota2.analysis import build_elo, build_form
from dota2.identity import canonical_team, tracked_team_names, tracked_teams_by_tier
from dota2.telegram_bot import _main_keyboard, telegram_error_is_retryable, telegram_http_error_info
from dota2.store import Store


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

    def test_manual_fixture_accepts_team_spirit_and_extended_teams(self):
        original_path = fixture_module.FIXTURES_PATH
        with TemporaryDirectory() as temp_dir:
            fixture_module.FIXTURES_PATH = Path(temp_dir) / "fixtures.json"
            try:
                for index, team in enumerate(("Team Spirit", "PARIVISION", "1win Team",
                                              "Aurora Gaming", "LGD Gaming", "GamerLegion")):
                    when = (datetime.now(timezone.utc) + timedelta(hours=2 + index)).isoformat()
                    fixture, created = fixture_module.add_fixture(
                        team, "Opponent", when, "BO3", "Unit test", "https://example.com/match"
                    )
                    self.assertTrue(created)
                    self.assertEqual(fixture["teams"][0], team)
            finally:
                fixture_module.FIXTURES_PATH = original_path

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

    def test_store_prunes_old_snapshots_and_sent_events(self):
        with TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"DATA_DIR": temp}):
                store = Store()
                now = datetime.now(timezone.utc)
                for index in range(30):
                    stamp = (now - timedelta(minutes=30-index)).isoformat()
                    store.save_snapshot(
                        {
                            "snapshot_id": f"snapshot-{index}",
                            "captured_at_utc": stamp,
                        },
                        f"snapshot-{index}.json",
                    )
                old_event = (now - timedelta(days=120)).isoformat()
                new_event = now.isoformat()
                store.mark_event_once("old-event", old_event)
                store.mark_event_once("new-event", new_event)
                store.prune_history(snapshot_limit=24, event_retention_days=90)
                with store.connect() as db:
                    snapshot_count = db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
                    old_exists = db.execute(
                        "SELECT 1 FROM sent_events WHERE event_key='old-event'"
                    ).fetchone()
                    new_exists = db.execute(
                        "SELECT 1 FROM sent_events WHERE event_key='new-event'"
                    ).fetchone()
                self.assertEqual(snapshot_count, 24)
                self.assertIsNone(old_exists)
                self.assertIsNotNone(new_exists)

    def test_telegram_api_retries_transient_errors_only(self):
        transient = HTTPError(
            "https://api.telegram.org/bot<redacted>/sendMessage",
            429,
            "Too Many Requests",
            {},
            BytesIO(b'{"ok":false,"description":"Too Many Requests","parameters":{"retry_after":3}}'),
        )
        permanent = HTTPError(
            "https://api.telegram.org/bot<redacted>/answerCallbackQuery",
            400,
            "Bad Request",
            {},
            BytesIO(b'{"ok":false,"description":"query is too old"}'),
        )
        code, description, retry_after = telegram_http_error_info(transient)
        self.assertEqual(code, 429)
        self.assertEqual(description, "Too Many Requests")
        self.assertEqual(retry_after, 3)
        self.assertTrue(telegram_error_is_retryable(transient, code))
        self.assertFalse(telegram_error_is_retryable(permanent, 400))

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
