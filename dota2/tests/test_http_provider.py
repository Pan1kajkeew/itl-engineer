from __future__ import annotations

import io
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from dota2.providers.http import get_json
from dota2.providers.opendota import fetch_pro_matches_page


def response(payload=b"[]", status=200, headers=None):
    item = MagicMock()
    item.status = status
    item.headers = headers or {}
    item.read.return_value = payload
    item.__enter__.return_value = item
    item.__exit__.return_value = False
    return item


class HTTPProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "DATA_DIR": self.temp.name,
            "OPENDOTA_MONTHLY_BUDGET": "100",
            "OPENDOTA_DAILY_BUDGET": "100",
            "OPENDOTA_CRITICAL_RESERVE": "0",
            "OPENDOTA_RETRY_BUDGET": "100",
            "OPENDOTA_MAX_RETRIES": "2",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_http_error_preserves_retry_after_without_exposing_credentials(self):
        error = urllib.error.HTTPError(
            "https://api.opendota.com/api/teams",
            429,
            "Too Many Requests",
            {"Retry-After": "7", "X-Rate-Limit-Remaining": "0"},
            io.BytesIO(b'{"error":"rate limited"}'),
        )
        with (
            patch("urllib.request.urlopen", side_effect=[error, response()]),
            patch("dota2.providers.http.time.sleep") as sleep,
        ):
            payload, meta = get_json("https://api.opendota.com/api/teams?api_key=SECRET")

        self.assertEqual(payload, [])
        self.assertEqual(meta["http_status"], 200)
        self.assertEqual(meta["retry_count"], 1)
        self.assertEqual(sleep.call_args.args[0], 7.0)
        self.assertNotIn("SECRET", repr(meta))

    def test_retry_after_is_capped_by_cumulative_sleep_budget(self):
        error = urllib.error.HTTPError(
            "https://api.opendota.com/api/live", 429, "Too Many Requests",
            {"Retry-After": "600"}, io.BytesIO(b"rate limited"),
        )
        with (
            patch.dict(os.environ, {"OPENDOTA_RETRY_SLEEP_BUDGET_SECONDS": "5"}),
            patch("urllib.request.urlopen", side_effect=[error]) as request,
            patch("dota2.providers.http.time.sleep") as sleep,
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertIsNone(payload)
        self.assertEqual(request.call_count, 1)
        self.assertGreater(sleep.call_args.args[0], 4.9)
        self.assertLessEqual(sleep.call_args.args[0], 5.0)
        self.assertTrue(meta["retry_deferred"])
        self.assertEqual(meta["retry_defer_reason"], "RETRY_DELAY_EXCEEDS_REMAINING_BUDGET")

    def test_521_and_5xx_are_retried_by_the_shared_http_layer(self):
        error = urllib.error.HTTPError(
            "https://api.opendota.com/api/live", 521, "Web Server Is Down",
            {"Retry-After": "0"}, io.BytesIO(b"unavailable"),
        )
        with (
            patch("urllib.request.urlopen", side_effect=[error, response()]) as request,
            patch("dota2.providers.http.time.sleep"),
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertEqual(payload, [])
        self.assertEqual(request.call_count, 2)
        self.assertEqual(meta["retry_count"], 1)

    def test_timeout_and_connection_errors_are_bounded_retries(self):
        with (
            patch("urllib.request.urlopen", side_effect=[TimeoutError("timeout")] * 3) as request,
            patch("dota2.providers.http.time.sleep"),
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertIsNone(payload)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(meta["error_category"], "TIMEOUT")

    def test_direct_pro_matches_call_is_budgeted_through_shared_client(self):
        with patch("dota2.providers.opendota.get_json", return_value=(
            [{"match_id": 123, "start_time": 1000}],
            {"status": "OK", "http_status": 200},
        )) as request:
            payload = fetch_pro_matches_page(less_than_match_id=124)
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["matches"][0]["match_id"], 123)
        requested_url = request.call_args.args[0]
        self.assertIn("/proMatches?", requested_url)
        self.assertIn("less_than_match_id=124", requested_url)

    def test_non_opendota_urls_are_not_charged_to_opendota_budget(self):
        with patch("urllib.request.urlopen", return_value=response()):
            payload, meta = get_json("https://example.com/data")
        self.assertEqual(payload, [])
        self.assertNotIn("budget_usage", meta)


if __name__ == "__main__":
    unittest.main()
