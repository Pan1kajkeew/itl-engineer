from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import dota2.telegram_bot as telegram_bot


class TelegramPollerOwnershipTests(unittest.TestCase):
    def test_standalone_poller_requires_explicit_mode(self):
        for mode in ("", "github-actions", "production", "unknown"):
            with self.subTest(mode=mode):
                with patch.dict(os.environ, {"TELEGRAM_UPDATES_MODE": mode}):
                    with patch.object(telegram_bot, "BOT_TOKEN", "test-token"):
                        with patch.object(telegram_bot, "telegram_call") as telegram_call:
                            with self.assertRaisesRegex(SystemExit, "Standalone Telegram polling is disabled"):
                                telegram_bot.run_bot()
                            telegram_call.assert_not_called()

    def test_explicit_standalone_mode_passes_ownership_gate(self):
        with patch.dict(os.environ, {"TELEGRAM_UPDATES_MODE": "standalone"}):
            with patch.object(telegram_bot, "BOT_TOKEN", ""):
                with self.assertRaisesRegex(SystemExit, "Set TELEGRAM_BOT_TOKEN"):
                    telegram_bot.run_bot()


if __name__ == "__main__":
    unittest.main()
