from __future__ import annotations

import gzip
import io
import json
import stat
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken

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
            history = json.dumps({"matches": [{"match_id": "m-1", "start_time": 1}]}).encode("utf-8")
            archive.writestr(
                f"data/backfill/{HISTORY_FILENAME}", gzip.compress(history)
            )
            archive.writestr(
                f"data/backfill/{MODEL_FILENAME}",
                json.dumps({"model_version": 1}).encode("utf-8"),
            )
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
            restored_history = json.loads(gzip.decompress(history_path.read_bytes()).decode("utf-8"))
            self.assertEqual(restored_history["matches"][0]["match_id"], "m-1")
            self.assertEqual(
                json.loads(model_path.read_text(encoding="utf-8")),
                {"model_version": 1},
            )
            updated_report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(updated_report["model_status"], "CALIBRATED")
            self.assertEqual(updated_report["source_artifact_id"], "12345")
            self.assertEqual(
                updated_report["source_artifact_created_at"],
                "2026-12-06T23:09:17Z",
            )

    def test_corrupt_zip_is_not_installed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history_path = root / HISTORY_FILENAME
            model_path = root / MODEL_FILENAME
            report_path = root / REPORT_FILENAME
            for path in (history_path, model_path, report_path):
                path.parent.mkdir(parents=True, exist_ok=True)
            history_path.write_bytes(gzip.compress(b'{"matches":[]}'))
            model_path.write_text('{"old":true}', encoding="utf-8")
            report_path.write_text(json.dumps({
                "trained_at_utc": "2026-12-01T00:00:00+00:00"
            }), encoding="utf-8")
            artifact_list = json.dumps({"artifacts": [{
                "id": 12345, "name": "dota2-historical-calibration",
                "expired": False, "created_at": "2026-12-10T00:00:00Z"
            }]}).encode("utf-8")
            archive_bytes = self._archive("2026-12-10T00:00:00+00:00")

            def github_request(url, accept="application/vnd.github+json"):
                return artifact_list if "/actions/artifacts?per_page=100" in url else archive_bytes

            with (
                patch.object(github_runner, "REPOSITORY", "Pan1kajkeew/itl-engineer"),
                patch.object(github_runner, "GITHUB_TOKEN", "test-token"),
                patch.object(github_runner, "HISTORY_PATH", history_path),
                patch.object(github_runner, "CALIBRATION_MODEL_PATH", model_path),
                patch.object(github_runner, "CALIBRATION_REPORT_PATH", report_path),
                patch.object(github_runner, "_github_request", side_effect=github_request),
                patch.object(zipfile.ZipFile, "testzip", return_value="bad-member"),
            ):
                github_runner._restore_historical_calibration_artifact()

            self.assertEqual(json.loads(model_path.read_text(encoding="utf-8")), {"old": True})

    def test_invalid_gzip_or_json_payload_is_not_installed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history_path = root / HISTORY_FILENAME
            model_path = root / MODEL_FILENAME
            report_path = root / REPORT_FILENAME
            for path in (history_path, model_path, report_path):
                path.parent.mkdir(parents=True, exist_ok=True)
            history_path.write_bytes(gzip.compress(b'{"matches":[]}'))
            model_path.write_text('{"old":true}', encoding="utf-8")
            report_path.write_text(json.dumps({
                "trained_at_utc": "2026-12-01T00:00:00+00:00"
            }), encoding="utf-8")
            artifact_list = json.dumps({"artifacts": [{
                "id": 12345, "name": "dota2-historical-calibration",
                "expired": False, "created_at": "2026-12-10T00:00:00Z"
            }]}).encode("utf-8")
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(f"data/{HISTORY_FILENAME}", b"not-gzip")
                archive.writestr(f"data/{MODEL_FILENAME}", b"not-json")
                archive.writestr(f"data/{REPORT_FILENAME}", b'{"trained_at_utc":"2026-12-10T00:00:00Z"}')

            def github_request(url, accept="application/vnd.github+json"):
                return artifact_list if "/actions/artifacts?per_page=100" in url else buffer.getvalue()

            with (
                patch.object(github_runner, "REPOSITORY", "Pan1kajkeew/itl-engineer"),
                patch.object(github_runner, "GITHUB_TOKEN", "test-token"),
                patch.object(github_runner, "HISTORY_PATH", history_path),
                patch.object(github_runner, "CALIBRATION_MODEL_PATH", model_path),
                patch.object(github_runner, "CALIBRATION_REPORT_PATH", report_path),
                patch.object(github_runner, "_github_request", side_effect=github_request),
            ):
                github_runner._restore_historical_calibration_artifact()

            self.assertEqual(json.loads(model_path.read_text(encoding="utf-8")), {"old": True})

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
            import sqlite3

            root = Path(folder)
            runtime = root / "data" / "runtime"
            artifact_path = root / "data" / "runtime-state.enc"
            db_path = runtime / "dota2.sqlite3"
            fixtures_path = runtime / "fixtures.json"
            latest_path = root / "dota2" / "output" / "latest.json"
            source_db = root / "source.sqlite3"
            with sqlite3.connect(source_db) as db:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("INSERT INTO state VALUES ('telegram_update_offset', '91')")

            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(source_db, "dota2.sqlite3")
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

            with sqlite3.connect(db_path) as restored_db:
                self.assertEqual(restored_db.execute("SELECT value FROM state WHERE key='telegram_update_offset'").fetchone()[0], "91")
            self.assertEqual(fixtures_path.read_bytes(), b'{"fixtures":[]}')
            self.assertEqual(latest_path.read_bytes(), b'{"snapshot_id":"same-cycle"}')



class LatestSnapshotMetricsTests(unittest.TestCase):
    def test_missing_or_invalid_snapshot_reports_non_success_status(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "missing.json"
            with patch.object(github_runner, "LATEST_PATH", missing):
                self.assertEqual(github_runner._latest_snapshot_metrics()["status"], "UNKNOWN")
            missing.write_text("not-json", encoding="utf-8")
            with patch.object(github_runner, "LATEST_PATH", missing):
                self.assertEqual(github_runner._latest_snapshot_metrics()["status"], "INVALID")

    def test_snapshot_metrics_are_counts_only(self):
        with tempfile.TemporaryDirectory() as folder:
            latest = Path(folder) / "latest.json"
            latest.write_text(json.dumps({
                "snapshot_id": "metrics-test",
                "map_records": [{"player_name": "must-not-be-emitted"}],
                "post_match_details": [],
                "series_fixtures": [{}],
                "data_quality": {"tracked_history_maps": 7},
                "series_calibration_model": {
                    "status": "COLLECTING",
                    "numeric_probabilities_allowed": False,
                    "sample_counts": {"total": 19},
                },
            }), encoding="utf-8")
            with patch.object(github_runner, "LATEST_PATH", latest):
                metrics = github_runner._latest_snapshot_metrics()
            self.assertEqual(metrics["map_records"], 1)
            self.assertEqual(metrics["series_fixtures"], 1)
            self.assertEqual(metrics["tracked_history_maps"], 7)
            self.assertEqual(metrics["series_model_samples"], 19)
            self.assertNotIn("must-not-be-emitted", json.dumps(metrics))


class RuntimeStateRoundTripTests(unittest.TestCase):
    def test_backup_encrypt_local_restore_preserves_critical_sqlite_rows(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            db_path = runtime / "dota2.sqlite3"
            fixtures_path = runtime / "fixtures.json"
            latest_path = root / "output" / "latest.json"
            artifact_path = root / "runtime-state.enc"
            fixtures_path.write_text('{"fixtures":[]}', encoding="utf-8")
            latest_path.parent.mkdir(parents=True)
            latest_path.write_text(json.dumps({
                "snapshot_id": "round-trip",
                "captured_at_utc": "2026-12-10T12:00:00Z",
                "map_records": [{}, {}],
                "post_match_details": [{}],
                "series_fixtures": [{}],
                "live_games": [],
                "map_probability_forecasts": [{}],
                "target_teams": [{}],
                "top_150_teams": [{}, {}],
                "historical_top10_teams": [{}],
                "data_quality": {"tracked_history_maps": 2},
                "series_calibration_model": {
                    "status": "COLLECTING",
                    "numeric_probabilities_allowed": False,
                    "sample_counts": {"total": 12},
                },
            }), encoding="utf-8")
            key = Fernet.generate_key()

            with sqlite3.connect(db_path) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)")
                db.execute("CREATE TABLE snapshots (snapshot_id TEXT PRIMARY KEY, captured_at_utc TEXT NOT NULL, file_path TEXT NOT NULL, payload_json TEXT NOT NULL)")
                db.execute("CREATE TABLE map_forecast_observations (map_id TEXT NOT NULL, captured_at_utc TEXT NOT NULL, forecast_json TEXT NOT NULL, PRIMARY KEY(map_id, captured_at_utc))")
                db.execute("INSERT INTO state VALUES ('telegram_update_offset', '812')")
                db.execute("INSERT INTO state VALUES ('scheduler_heartbeat_utc', '2026-12-10T11:00:00Z')")
                db.execute("INSERT INTO sent_events VALUES ('event:roshan:match-1', '2026-12-10T11:01:00Z')")
                db.execute("INSERT INTO snapshots VALUES ('snapshot-1', '2026-12-10T11:02:00Z', 'latest.json', '{\"snapshot_id\":\"snapshot-1\"}')")
                db.execute("INSERT INTO map_forecast_observations VALUES ('map-1', '2026-12-10T11:02:00Z', '{\"probability\":0.61}')")

            patch_values = {
                "STATE_KEY": key.decode("ascii"),
                "STATE_ARTIFACT_PATH": artifact_path,
                "DB_PATH": db_path,
                "RUNTIME_DIR": runtime,
                "FIXTURES_PATH": fixtures_path,
                "LATEST_PATH": latest_path,
                "HISTORY_PATH": runtime / "history.json.gz",
                "CALIBRATION_MODEL_PATH": runtime / "model.json",
                "CALIBRATION_REPORT_PATH": runtime / "report.json",
                "SERIES_PLAYER_HISTORY_PATH": runtime / "series-history.json.gz",
                "SERIES_MODEL_PATH": runtime / "series-model.json",
                "SERIES_REPORT_PATH": runtime / "series-report.json",
            }
            with (
                patch.multiple(github_runner, **patch_values),
                patch("builtins.print") as print_mock,
            ):
                github_runner.save_runtime_state()
                metrics_line = next(
                    call.args[1]
                    for call in print_mock.call_args_list
                    if call.args and call.args[0] == "RUNTIME STATE SAVE METRICS:"
                )
                save_metrics = json.loads(metrics_line)
                self.assertEqual(save_metrics["sqlite_foreign_key_violations"], 0)
                self.assertEqual(save_metrics["latest_snapshot_metrics"]["status"], "OK")
                self.assertEqual(save_metrics["latest_snapshot_metrics"]["snapshot_id"], "round-trip")
                self.assertEqual(save_metrics["latest_snapshot_metrics"]["map_records"], 2)
                self.assertEqual(save_metrics["latest_snapshot_metrics"]["post_match_details"], 1)
                self.assertEqual(save_metrics["latest_snapshot_metrics"]["series_fixtures"], 1)
                self.assertEqual(save_metrics["latest_snapshot_metrics"]["series_model_samples"], 12)
                self.assertEqual(
                    save_metrics["backup_completeness"],
                    "PARTIAL_OPTIONAL_ARTIFACTS_MISSING",
                )
                self.assertEqual(
                    set(save_metrics["optional_members_missing"]),
                    {
                        HISTORY_FILENAME,
                        MODEL_FILENAME,
                        REPORT_FILENAME,
                        github_runner.SERIES_PLAYER_HISTORY_FILENAME,
                        github_runner.SERIES_MODEL_FILENAME,
                        github_runner.SERIES_REPORT_FILENAME,
                    },
                )
                self.assertFalse(db_path.exists())
                github_runner.restore_local_runtime_state_artifact()

            with sqlite3.connect(db_path) as restored:
                self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(restored.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(restored.execute("SELECT value FROM state WHERE key='telegram_update_offset'").fetchone()[0], "812")
                self.assertEqual(restored.execute("SELECT COUNT(*) FROM sent_events").fetchone()[0], 1)
                self.assertEqual(restored.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 1)
                self.assertEqual(restored.execute("SELECT COUNT(*) FROM map_forecast_observations").fetchone()[0], 1)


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



class RuntimeStateSaveTests(unittest.TestCase):
    def test_save_emits_complete_encrypted_checkpoint_and_metrics(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            db_path = runtime / "dota2.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT)")
                db.execute("INSERT INTO state VALUES ('telegram_update_offset', '91')")
            fixtures_path = runtime / "fixtures.json"
            fixtures_path.write_text('{"fixtures":[]}', encoding="utf-8")
            latest_path = root / "output" / "latest.json"
            latest_path.parent.mkdir(parents=True)
            latest_path.write_text('{"snapshot_id":"snapshot-test"}', encoding="utf-8")
            artifact_path = root / "runtime-state.enc"
            key = Fernet.generate_key()

            with patch.multiple(
                github_runner,
                STATE_KEY=key.decode("ascii"),
                STATE_ARTIFACT_PATH=artifact_path,
                DB_PATH=db_path,
                FIXTURES_PATH=fixtures_path,
                LATEST_PATH=latest_path,
                HISTORY_PATH=runtime / "map-history.jsonl",
                CALIBRATION_MODEL_PATH=runtime / "map-model.json",
                CALIBRATION_REPORT_PATH=runtime / "map-report.json",
                SERIES_PLAYER_HISTORY_PATH=runtime / "series-history.jsonl",
                SERIES_MODEL_PATH=runtime / "series-model.json",
                SERIES_REPORT_PATH=runtime / "series-report.json",
            ):
                result = github_runner.save_runtime_state()

            self.assertEqual(result, artifact_path)
            encrypted = artifact_path.read_bytes()
            self.assertTrue(encrypted.startswith(github_runner.RUNTIME_STATE_MAGIC))
            with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                plain = github_runner._decrypt_runtime_state(encrypted)
            with zipfile.ZipFile(io.BytesIO(plain)) as archive:
                self.assertEqual(
                    set(archive.namelist()),
                    {"dota2.sqlite3", "fixtures.json", "latest.json", github_runner.MANIFEST_MEMBER},
                )
                self.assertIn(b"telegram_update_offset", archive.read("dota2.sqlite3"))
            self.assertFalse(db_path.exists())

    def test_runtime_checkpoint_uses_fast_deflate_and_stores_gzip_history(self):
        import gzip
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            db_path = runtime / "dota2.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("INSERT INTO state VALUES ('telegram_update_offset', '91')")
            fixtures_path = runtime / "fixtures.json"
            fixtures_path.write_text('{"fixtures":[]}', encoding="utf-8")
            latest_path = root / "output" / "latest.json"
            latest_path.parent.mkdir(parents=True)
            latest_path.write_text('{"snapshot_id":"snapshot-test"}', encoding="utf-8")
            history_path = runtime / "history.json.gz"
            history_path.write_bytes(gzip.compress(b'{"series":[]}'))
            artifact_path = root / "runtime-state.enc"
            key = Fernet.generate_key()

            with patch.multiple(
                github_runner,
                STATE_KEY=key.decode("ascii"),
                STATE_ARTIFACT_PATH=artifact_path,
                DB_PATH=db_path,
                FIXTURES_PATH=fixtures_path,
                LATEST_PATH=latest_path,
                HISTORY_PATH=history_path,
                CALIBRATION_MODEL_PATH=runtime / "map-model.json",
                CALIBRATION_REPORT_PATH=runtime / "map-report.json",
                SERIES_PLAYER_HISTORY_PATH=runtime / "series-history.jsonl",
                SERIES_MODEL_PATH=runtime / "series-model.json",
                SERIES_REPORT_PATH=runtime / "series-report.json",
            ):
                github_runner.save_runtime_state()

            encrypted = artifact_path.read_bytes()
            self.assertTrue(encrypted.startswith(github_runner.RUNTIME_STATE_MAGIC))
            with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                plain = github_runner._decrypt_runtime_state(encrypted)
            with zipfile.ZipFile(io.BytesIO(plain)) as archive:
                members = {item.filename: item for item in archive.infolist()}
                self.assertEqual(members[HISTORY_FILENAME].compress_type, zipfile.ZIP_STORED)
                self.assertEqual(members["dota2.sqlite3"].compress_type, zipfile.ZIP_DEFLATED)
                self.assertEqual(archive.read(HISTORY_FILENAME), history_path.read_bytes())

    def test_sqlite_integrity_check_and_telegram_state_survive_database_roundtrip(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "state.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)")
                db.execute("INSERT INTO state VALUES ('telegram_update_offset', '91')")
                db.execute("INSERT INTO state VALUES ('telegram_webhook_cleared', 'true')")
                db.execute("INSERT INTO sent_events VALUES ('live:match-123:roshan', '2026-12-10T04:00:00Z')")
                db.execute("INSERT INTO sent_events VALUES ('prematch:series-456', '2026-12-10T04:01:00Z')")
            payload = db_path.read_bytes()
            metrics = github_runner._validate_sqlite_database(payload, "test")
            self.assertEqual(metrics["integrity"], "ok")
            self.assertEqual(metrics["state_rows"], 2)
            self.assertEqual(metrics["sent_event_rows"], 2)

            restored = sqlite3.connect(":memory:")
            try:
                restored.deserialize(payload)
                self.assertEqual(
                    restored.execute("SELECT value FROM state WHERE key='telegram_update_offset'").fetchone()[0],
                    "91",
                )
                self.assertEqual(
                    restored.execute("SELECT COUNT(*) FROM sent_events").fetchone()[0],
                    2,
                )
                self.assertIsNotNone(restored.execute(
                    "SELECT 1 FROM sent_events WHERE event_key='live:match-123:roshan'"
                ).fetchone())
            finally:
                restored.close()

    def test_sqlite_integrity_validator_accepts_checkpointed_wal_payload(self):
        import hashlib
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "wal-state.sqlite3"
            db = sqlite3.connect(db_path)
            try:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)")
                db.commit()
                self.assertEqual(str(db.execute("PRAGMA journal_mode=WAL").fetchone()[0]).lower(), "wal")
                db.execute("INSERT INTO state VALUES ('telegram_update_offset', '123')")
                db.execute("INSERT INTO sent_events VALUES ('event:wal-checkpoint', '2026-12-11T00:00:00Z')")
                db.commit()
                checkpoint = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                self.assertEqual(checkpoint[0], 0)
                self.assertGreaterEqual(checkpoint[2], checkpoint[1])
            finally:
                db.close()

            payload = db_path.read_bytes()
            original_hash = hashlib.sha256(payload).hexdigest()
            metrics = github_runner._validate_sqlite_database(payload, "checkpointed WAL test")
            self.assertEqual(metrics["integrity"], "ok")
            self.assertEqual(metrics["foreign_key_violations"], 0)
            self.assertEqual(metrics["state_rows"], 1)
            self.assertEqual(metrics["sent_event_rows"], 1)
            self.assertTrue(metrics["state_key_presence"]["telegram_update_offset"])
            self.assertEqual(hashlib.sha256(payload).hexdigest(), original_hash)

    def test_restore_skips_corrupt_newest_artifact_and_recovers_previous_checkpoint(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            db_source = root / "source.sqlite3"
            with sqlite3.connect(db_source) as db:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)")
                db.execute("INSERT INTO state VALUES ('telegram_update_offset', '123')")
                db.execute("INSERT INTO sent_events VALUES ('event:already-sent', '2026-12-10T00:00:00Z')")
            inner = io.BytesIO()
            with zipfile.ZipFile(inner, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(db_source, "dota2.sqlite3")
                archive.writestr("fixtures.json", '{"fixtures":[]}')
                archive.writestr("latest.json", '{"snapshot_id":"restored-previous"}')
            key = Fernet.generate_key()
            encrypted = Fernet(key).encrypt(inner.getvalue())

            def outer_artifact(payload):
                out = io.BytesIO()
                with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
                    archive.writestr("data/runtime-state.enc", payload)
                return out.getvalue()

            responses = {
                "https://api.github.com/repos/test/repo/actions/artifacts?per_page=100": json.dumps({
                    "artifacts": [
                        {"id": 200, "name": "dota2-runtime-state", "created_at": "2026-12-10T04:02:00Z"},
                        {"id": 100, "name": "dota2-runtime-state", "created_at": "2026-12-10T04:01:00Z"},
                    ]
                }).encode("utf-8"),
                "https://api.github.com/repos/test/repo/actions/artifacts/200/zip": outer_artifact(b"corrupt-ciphertext"),
                "https://api.github.com/repos/test/repo/actions/artifacts/100/zip": outer_artifact(encrypted),
            }

            def request(url, accept="application/vnd.github+json"):
                return responses[url]

            with patch.multiple(
                github_runner,
                STATE_KEY=key.decode("ascii"),
                REPOSITORY="test/repo",
                RUNTIME_DIR=runtime,
                DB_PATH=runtime / "dota2.sqlite3",
                FIXTURES_PATH=runtime / "fixtures.json",
                LATEST_PATH=runtime / "latest.json",
                HISTORY_PATH=runtime / "history.json.gz",
                CALIBRATION_MODEL_PATH=runtime / "model.json",
                CALIBRATION_REPORT_PATH=runtime / "report.json",
                SERIES_PLAYER_HISTORY_PATH=runtime / "series-history.json.gz",
                SERIES_MODEL_PATH=runtime / "series-model.json",
                SERIES_REPORT_PATH=runtime / "series-report.json",
            ), patch.object(github_runner, "_github_request", side_effect=request), patch.object(
                github_runner, "_restore_historical_calibration_artifact", return_value=False
            ):
                self.assertTrue(github_runner.restore_runtime_state())
                # Simulate a runner crash immediately after restore, before a new
                # checkpoint is saved. The next runner must replay the same
                # checkpoint idempotently without advancing offsets or duplicating events.
                self.assertTrue(github_runner.restore_runtime_state())

            with sqlite3.connect(runtime / "dota2.sqlite3") as restored:
                self.assertEqual(
                    restored.execute("SELECT value FROM state WHERE key='telegram_update_offset'").fetchone()[0],
                    "123",
                )
                self.assertEqual(
                    restored.execute("SELECT COUNT(*) FROM sent_events").fetchone()[0],
                    1,
                )
                self.assertIsNotNone(restored.execute(
                    "SELECT 1 FROM sent_events WHERE event_key='event:already-sent'"
                ).fetchone())
            self.assertIn("restored-previous", (runtime / "latest.json").read_text(encoding="utf-8"))

    def test_sqlite_validation_rejects_foreign_key_violations(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "invalid-fk.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
                db.execute("CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))")
                db.execute("INSERT INTO child(parent_id) VALUES (404)")
            with self.assertRaisesRegex(RuntimeError, "foreign_key_check failed"):
                github_runner._validate_sqlite_database(path.read_bytes(), "invalid FK fixture")

    def test_atomic_restore_rolls_back_when_a_later_member_install_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            destinations = {
                "dota2.sqlite3": root / "runtime" / "dota2.sqlite3",
                "fixtures.json": root / "runtime" / "fixtures.json",
                "latest.json": root / "output" / "latest.json",
            }
            for path in destinations.values():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(("old:" + path.name).encode("utf-8"))
            wal_path = Path(str(destinations["dota2.sqlite3"]) + "-wal")
            shm_path = Path(str(destinations["dota2.sqlite3"]) + "-shm")
            wal_path.write_bytes(b"old-wal")
            shm_path.write_bytes(b"old-shm")
            restored = {
                "dota2.sqlite3": b"new-db",
                "fixtures.json": b"new-fixtures",
                "latest.json": b"new-latest",
            }
            real_replace = github_runner.os.replace
            failed_once = {"value": False}

            def fail_later_member_install(source, target):
                if Path(target) == destinations["latest.json"] and not failed_once["value"]:
                    failed_once["value"] = True
                    raise OSError("simulated replacement failure")
                return real_replace(source, target)

            with patch.object(github_runner.os, "replace", side_effect=fail_later_member_install):
                with self.assertRaisesRegex(OSError, "simulated replacement failure"):
                    github_runner._atomic_restore_files(restored, destinations)

            for path in destinations.values():
                self.assertEqual(path.read_bytes(), ("old:" + path.name).encode("utf-8"))
            self.assertEqual(wal_path.read_bytes(), b"old-wal")
            self.assertEqual(shm_path.read_bytes(), b"old-shm")
            self.assertFalse(list(root.rglob("*.restore.tmp")))
            self.assertFalse(list(root.rglob("*.restore.bak")))

    def test_atomic_restore_removes_stale_sqlite_sidecars_after_success(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "runtime" / "dota2.sqlite3"
            db_path.parent.mkdir(parents=True)
            db_path.write_bytes(b"old-db")
            wal_path = Path(str(db_path) + "-wal")
            shm_path = Path(str(db_path) + "-shm")
            wal_path.write_bytes(b"stale-wal")
            shm_path.write_bytes(b"stale-shm")
            destinations = {
                "dota2.sqlite3": db_path,
                "fixtures.json": root / "runtime" / "fixtures.json",
                "latest.json": root / "output" / "latest.json",
            }
            github_runner._atomic_restore_files(
                {
                    "dota2.sqlite3": b"new-db",
                    "fixtures.json": b"new-fixtures",
                    "latest.json": b"new-latest",
                },
                destinations,
            )
            self.assertEqual(db_path.read_bytes(), b"new-db")
            self.assertFalse(wal_path.exists())
            self.assertFalse(shm_path.exists())

    def test_sqlite_integrity_check_rejects_corrupt_payload(self):
        with self.assertRaisesRegex(RuntimeError, "invalid SQLite database"):
            github_runner._validate_sqlite_database(b"not-a-sqlite-database", "test")

    def test_incomplete_checkpoint_does_not_replace_previous_good_artifact(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            db_path = runtime / "dota2.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT)")
            latest_path = root / "latest.json"
            latest_path.write_text('{"snapshot_id":"snapshot-test"}', encoding="utf-8")
            artifact_path = root / "runtime-state.enc"
            artifact_path.write_bytes(b"previous-good-checkpoint")
            key = Fernet.generate_key()

            with patch.multiple(
                github_runner,
                STATE_KEY=key.decode("ascii"),
                STATE_ARTIFACT_PATH=artifact_path,
                DB_PATH=db_path,
                FIXTURES_PATH=runtime / "missing-fixtures.json",
                LATEST_PATH=latest_path,
                HISTORY_PATH=runtime / "map-history.jsonl",
                CALIBRATION_MODEL_PATH=runtime / "map-model.json",
                CALIBRATION_REPORT_PATH=runtime / "map-report.json",
                SERIES_PLAYER_HISTORY_PATH=runtime / "series-history.jsonl",
                SERIES_MODEL_PATH=runtime / "series-model.json",
                SERIES_REPORT_PATH=runtime / "series-report.json",
            ):
                with self.assertRaisesRegex(RuntimeError, "incomplete checkpoint"):
                    github_runner.save_runtime_state()

            self.assertEqual(artifact_path.read_bytes(), b"previous-good-checkpoint")


    def test_validation_rejects_negative_and_newer_sqlite_schema_versions(self):
        import sqlite3

        for version in (-1, 999):
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute(f"PRAGMA user_version={version}")
            payload = db.serialize()
            db.close()
            with self.subTest(version=version):
                with self.assertRaisesRegex(RuntimeError, "outside the supported range"):
                    github_runner._validate_sqlite_database(
                        payload, f"unsupported schema version {version}"
                    )



    def test_zip_validator_rejects_windows_drive_paths(self):
        for member in ("C:/outside.txt", "C:relative.txt"):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(member, b"payload")
            with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
                with self.subTest(member=member):
                    with self.assertRaisesRegex(RuntimeError, "unsafe ZIP member path"):
                        github_runner._validated_zip_infos(
                            archive, "drive path fixture", allow_directories=False
                        )

    def test_zip_validator_rejects_casefold_and_unicode_collisions(self):
        pairs = (
            ("A.json", "a.JSON"),
            ("caf\u00e9.json", "cafe\u0301.json"),
        )
        for first, second in pairs:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(first, b"one")
                archive.writestr(second, b"two")
            with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
                with self.subTest(first=first, second=second):
                    with self.assertRaisesRegex(RuntimeError, "duplicate or colliding"):
                        github_runner._validated_zip_infos(
                            archive, "collision fixture", allow_directories=False
                        )

    def test_zip_validator_rejects_special_unix_file_types(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            fifo = zipfile.ZipInfo("runtime/fifo")
            fifo.create_system = 3
            fifo.external_attr = (stat.S_IFIFO | 0o600) << 16
            archive.writestr(fifo, b"")
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            with self.assertRaisesRegex(RuntimeError, "non-regular ZIP member"):
                github_runner._validated_zip_infos(
                    archive, "FIFO fixture", allow_directories=False
                )

    def test_zip_validator_rejects_encrypted_member_flag(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("runtime/state.enc", b"ciphertext")
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            info = archive.infolist()[0]
            info.flag_bits |= 0x1
            with patch.object(archive, "infolist", return_value=[info]):
                with self.assertRaisesRegex(RuntimeError, "encrypted ZIP members"):
                    github_runner._validated_zip_infos(
                        archive, "encrypted fixture", allow_directories=False
                    )

if __name__ == "__main__":
    unittest.main()


class RuntimeStateAesGcmRestoreTests(unittest.TestCase):
    def test_aes_gcm_v2_artifact_restores_sqlite_state_end_to_end(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            output = root / "output"
            output.mkdir()
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute(
                "INSERT INTO state VALUES ('telegram_update_offset', '812')"
            )
            db.execute(
                "CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)"
            )
            db.execute(
                "INSERT INTO sent_events VALUES ('already-sent', '2026-12-10T00:00:00Z')"
            )
            database_payload = db.serialize()
            db.close()

            inner = io.BytesIO()
            with zipfile.ZipFile(inner, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("dota2.sqlite3", database_payload)
                archive.writestr("fixtures.json", '{"fixtures":[]}')
                archive.writestr("latest.json", '{"snapshot_id":"aes-v2-restore"}')

            key = Fernet.generate_key()
            artifact = root / "runtime-state.enc"
            with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                encrypted = github_runner._encrypt_runtime_state(inner.getvalue())
                self.assertTrue(encrypted.startswith(github_runner.RUNTIME_STATE_MAGIC))
                artifact.write_bytes(encrypted)

                with patch.multiple(
                    github_runner,
                    STATE_ARTIFACT_PATH=artifact,
                    RUNTIME_DIR=runtime,
                    DB_PATH=runtime / "dota2.sqlite3",
                    FIXTURES_PATH=runtime / "fixtures.json",
                    LATEST_PATH=output / "latest.json",
                    HISTORY_PATH=runtime / "history.json.gz",
                    CALIBRATION_MODEL_PATH=runtime / "map-model.json",
                    CALIBRATION_REPORT_PATH=runtime / "map-report.json",
                    SERIES_PLAYER_HISTORY_PATH=runtime / "series-history.jsonl",
                    SERIES_MODEL_PATH=runtime / "series-model.json",
                    SERIES_REPORT_PATH=runtime / "series-report.json",
                ):
                    self.assertTrue(github_runner.restore_local_runtime_state_artifact())
                    # Replaying the same authenticated checkpoint must remain idempotent.
                    self.assertTrue(github_runner.restore_local_runtime_state_artifact())

                with sqlite3.connect(runtime / "dota2.sqlite3") as restored:
                    self.assertEqual(
                        restored.execute(
                            "SELECT value FROM state WHERE key='telegram_update_offset'"
                        ).fetchone()[0],
                        "812",
                    )
                    self.assertEqual(
                        restored.execute("SELECT COUNT(*) FROM sent_events").fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        restored.execute("PRAGMA integrity_check").fetchone()[0],
                        "ok",
                    )

    def test_aes_gcm_v2_rejects_nonce_and_tag_tampering_and_legacy_fernet_reads(self):
        key = Fernet.generate_key()
        payload = b"runtime-state-authenticated-payload"
        with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
            encrypted = github_runner._encrypt_runtime_state(payload)
            for offset in (
                len(github_runner.RUNTIME_STATE_MAGIC),
                len(github_runner.RUNTIME_STATE_MAGIC) + 12,
                len(encrypted) - 1,
            ):
                tampered = bytearray(encrypted)
                tampered[offset] ^= 0x01
                with self.assertRaises(InvalidTag):
                    github_runner._decrypt_runtime_state(bytes(tampered))
            legacy = Fernet(key).encrypt(payload)
            self.assertEqual(github_runner._decrypt_runtime_state(legacy), payload)

    def test_corrupted_or_unknown_version_header_fails_closed(self):
        key = Fernet.generate_key()
        with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
            encrypted = github_runner._encrypt_runtime_state(b"payload")
            corrupted_header = bytearray(encrypted)
            corrupted_header[0] ^= 0x01
            unknown_version = b"DOTA2TY-RUNTIME-STATE-V3\\x00" + encrypted[len(github_runner.RUNTIME_STATE_MAGIC):]
            for candidate in (bytes(corrupted_header), unknown_version):
                with self.assertRaises(InvalidToken):
                    github_runner._decrypt_runtime_state(candidate)

    def test_aes_gcm_v2_rejects_truncated_header_and_wrong_key(self):
        key = Fernet.generate_key()
        with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
            with self.assertRaisesRegex(RuntimeError, "truncated"):
                github_runner._decrypt_runtime_state(
                    github_runner.RUNTIME_STATE_MAGIC + b"short"
                )
            encrypted = github_runner._encrypt_runtime_state(b"payload")
        other_key = Fernet.generate_key()
        with patch.object(github_runner, "STATE_KEY", other_key.decode("ascii")):
            with self.assertRaises(InvalidTag):
                github_runner._decrypt_runtime_state(encrypted)


class SQLiteCheckpointTableInventoryTests(unittest.TestCase):
    def test_validation_reports_all_user_table_counts_and_safe_state_key_presence(self):
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)")
        db.execute("CREATE TABLE opendota_match_details (match_id TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE provider_request_ledger (request_id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO state VALUES ('telegram_update_offset', '91')")
        db.execute("INSERT INTO state VALUES ('scheduler_last_successful_schedule', '2026-12-10T00:00:00Z')")
        db.execute("INSERT INTO sent_events VALUES ('event-1', '2026-12-10T00:00:00Z')")
        db.execute("INSERT INTO opendota_match_details VALUES ('123')")
        db.execute("INSERT INTO provider_request_ledger VALUES ('request-1')")
        payload = db.serialize()
        db.close()

        metrics = github_runner._validate_sqlite_database(payload, "table inventory fixture")

        self.assertEqual(metrics["integrity"], "ok")
        self.assertEqual(metrics["schema_version"], 0)
        self.assertEqual(metrics["foreign_key_violations"], 0)
        self.assertEqual(metrics["table_counts"]["state"], 2)
        self.assertEqual(metrics["table_counts"]["sent_events"], 1)
        self.assertEqual(metrics["table_counts"]["opendota_match_details"], 1)
        self.assertEqual(metrics["table_counts"]["provider_request_ledger"], 1)
        self.assertEqual(metrics["state_key_count"], 2)
        self.assertTrue(metrics["state_key_presence"]["telegram_update_offset"])
        self.assertTrue(metrics["state_key_presence"]["scheduler_last_success"])


    def test_zip_validator_rejects_unix_symlink_member(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            link = zipfile.ZipInfo("runtime/link")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, "target.txt")

        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            with self.assertRaisesRegex(RuntimeError, "non-regular ZIP member"):
                github_runner._validated_zip_infos(
                    archive, "symlink fixture", allow_directories=False
                )

    def test_zip_validator_rejects_traversal_and_backslash_paths(self):
        for member in ("../outside.txt", "safe/../../outside.txt", "safe\\\\outside.txt"):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(member, b"payload")
            with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
                with self.subTest(member=member):
                    with self.assertRaisesRegex(RuntimeError, "unsafe ZIP member path"):
                        github_runner._validated_zip_infos(
                            archive, "path fixture", allow_directories=False
                        )

    def test_zip_validator_rejects_directory_entries_in_inner_checkpoint(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("historical/", b"")
            archive.writestr("latest.json", b"{}")
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            with self.assertRaisesRegex(RuntimeError, "directory entries are not allowed"):
                github_runner._validated_zip_infos(
                    archive, "inner fixture", allow_directories=False
                )

    def test_zip_validator_accepts_regular_files_and_outer_directories(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("artifact/", b"")
            archive.writestr("artifact/runtime-state.enc", b"ciphertext")
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            infos = github_runner._validated_zip_infos(
                archive, "outer fixture", allow_directories=True
            )
            self.assertEqual(len(infos), 2)
            self.assertEqual(
                [info.filename for info in infos if not info.is_dir()],
                ["artifact/runtime-state.enc"],
            )
