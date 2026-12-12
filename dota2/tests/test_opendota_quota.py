from __future__ import annotations

import io
from unittest.mock import MagicMock
import os
import shutil
import tempfile
import sqlite3
from pathlib import Path
import threading
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from dota2.providers.quota import authorize_request, finish_request, quota_report, record_cache_hit
from dota2.providers.http import get_json


def _response(payload=b"[]"):
    item = MagicMock()
    item.status = 200
    item.headers = {}
    item.read.return_value = payload
    item.__enter__.return_value = item
    item.__exit__.return_value = False
    return item


class OpenDotaQuotaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "DATA_DIR": self.temp.name,
            "OPENDOTA_MONTHLY_BUDGET": "100",
            "OPENDOTA_DAILY_BUDGET": "100",
            "OPENDOTA_CRITICAL_RESERVE": "0",
            "OPENDOTA_RETRY_BUDGET": "20",
            "OPENDOTA_MAX_RETRIES": "2",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_priority_and_match_id_classification(self):
        live = authorize_request("https://api.opendota.com/api/live")
        details = authorize_request("https://api.opendota.com/api/matches/12345?api_key=SECRET")
        teams = authorize_request("https://api.opendota.com/api/teams")
        self.assertEqual(live["priority"], "P0")
        self.assertEqual(details["priority"], "P1")
        self.assertEqual(details["match_id"], "12345")
        self.assertEqual(details["endpoint"], "/matches/12345")
        self.assertEqual(teams["priority"], "P1")

    def test_cache_hit_is_reported_as_saved_call_not_charged_request(self):
        record_cache_hit("https://api.opendota.com/api/teams")
        report = quota_report()
        self.assertEqual(report["cache_savings"], 1)
        self.assertEqual(report["requests_month"], 0)
        teams = next(row for row in report["endpoint_usage"] if row["endpoint"] == "/teams")
        self.assertEqual(teams["requests"], 0)
        self.assertEqual(teams["cache_hits"], 1)

    def test_ledger_persists_across_reopen_and_report_counts_attempts(self):
        reservation = authorize_request("https://api.opendota.com/api/proMatches")
        finish_request(reservation["request_id"], 200, "OK", 15)
        finish_request(reservation["request_id"], 200, "OK", 15)
        report = quota_report()
        self.assertEqual(report["status"], "OK")
        self.assertEqual(report["requests_month"], 1)
        self.assertEqual(report["requests_day"], 1)
        self.assertEqual(report["errors"], 0)

    def test_noncritical_requests_protect_monthly_critical_reserve(self):
        with patch.dict(os.environ, {
            "OPENDOTA_MONTHLY_BUDGET": "5",
            "OPENDOTA_CRITICAL_RESERVE": "2",
            "OPENDOTA_DAILY_BUDGET": "100",
        }):
            allowed = [authorize_request("https://api.opendota.com/api/teams")["allowed"] for _ in range(4)]
            self.assertEqual(allowed, [True, True, True, False])
            critical = authorize_request("https://api.opendota.com/api/live")
            self.assertTrue(critical["allowed"])

    def test_monthly_exhaustion_blocks_critical_requests_too(self):
        with patch.dict(os.environ, {
            "OPENDOTA_MONTHLY_BUDGET": "1",
            "OPENDOTA_CRITICAL_RESERVE": "0",
        }):
            self.assertTrue(authorize_request("https://api.opendota.com/api/live")["allowed"])
            blocked = authorize_request("https://api.opendota.com/api/proMatches")
            self.assertFalse(blocked["allowed"])
            self.assertEqual(blocked["error_category"], "MONTHLY_BUDGET_EXHAUSTED")
            self.assertEqual(quota_report()["blocked_requests"], 1)

    def test_per_minute_budget_is_enforced(self):
        with patch.dict(os.environ, {"OPENDOTA_PER_MINUTE_BUDGET": "1"}):
            self.assertTrue(authorize_request("https://api.opendota.com/api/live")["allowed"])
            blocked = authorize_request("https://api.opendota.com/api/live")
            self.assertFalse(blocked["allowed"])
            self.assertEqual(blocked["error_category"], "PER_MINUTE_BUDGET_EXHAUSTED")

    def test_daily_budget_is_enforced(self):
        with patch.dict(os.environ, {"OPENDOTA_DAILY_BUDGET": "1"}):
            self.assertTrue(authorize_request("https://api.opendota.com/api/live")["allowed"])
            blocked = authorize_request("https://api.opendota.com/api/live")
            self.assertFalse(blocked["allowed"])
            self.assertEqual(blocked["error_category"], "DAILY_BUDGET_EXHAUSTED")

    def test_concurrent_reservations_cannot_overspend_budget(self):
        with patch.dict(os.environ, {
            "OPENDOTA_MONTHLY_BUDGET": "5",
            "OPENDOTA_CRITICAL_RESERVE": "0",
            "OPENDOTA_DAILY_BUDGET": "100",
        }):
            barrier = threading.Barrier(10)

            def reserve(_):
                barrier.wait()
                return authorize_request("https://api.opendota.com/api/live")["allowed"]

            with ThreadPoolExecutor(max_workers=10) as pool:
                results = list(pool.map(reserve, range(10)))
            self.assertEqual(sum(results), 5)
            self.assertEqual(quota_report()["requests_month"], 5)

    def test_endpoint_budget_can_block_one_endpoint(self):
        with patch.dict(os.environ, {"OPENDOTA_ENDPOINT_BUDGET": '{"/teams":1}'}):
            self.assertTrue(authorize_request("https://api.opendota.com/api/teams")["allowed"])
            blocked = authorize_request("https://api.opendota.com/api/teams")
            self.assertFalse(blocked["allowed"])
            self.assertEqual(blocked["error_category"], "ENDPOINT_BUDGET_EXHAUSTED")

    def test_retry_budget_counts_physical_retry_attempts(self):
        with patch.dict(os.environ, {"OPENDOTA_RETRY_BUDGET": "1"}):
            first = authorize_request("https://api.opendota.com/api/live", retry_count=1)
            second = authorize_request("https://api.opendota.com/api/live", retry_count=1)
            self.assertTrue(first["allowed"])
            self.assertFalse(second["allowed"])
            self.assertEqual(second["error_category"], "RETRY_BUDGET_EXHAUSTED")

    def test_http_521_is_retried_and_each_attempt_is_recorded(self):
        error = urllib.error.HTTPError(
            "https://api.opendota.com/api/live", 521, "Web Server Is Down",
            {"Retry-After": "0"}, io.BytesIO(b"upstream unavailable"),
        )
        with (
            patch("urllib.request.urlopen", side_effect=[error, _response()]),
            patch("dota2.providers.http.time.sleep") as sleep,
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertEqual(payload, [])
        self.assertEqual(meta["retry_count"], 1)
        self.assertEqual(quota_report()["requests_month"], 2)
        sleep.assert_called_once()

    def test_503_and_connection_reset_are_retried(self):
        server_error = urllib.error.HTTPError(
            "https://api.opendota.com/api/live", 503, "Unavailable",
            {}, io.BytesIO(b"unavailable"),
        )
        connection_error = urllib.error.URLError(ConnectionResetError("reset"))
        with (
            patch("urllib.request.urlopen", side_effect=[server_error, connection_error, _response()]) as request,
            patch("dota2.providers.http.time.sleep"),
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertEqual(payload, [])
        self.assertEqual(request.call_count, 3)
        self.assertEqual(meta["retry_count"], 2)

    def test_timeout_is_retried_with_bounded_attempts(self):
        with (
            patch("urllib.request.urlopen", side_effect=[TimeoutError("timeout"), TimeoutError("timeout"), TimeoutError("timeout")]) as request,
            patch("dota2.providers.http.time.sleep"),
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertIsNone(payload)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(meta["error_category"], "TIMEOUT")
        self.assertEqual(quota_report()["requests_month"], 3)

    def test_sqlite_checkpoint_copy_preserves_request_ledger(self):
        reservation = authorize_request("https://api.opendota.com/api/live")
        finish_request(reservation["request_id"], 200, "OK", 10)
        source = Path(self.temp.name) / "dota2.sqlite3"
        restored_dir = tempfile.mkdtemp()
        try:
            shutil.copy2(source, Path(restored_dir) / "dota2.sqlite3")
            with patch.dict(os.environ, {"DATA_DIR": restored_dir}):
                report = quota_report()
            self.assertEqual(report["requests_month"], 1)
        finally:
            shutil.rmtree(restored_dir)

    def test_corrupt_status_value_does_not_break_usage_report(self):
        authorize_request("https://api.opendota.com/api/live")
        db_path = Path(self.temp.name) / "dota2.sqlite3"
        db = sqlite3.connect(db_path)
        db.execute(
            """INSERT INTO provider_request_ledger
            (request_id,provider,endpoint,timestamp_utc,http_method,http_status,request_priority,
             response_status,retry_count,cache_hit,charged,error_category,match_id)
            VALUES('corrupt-row','opendota','/live','not-a-timestamp','GET',NULL,'P0',
                   'UNRECOGNIZED_STATUS',0,0,1,'TEST_CORRUPTION',NULL)"""
        )
        db.commit()
        db.close()
        self.assertEqual(quota_report()["status"], "OK")

    def test_budget_exhausted_does_not_call_provider(self):
        with patch.dict(os.environ, {"OPENDOTA_MONTHLY_BUDGET": "1", "OPENDOTA_CRITICAL_RESERVE": "0"}):
            authorize_request("https://api.opendota.com/api/live")
            with patch("urllib.request.urlopen") as request:
                payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertIsNone(payload)
        self.assertEqual(meta["status"], "BUDGET_EXHAUSTED")
        request.assert_not_called()



    def test_quota_ledger_uses_canonical_sqlite_connection_policy(self):
        from dota2.providers.quota import _connect

        db = _connect()
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 30000)
            self.assertIsNone(db.isolation_level)
        finally:
            db.close()

if __name__ == "__main__":
    unittest.main()
