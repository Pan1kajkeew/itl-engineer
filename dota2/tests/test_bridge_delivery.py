from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from dota2.bridge_delivery import deliver_analysis, split_telegram_text
from dota2.store import Store


class BridgeDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.old_data_dir = os.environ.get("DATA_DIR")
        os.environ["DATA_DIR"] = self.temp.name
        self.addCleanup(self._restore_data_dir)
        self.store = Store()
        self.path = Path(self.temp.name) / "latest_analysis.json"

    def _restore_data_dir(self):
        if self.old_data_dir is None:
            os.environ.pop("DATA_DIR", None)
        else:
            os.environ["DATA_DIR"] = self.old_data_dir

    def write_report(self, **overrides):
        payload = {
            "schema_version": 1,
            "status": "ready",
            "analysis_id": "snapshot-1:analysis-1",
            "source_snapshot_id": "snapshot-1",
            "decision": "WAIT",
            "report_text": "DOTA 2 ANALYSIS\nНЕ ВХОДИТЬ",
        }
        payload.update(overrides)
        self.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_not_ready_report_is_not_sent(self):
        self.write_report(status="empty")
        calls = []
        result = deliver_analysis(self.path, chats=["123"], sender=lambda c, t: calls.append((c, t)), store=self.store)
        self.assertEqual(result["reason"], "analysis_not_ready")
        self.assertEqual(calls, [])

    def test_report_is_sent_once_per_chat(self):
        self.write_report()
        calls = []
        sender = lambda chat, text: calls.append((chat, text))

        first = deliver_analysis(self.path, chats=["123", "456"], sender=sender, store=self.store)
        second = deliver_analysis(self.path, chats=["123", "456"], sender=sender, store=self.store)

        self.assertEqual(first["delivered"], 2)
        self.assertEqual(first["status"], "delivered")
        self.assertEqual(first["sent_chunks"], 2)
        self.assertEqual(second["delivered"], 2)
        self.assertEqual(second["status"], "deduplicated")
        self.assertEqual(second["sent_chunks"], 0)
        self.assertEqual(second["deduplicated_recipients"], 2)
        self.assertEqual(len(calls), 2)

    def test_failed_recipient_is_retried_without_duplicate_to_successful_chat(self):
        self.write_report()
        successful = []
        failing_once = {"456": True}

        def sender(chat, text):
            if chat == "456" and failing_once["456"]:
                failing_once["456"] = False
                raise RuntimeError("temporary")
            successful.append(chat)

        first = deliver_analysis(self.path, chats=["123", "456"], sender=sender, store=self.store)
        second = deliver_analysis(self.path, chats=["123", "456"], sender=sender, store=self.store)

        self.assertEqual(first["status"], "partial")
        self.assertEqual(second["status"], "delivered")
        self.assertEqual(successful, ["123", "456"])

    def test_text_splits_below_limit(self):
        chunks = split_telegram_text("x" * 8000, limit=3900)
        self.assertEqual("".join(chunks), "x" * 8000)
        self.assertTrue(all(len(chunk) <= 3900 for chunk in chunks))


if __name__ == "__main__":
    unittest.main()
