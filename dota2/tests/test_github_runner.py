from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import dota2.github_runner as github_runner
from dota2.historical_calibration import HISTORY_FILENAME, MODEL_FILENAME, REPORT_FILENAME
from dota2.github_runner import _GitHubRedirectHandler


class GitHubArtifactRedirectTests(unittest.TestCase):
    def setUp(self):
        self.handler = _GitHubRedirectHandler()
        self.request = urllib.request.Request(
            "https://api.github.com/repos/example/project/actions/artifacts/123/zip",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer test-token",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ITL-Dota2-test",
            },
        )

    def test_cross_host_redirect_does_not_forward_github_credentials(self):
        redirected = self.handler.redirect_request(
            self.request,
            None,
            302,
            "Found",
            Message(),
            "https://artifact-storage.example.net/signed-download",
        )

        self.assertIsNotNone(redirected)
        header_names = {name.lower() for name in redirected.headers}
        header_names.update(name.lower() for name in redirected.unredirected_hdrs)
        self.assertNotIn("authorization", header_names)
        self.assertNotIn("x-github-api-version", header_names)
        self.assertNotIn("accept", header_names)

    def test_same_host_redirect_keeps_github_authorization(self):
        redirected = self.handler.redirect_request(
            self.request,
            None,
            302,
            "Found",
            Message(),
            "https://api.github.com/repos/example/project/next",
        )

        self.assertIsNotNone(redirected)
        headers = {name.lower(): value for name, value in redirected.headers.items()}
        self.assertEqual(headers.get("authorization"), "Bearer test-token")
        self.assertEqual(headers.get("x-github-api-version"), "2022-11-28")


class HistoricalCalibrationArtifactRefreshTests(unittest.TestCase):
    def _archive(self, trained_at):
        report = {
            "trained_at_utc": trained_at,
            "model_status": "CALIBRATED",
            "numeric_probabilities_allowed": True,
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"data/backfill/{HISTORY_FILENAME}", b"new-history")
            archive.writestr(f"data/backfill/{MODEL_FILENAME}", b"new-model")
            archive.writestr(
                f"data/backfill/{REPORT_FILENAME}",
                json.dumps(report).encode("utf-8"),
            )
        return buffer.getvalue()

    def test_newer_historical_artifact_replaces_existing_runtime_calibration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history_path = root / HISTORY_FILENAME
            model_path = root / MODEL_FILENAME
            report_path = root / REPORT_FILENAME
            for path in (history_path, model_path, report_path):
                path.parent.mkdir(parents=True, exist_ok=True)
            history_path.write_bytes(b"old-history")
            model_path.write_bytes(b"old-model")
            report_path.write_text(json.dumps({
                "trained_at_utc": "2026-12-06T22:49:00+00:00",
                "model_status": "CALIBRATION_FAILED",
            }), encoding="utf-8")

            artifact_list = json.dumps({
                "artifacts": [{
                    "id": 12345,
                    "name": "dota2-historical-calibration",
                    "expired": False,
                    "created_at": "2026-12-06T23:09:17Z",
                }]
            }).encode("utf-8")
            archive_bytes = self._archive("2026-12-06T23:07:19+00:00")

            def github_request(url, accept="application/vnd.github+json"):
                if "/actions/artifacts?per_page=100" in url:
                    return artifact_list
                if "/actions/artifacts/12345/zip" in url:
                    return archive_bytes
                raise AssertionError(f"Unexpected GitHub URL: {url}")

            with (
                patch.object(github_runner, "REPOSITORY", "Pan1kajkeew/itl-engineer"),
                patch.object(github_runner, "GITHUB_TOKEN", "test-token"),
                patch.object(github_runner, "HISTORY_PATH", history_path),
                patch.object(github_runner, "CALIBRATION_MODEL_PATH", model_path),
                patch.object(github_runner, "CALIBRATION_REPORT_PATH", report_path),
                patch.object(github_runner, "_github_request", side_effect=github_request),
            ):
                restored = github_runner._restore_historical_calibration_artifact()

            self.assertTrue(restored)
            self.assertEqual(history_path.read_bytes(), b"new-history")
            self.assertEqual(model_path.read_bytes(), b"new-model")
            updated_report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(updated_report["model_status"], "CALIBRATED")
            self.assertEqual(updated_report["source_artifact_id"], "12345")
            self.assertEqual(
                updated_report["source_artifact_created_at"],
                "2026-12-06T23:09:17Z",
            )

    def test_newer_runtime_refit_is_not_overwritten_by_older_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history_path = root / HISTORY_FILENAME
            report_path = root / REPORT_FILENAME
            history_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            history_path.write_bytes(b"runtime-history")
            report_path.write_text(json.dumps({
                "trained_at_utc": "2026-12-06T23:15:00+00:00",
                "model_status": "CALIBRATED",
            }), encoding="utf-8")
            artifact_list = json.dumps({
                "artifacts": [{
                    "id": 12345,
                    "name": "dota2-historical-calibration",
                    "expired": False,
                    "created_at": "2026-12-06T23:09:17Z",
                }]
            }).encode("utf-8")

            with (
                patch.object(github_runner, "REPOSITORY", "Pan1kajkeew/itl-engineer"),
                patch.object(github_runner, "GITHUB_TOKEN", "test-token"),
                patch.object(github_runner, "HISTORY_PATH", history_path),
                patch.object(github_runner, "CALIBRATION_REPORT_PATH", report_path),
                patch.object(
                    github_runner,
                    "_github_request",
                    return_value=artifact_list,
                ) as request,
            ):
                restored = github_runner._restore_historical_calibration_artifact()

            self.assertTrue(restored)
            self.assertEqual(request.call_count, 1)
            self.assertEqual(history_path.read_bytes(), b"runtime-history")



class LocalRuntimeStateRestoreTests(unittest.TestCase):
    def test_restores_local_encrypted_state_before_post_publish_finalization(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "data" / "runtime"
            artifact_path = root / "data" / "runtime-state.enc"
            db_path = runtime / "dota2.sqlite3"
            fixtures_path = runtime / "fixtures.json"
            latest_path = root / "dota2" / "output" / "latest.json"

            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("dota2.sqlite3", b"sqlite-state")
                archive.writestr("fixtures.json", b'{"fixtures":[]}')
                archive.writestr("latest.json", b'{"snapshot_id":"same-cycle"}')

            key = Fernet.generate_key()
            artifact_path.parent.mkdir(parents=True, exist_ok=True)
            artifact_path.write_bytes(Fernet(key).encrypt(buffer.getvalue()))

            with patch.multiple(
                github_runner,
                STATE_KEY=key.decode("ascii"),
                STATE_ARTIFACT_PATH=artifact_path,
                RUNTIME_DIR=runtime,
                DB_PATH=db_path,
                FIXTURES_PATH=fixtures_path,
                LATEST_PATH=latest_path,
            ):
                self.assertTrue(github_runner.restore_local_runtime_state_artifact())

            self.assertEqual(db_path.read_bytes(), b"sqlite-state")
            self.assertEqual(fixtures_path.read_bytes(), b'{"fixtures":[]}')
            self.assertEqual(latest_path.read_bytes(), b'{"snapshot_id":"same-cycle"}')



class TelegramPollingIsolationTests(unittest.TestCase):
    class MemoryStore:
        def __init__(self, initial=None):
            self.state = dict(initial or {})

        def get_state(self, key, default=None):
            return self.state.get(key, default)

        def set_state(self, key, value):
            self.state[key] = value

    def _run_poll(self, store, side_effect):
        with (
            patch.dict(github_runner.os.environ, {"TELEGRAM_UPDATES_MODE": "github-actions"}),
            patch.object(github_runner, "BOT_TOKEN", "test-token"),
            patch.object(github_runner, "telegram_call", side_effect=side_effect),
        ):
            return github_runner.poll_telegram_updates(store)

    def test_get_me_connection_reset_degrades_telegram_without_failing_cycle(self):
        store = self.MemoryStore()
        error = urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer"))

        processed = self._run_poll(store, error)

        self.assertEqual(processed, 0)
        self.assertEqual(store.get_state("telegram_poller_status"), "DEGRADED")
        self.assertEqual(store.get_state("telegram_poller_last_error")["phase"], "getMe")
        self.assertEqual(
            store.get_state("telegram_poller_last_error")["error_type"],
            "URLError",
        )
        self.assertTrue(store.get_state("telegram_worker_heartbeat_utc"))

    def test_get_updates_connection_reset_preserves_offset_and_returns_processed_count(self):
        store = self.MemoryStore({
            "telegram_webhook_cleared": True,
            "telegram_update_offset": 41,
        })
        error = urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer"))

        processed = self._run_poll(store, [{"username": "dota2ty"}, error])

        self.assertEqual(processed, 0)
        self.assertEqual(store.get_state("telegram_poller_status"), "DEGRADED")
        self.assertEqual(store.get_state("telegram_poller_last_error")["phase"], "getUpdates")
        self.assertEqual(store.get_state("telegram_update_offset"), 41)

    def test_successful_poll_clears_previous_degraded_status(self):
        store = self.MemoryStore({
            "telegram_webhook_cleared": True,
            "telegram_poller_status": "DEGRADED",
            "telegram_poller_last_error": {"phase": "getMe"},
        })

        processed = self._run_poll(store, [{"username": "dota2ty"}, []])

        self.assertEqual(processed, 0)
        self.assertEqual(store.get_state("telegram_poller_status"), "OK")
        self.assertIsNone(store.get_state("telegram_poller_last_error"))
        self.assertTrue(store.get_state("telegram_poller_last_success_at_utc"))


if __name__ == "__main__":
    unittest.main()
