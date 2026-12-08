from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from dota2 import telegram_bot
from dota2.store import Store


class TelegramPollerLockTests(unittest.TestCase):
    def test_second_process_lock_is_rejected_and_lock_can_be_reacquired(self):
        with tempfile.TemporaryDirectory() as folder:
            lock_path = Path(folder) / "runtime" / "telegram-poller.lock"
            first = telegram_bot.TelegramPollerLock(lock_path)
            second = telegram_bot.TelegramPollerLock(lock_path)

            first.acquire()
            try:
                with self.assertRaisesRegex(RuntimeError, "already owns"):
                    second.acquire()
            finally:
                first.release()

            with second:
                self.assertTrue(lock_path.exists())

    def test_lock_is_released_when_context_exits_with_exception(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "telegram-poller.lock"
            lock = telegram_bot.TelegramPollerLock(path)
            with self.assertRaisesRegex(ValueError, "sentinel"):
                with lock:
                    raise ValueError("sentinel")
            with telegram_bot.TelegramPollerLock(path):
                pass


class TelegramOffsetPersistenceTests(unittest.TestCase):
    def test_sqlite_offset_survives_store_recreation(self):
        with tempfile.TemporaryDirectory() as folder:
            offset_file = Path(folder) / "output" / "telegram_offset.json"
            with (
                patch.dict(os.environ, {"DATA_DIR": folder}),
                patch.object(telegram_bot, "OFFSET_FILE", offset_file),
            ):
                first_store = Store()
                telegram_bot._save_offset(12345, first_store)
                second_store = Store()
                self.assertEqual(telegram_bot._load_offset(second_store), 12345)
                self.assertEqual(
                    second_store.get_state("telegram_update_offset"),
                    12345,
                )
                self.assertEqual(
                    json.loads(offset_file.read_text(encoding="utf-8"))["offset"],
                    12345,
                )

    def test_legacy_offset_file_is_migrated_into_sqlite(self):
        with tempfile.TemporaryDirectory() as folder:
            offset_file = Path(folder) / "legacy-offset.json"
            offset_file.write_text('{"offset": 678}', encoding="utf-8")
            with (
                patch.dict(os.environ, {"DATA_DIR": folder}),
                patch.object(telegram_bot, "OFFSET_FILE", offset_file),
            ):
                store = Store()
                self.assertEqual(telegram_bot._load_offset(store), 678)
                self.assertEqual(store.get_state("telegram_update_offset"), 678)


class TelegramUpdateAcknowledgementTests(unittest.TestCase):
    def test_transient_failure_does_not_advance_failed_update_offset_or_heartbeat(self):
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.dict(os.environ, {"DATA_DIR": folder}),
                patch.object(telegram_bot, "OFFSET_FILE", Path(folder) / "offset.json"),
            ):
                store = Store()
                handled = []

                def handler(update):
                    handled.append(update["update_id"])
                    if update["update_id"] == 102:
                        raise urllib.error.URLError("temporary Telegram failure")

                offset, retryable, retry_after = telegram_bot._process_telegram_updates(
                    [{"update_id": 101}, {"update_id": 102}],
                    0,
                    store,
                    handler=handler,
                )

                self.assertEqual(offset, 102)
                self.assertTrue(retryable)
                self.assertIsNone(retry_after)
                self.assertEqual(handled, [101, 102])
                self.assertEqual(store.get_state("telegram_update_offset"), 102)
                self.assertIsNone(store.get_state("telegram_worker_heartbeat_utc"))

    def test_successful_retry_acknowledges_update_and_writes_heartbeat(self):
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.dict(os.environ, {"DATA_DIR": folder}),
                patch.object(telegram_bot, "OFFSET_FILE", Path(folder) / "offset.json"),
            ):
                store = Store()
                offset, retryable, retry_after = telegram_bot._process_telegram_updates(
                    [{"update_id": 102}],
                    102,
                    store,
                    handler=lambda update: None,
                )

                self.assertEqual(offset, 103)
                self.assertFalse(retryable)
                self.assertIsNone(retry_after)
                self.assertEqual(store.get_state("telegram_update_offset"), 103)
                self.assertIsNotNone(store.get_state("telegram_worker_heartbeat_utc"))
                self.assertEqual(
                    store.get_state("telegram_worker_heartbeat_utc"),
                    store.get_state("telegram_worker_poll_success_utc"),
                )

    def test_empty_successful_poll_still_refreshes_heartbeat(self):
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.dict(os.environ, {"DATA_DIR": folder}),
                patch.object(telegram_bot, "OFFSET_FILE", Path(folder) / "offset.json"),
            ):
                store = Store()
                offset, retryable, _ = telegram_bot._process_telegram_updates(
                    [], 5, store, handler=lambda update: None
                )
                self.assertEqual(offset, 5)
                self.assertFalse(retryable)
                self.assertIsNotNone(store.get_state("telegram_worker_heartbeat_utc"))

    def test_permanent_handler_error_is_acknowledged_but_not_retried_forever(self):
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.dict(os.environ, {"DATA_DIR": folder}),
                patch.object(telegram_bot, "OFFSET_FILE", Path(folder) / "offset.json"),
                patch.object(telegram_bot, "send_message"),
            ):
                store = Store()

                def handler(update):
                    raise ValueError("invalid command payload")

                offset, retryable, _ = telegram_bot._process_telegram_updates(
                    [{"update_id": 44}], 0, store, handler=handler
                )
                self.assertEqual(offset, 45)
                self.assertFalse(retryable)
                self.assertEqual(store.get_state("telegram_update_offset"), 45)


class WorkerStateRecoveryTests(unittest.TestCase):
    def test_first_boot_is_unknown_and_second_boot_proves_state_survived(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"DATA_DIR": folder}):
                first_store = Store()
                first = telegram_bot.record_worker_start(
                    first_store,
                    "2026-12-08T12:00:00Z",
                )
                self.assertEqual(first["status"], "UNKNOWN_FIRST_BOOT")
                self.assertEqual(first["restart_count"], 1)

                restarted_store = Store()
                second = telegram_bot.record_worker_start(
                    restarted_store,
                    "2026-12-08T12:10:00Z",
                )
                self.assertEqual(second["status"], "RECOVERED")
                self.assertEqual(second["restart_count"], 2)
                self.assertEqual(
                    second["previous_started_at_utc"],
                    "2026-12-08T12:00:00Z",
                )

    def test_render_polling_owner_rejects_github_actions_mode(self):
        with self.assertRaisesRegex(RuntimeError, "not configured as the Telegram"):
            telegram_bot._require_render_polling_owner("github-actions")
        self.assertEqual(
            telegram_bot._require_render_polling_owner("render"),
            "render",
        )


class WorkerHeartbeatStatusTests(unittest.TestCase):
    def test_missing_heartbeat_is_unknown(self):
        self.assertEqual(
            telegram_bot._heartbeat_status(
                None,
                90,
                "2026-12-08T12:00:00Z",
            ),
            "UNKNOWN",
        )

    def test_old_heartbeat_is_stale(self):
        self.assertEqual(
            telegram_bot._heartbeat_status(
                "2026-12-08T11:58:00Z",
                90,
                "2026-12-08T12:00:00Z",
            ),
            "STALE",
        )

    def test_recent_heartbeat_is_fresh(self):
        self.assertEqual(
            telegram_bot._heartbeat_status(
                "2026-12-08T11:59:30Z",
                90,
                "2026-12-08T12:00:00Z",
            ),
            "FRESH",
        )


if __name__ == "__main__":
    unittest.main()
