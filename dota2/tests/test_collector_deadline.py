from __future__ import annotations

import io
import json
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

from dota2.collector_deadline import (
    CollectorDeadline, reset_current_deadline, set_current_deadline,
)
from dota2.providers.http import get_json
from dota2.providers.pandascore import fetch_upcoming_matches
from dota2.scheduler_remote import _fetch_workflow_runs


def _response(payload=b"[]"):
    response = MagicMock()
    response.status = 200
    response.headers = {}
    response.read.return_value = payload
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


class CollectorDeadlineTests(unittest.TestCase):
    def _activate(self, clock, seconds):
        deadline = CollectorDeadline.create(seconds, clock=lambda: clock[0])
        token = set_current_deadline(deadline)
        self.addCleanup(reset_current_deadline, token)
        return deadline

    def test_snapshot_collector_creates_and_clears_one_shared_deadline(self):
        from dota2.collector import SnapshotCollector
        collector = SnapshotCollector.__new__(SnapshotCollector)
        observed = []

        def fake_build():
            from dota2.collector_deadline import current_deadline
            observed.append(current_deadline())
            return {"snapshot": True}, "isolated-test-path"

        collector._build_with_deadline = fake_build
        with patch.dict("os.environ", {"DOTA2_COLLECTOR_EXECUTION_DEADLINE_SECONDS": "7"}):
            result = collector.build()
        self.assertEqual(result[0], {"snapshot": True})
        self.assertIsNotNone(observed[0])
        self.assertAlmostEqual(observed[0].deadline_at - observed[0].started_at, 7.0)
        from dota2.collector_deadline import current_deadline
        self.assertIsNone(current_deadline())

    def test_remaining_budget_is_monotonic_and_never_negative(self):
        clock = [100.0]
        deadline = self._activate(clock, 5)
        self.assertEqual(deadline.remaining, 5.0)
        clock[0] = 103.25
        self.assertEqual(deadline.remaining, 1.75)
        clock[0] = 110.0
        self.assertEqual(deadline.remaining, 0.0)

    def test_zero_and_negative_budget_prevent_request(self):
        for seconds in (0, -5):
            with self.subTest(seconds=seconds):
                clock = [100.0]
                self._activate(clock, seconds)
                with patch("dota2.providers.http.time.monotonic", side_effect=lambda: clock[0]), \
                     patch("urllib.request.urlopen") as request:
                    payload, meta = get_json("https://api.opendota.com/api/live")
                self.assertIsNone(payload)
                self.assertEqual(meta["status"], "DEADLINE_EXHAUSTED")
                request.assert_not_called()

    def test_http_timeout_is_capped_by_shared_remaining_budget(self):
        clock = [100.0]
        self._activate(clock, 3.0)
        with patch("dota2.providers.http.time.monotonic", side_effect=lambda: clock[0]), \
             patch("urllib.request.urlopen", return_value=_response()) as request:
            payload, meta = get_json("https://api.opendota.com/api/live", timeout=20)
        self.assertEqual(payload, [])
        self.assertEqual(request.call_args.kwargs["timeout"], 3.0)

    def test_retry_sleep_cannot_cross_collector_deadline(self):
        clock = [100.0]
        self._activate(clock, 4.0)
        error = urllib.error.HTTPError(
            "https://api.opendota.com/api/live", 429, "Too Many Requests",
            {"Retry-After": "30"}, io.BytesIO(b"rate limited"),
        )
        def advance_sleep(seconds):
            clock[0] += seconds
        with patch("dota2.providers.http.time.monotonic", side_effect=lambda: clock[0]), \
             patch("dota2.providers.http.time.sleep", side_effect=advance_sleep) as sleep, \
             patch("urllib.request.urlopen", side_effect=[error]) as request:
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertIsNone(payload)
        self.assertEqual(sleep.call_args.args[0], 4.0)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(meta["status"], "DEADLINE_EXHAUSTED")

    def test_sequential_requests_share_one_execution_budget(self):
        clock = [100.0]
        self._activate(clock, 5.0)
        request_number = [0]

        def first_request(*args, **kwargs):
            request_number[0] += 1
            if request_number[0] == 1:
                clock[0] += 4.0
            return _response()
        with patch("dota2.providers.http.time.monotonic", side_effect=lambda: clock[0]), \
             patch("urllib.request.urlopen", side_effect=first_request) as request:
            first, first_meta = get_json("https://api.opendota.com/api/live")
            second, second_meta = get_json("https://api.opendota.com/api/live", timeout=20)
        self.assertEqual(first, [])
        self.assertEqual(second, [])
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.kwargs["timeout"], 1.0)

    def test_pandascore_http_timeout_is_capped_by_collector_deadline(self):
        clock = [100.0]
        self._activate(clock, 2.5)
        with patch.dict("os.environ", {"PANDASCORE_TOKEN": "fixture-token"}), \
             patch("dota2.providers.pandascore.urllib.request.urlopen", return_value=_response()) as request:
            result = fetch_upcoming_matches()
        self.assertEqual(result["status"], "OK")
        self.assertEqual(request.call_args.kwargs["timeout"], 2.5)

    def test_scheduler_health_http_timeout_is_capped_by_collector_deadline(self):
        clock = [100.0]
        self._activate(clock, 1.75)
        response = MagicMock()
        response.read.return_value = b'{"workflow_runs":[]}'
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        opener = MagicMock(return_value=response)
        rows = _fetch_workflow_runs("owner/repo", "123", {}, opener)
        self.assertEqual(rows, [])
        self.assertEqual(opener.call_args.kwargs["timeout"], 1.75)


    def test_slow_pandascore_response_body_is_rejected_after_deadline(self):
        clock = [100.0]
        self._activate(clock, 2.0)
        response = _FakeStreamingResponse(clock, 2.1)
        with (
            patch.dict("os.environ", {"PANDASCORE_TOKEN": "fixture-token"}),
            patch("dota2.providers.pandascore.urllib.request.urlopen", return_value=response),
        ):
            result = fetch_upcoming_matches()
        self.assertEqual(result["status"], "DEADLINE_EXHAUSTED")
        self.assertEqual(response.fp.socket.timeouts, [2.0])

    def test_slow_scheduler_health_response_body_is_rejected_after_deadline(self):
        clock = [100.0]
        self._activate(clock, 2.0)
        response = _FakeStreamingResponse(clock, 2.1, b'{"workflow_runs":[]}')
        opener = MagicMock(return_value=response)
        with self.assertRaises(TimeoutError):
            _fetch_workflow_runs("owner/repo", "123", {}, opener)
        self.assertEqual(response.fp.socket.timeouts, [2.0])

    def test_slow_http_error_body_is_rejected_after_deadline(self):
        clock = [100.0]
        self._activate(clock, 2.0)
        body = _FakeStreamingBody(clock, 2.1, b"rate limited")
        error = urllib.error.HTTPError(
            "https://api.opendota.com/api/live", 429, "Too Many Requests", {}, body
        )
        with (
            patch("dota2.providers.http.time.monotonic", side_effect=lambda: clock[0]),
            patch("urllib.request.urlopen", side_effect=error),
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")
        self.assertIsNone(payload)
        self.assertEqual(meta["status"], "DEADLINE_EXHAUSTED")
        self.assertEqual(body.socket.timeouts, [2.0])

    def test_cancellation_does_not_schedule_retry(self):
        clock = [100.0]
        self._activate(clock, 10.0)
        with patch("dota2.providers.http.time.monotonic", side_effect=lambda: clock[0]), \
             patch("urllib.request.urlopen", side_effect=KeyboardInterrupt) as request, \
             patch("dota2.providers.http.time.sleep") as sleep:
            with self.assertRaises(KeyboardInterrupt):
                get_json("https://api.opendota.com/api/live")
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()



    def test_slow_streaming_response_body_is_rejected_after_deadline(self):
        from types import SimpleNamespace

        clock = [100.0]
        deadline = self._activate(clock, 2.0)

        class FakeSocket:
            def __init__(self):
                self.timeouts = []

            def settimeout(self, value):
                self.timeouts.append(value)

        class StreamingBody:
            def __init__(self):
                self.socket = FakeSocket()
                self.fp = SimpleNamespace(raw=SimpleNamespace(_sock=self.socket))

            def read1(self, size):
                clock[0] += 2.1
                return b"[]"

        class StreamingResponse:
            status = 200
            headers = {}

            def __init__(self):
                self.fp = StreamingBody()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        response = StreamingResponse()
        with (
            patch("dota2.providers.http.time.monotonic", side_effect=lambda: clock[0]),
            patch("urllib.request.urlopen", return_value=response),
        ):
            payload, meta = get_json("https://api.opendota.com/api/live")

        self.assertIsNone(payload)
        self.assertEqual(meta["status"], "DEADLINE_EXHAUSTED")
        self.assertEqual(response.fp.socket.timeouts, [2.0])
        self.assertTrue(deadline.exhausted)


    def test_quota_ledger_lock_wait_is_bounded_by_collector_deadline(self):
        import sqlite3
        import tempfile
        import time
        from pathlib import Path
        from dota2.providers.quota import authorize_request
        from dota2.collector_deadline import reset_current_deadline, set_current_deadline

        with tempfile.TemporaryDirectory() as folder, patch.dict(
            "os.environ",
            {
                "DATA_DIR": folder,
                "OPENDOTA_MONTHLY_BUDGET": "100",
                "OPENDOTA_DAILY_BUDGET": "100",
                "OPENDOTA_CRITICAL_RESERVE": "0",
            },
        ):
            authorize_request("https://api.opendota.com/api/live")
            database = Path(folder) / "dota2.sqlite3"
            blocker = sqlite3.connect(database, timeout=1, isolation_level=None)
            blocker.execute("BEGIN IMMEDIATE")
            deadline = CollectorDeadline.create(0.15)
            token = set_current_deadline(deadline)
            started = time.monotonic()
            try:
                with patch("urllib.request.urlopen") as request:
                    payload, meta = get_json("https://api.opendota.com/api/live")
                elapsed = time.monotonic() - started
                request.assert_not_called()
                self.assertIsNone(payload)
                self.assertIn(meta["status"], {"DEADLINE_EXHAUSTED", "ERROR"})
                if meta["status"] == "ERROR":
                    self.assertEqual(meta["error_category"], "QUOTA_MANAGER_UNAVAILABLE")
                self.assertLess(elapsed, 0.5)
            finally:
                reset_current_deadline(token)
                blocker.rollback()
                blocker.close()


class _FakeDeadlineSocket:
    def __init__(self):
        self.timeouts = []

    def settimeout(self, value):
        self.timeouts.append(value)


class _FakeStreamingBody:
    def __init__(self, clock, advance, payload=b"[]"):
        from types import SimpleNamespace
        self.clock = clock
        self.advance = advance
        self.payload = payload
        self.socket = _FakeDeadlineSocket()
        self.fp = SimpleNamespace(raw=SimpleNamespace(_sock=self.socket))

    def read1(self, size):
        self.clock[0] += self.advance
        payload, self.payload = self.payload[:size], self.payload[size:]
        return payload

    def close(self):
        self.closed = True


class _FakeStreamingResponse:
    status = 200
    headers = {}

    def __init__(self, clock, advance, payload=b"[]"):
        self.fp = _FakeStreamingBody(clock, advance, payload)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

if __name__ == "__main__":
    unittest.main()

# Exact-head CI trigger: all deadline tests above are part of the V9 acceptance suite.

# CI evidence is recorded in V9_ACCEPTANCE_REPORT.md.

# Exact final-head CI verification marker.
