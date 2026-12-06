from __future__ import annotations

import io
import unittest
import urllib.error
from unittest.mock import patch

from dota2.providers.http import get_json
from dota2.providers.opendota import _fetch_list_with_retry, fetch_pro_matches_page


class HTTPProviderTests(unittest.TestCase):
    def test_http_error_preserves_retry_after_without_exposing_credentials(self):
        error = urllib.error.HTTPError(
            "https://api.opendota.com/api/teams",
            429,
            "Too Many Requests",
            {"Retry-After": "7", "X-Rate-Limit-Remaining": "0"},
            io.BytesIO(b'{"error":"rate limited"}'),
        )
        with patch("urllib.request.urlopen", side_effect=error):
            payload, meta = get_json("https://api.opendota.com/api/teams?api_key=SECRET")

        self.assertIsNone(payload)
        self.assertEqual(meta["http_status"], 429)
        self.assertEqual(meta["retry_after_seconds"], 7.0)
        self.assertEqual(meta["rate_limit_remaining"], "0")
        self.assertIn("rate limited", meta["error"])
        self.assertNotIn("SECRET", repr(meta))

    def test_opendota_retry_honours_retry_after(self):
        with (
            patch(
                "dota2.providers.opendota.get_json",
                side_effect=[
                    (None, {
                        "status": "ERROR",
                        "http_status": 429,
                        "retry_after_seconds": 9.0,
                    }),
                    ([{"team_id": 1}], {
                        "status": "OK",
                        "http_status": 200,
                    }),
                ],
            ),
            patch("dota2.providers.opendota.time.sleep") as sleep,
        ):
            payload, meta = _fetch_list_with_retry("/teams", "OpenDotaTeams")

        self.assertEqual(payload, [{"team_id": 1}])
        self.assertEqual(meta["http_status"], 200)
        sleep.assert_called_once_with(9.0)

    def test_opendota_uses_bounded_default_backoff_when_header_absent(self):
        with (
            patch(
                "dota2.providers.opendota.get_json",
                side_effect=[
                    (None, {"status": "ERROR", "http_status": 429}),
                    ([{"team_id": 1}], {"status": "OK", "http_status": 200}),
                ],
            ),
            patch("dota2.providers.opendota.time.sleep") as sleep,
        ):
            payload, _ = _fetch_list_with_retry("/teams", "OpenDotaTeams")

        self.assertEqual(payload, [{"team_id": 1}])
        sleep.assert_called_once_with(4.0)


    def test_pro_matches_page_uses_less_than_match_id_cursor(self):
        with patch(
            "dota2.providers.opendota.get_json",
            return_value=(
                [{"match_id": 123, "start_time": 1000}],
                {"status": "OK", "http_status": 200},
            ),
        ) as request:
            payload = fetch_pro_matches_page(less_than_match_id=124)

        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["matches"][0]["match_id"], 123)
        requested_url = request.call_args.args[0]
        self.assertIn("/proMatches?", requested_url)
        self.assertIn("less_than_match_id=124", requested_url)


if __name__ == "__main__":
    unittest.main()
