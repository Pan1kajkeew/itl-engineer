from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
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



class RuntimeStateEncryptionTests(unittest.TestCase):
    def test_compact_aes_gcm_v2_roundtrip_and_legacy_fernet_compatibility(self):
        key = Fernet.generate_key()
        payload = b"runtime-state-payload" * 50000
        with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
            compact = github_runner._encrypt_runtime_state(payload)
            legacy = Fernet(key).encrypt(payload)
            self.assertTrue(compact.startswith(github_runner.RUNTIME_STATE_MAGIC))
            self.assertEqual(github_runner._decrypt_runtime_state(compact), payload)
            self.assertEqual(github_runner._decrypt_runtime_state(legacy), payload)
            self.assertLess(len(compact), len(legacy))

    def test_compact_aes_gcm_v2_rejects_tampering(self):
        key = Fernet.generate_key()
        with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
            encrypted = bytearray(github_runner._encrypt_runtime_state(b"private-state"))
            encrypted[-1] ^= 1
            with self.assertRaises(Exception):
                github_runner._decrypt_runtime_state(bytes(encrypted))


class SQLiteCheckpointValidationTests(unittest.TestCase):
    def test_validate_reports_table_counts_and_state_key_presence(self):
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("CREATE TABLE sent_events (event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL)")
        db.execute("CREATE TABLE opendota_match_details (match_id TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE provider_request_ledger (request_id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO state VALUES ('telegram_update_offset', '91')")
        db.execute("INSERT INTO sent_events VALUES ('event-1', '2026-12-10T00:00:00Z')")
        db.execute("INSERT INTO opendota_match_details VALUES ('123')")
        db.execute("INSERT INTO provider_request_ledger VALUES ('request-1')")
        payload = db.serialize()
        db.close()

        metrics = github_runner._validate_sqlite_database(payload, "test checkpoint")

        self.assertEqual(metrics["integrity"], "ok")
        self.assertEqual(metrics["table_counts"]["state"], 1)
        self.assertEqual(metrics["table_counts"]["sent_events"], 1)
        self.assertEqual(metrics["table_counts"]["opendota_match_details"], 1)
        self.assertEqual(metrics["table_counts"]["provider_request_ledger"], 1)
        self.assertTrue(metrics["state_key_presence"]["telegram_update_offset"])
        self.assertEqual(metrics["foreign_key_violations"], 0)

    def test_validate_rejects_foreign_key_violations(self):
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        db.execute("CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))")
        db.execute("INSERT INTO child VALUES (99)")
        payload = db.serialize()
        db.close()

        with self.assertRaisesRegex(RuntimeError, "foreign_key_check failed"):
            github_runner._validate_sqlite_database(payload, "corrupt checkpoint")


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
            latest_path.write_text(json.dumps({
                "snapshot_id": "snapshot-test",
                "map_records": [{}, {}],
                "post_match_details": [{}],
                "series_fixtures": [{}, {}, {}],
                "map_probability_forecasts": [{}],
                "target_teams": [{}, {}],
                "top_150_teams": [{}],
                "historical_top10_teams": [{}],
                "data_quality": {"tracked_history_maps": 2},
                "series_calibration_model": {
                    "status": "COLLECTING",
                    "numeric_probabilities_allowed": False,
                    "sample_counts": {"total": 12},
                },
            }), encoding="utf-8")
            artifact_path = root / "runtime-state.enc"
            key = Fernet.generate_key()
            output = io.StringIO()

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
                with redirect_stdout(output):
                    result = github_runner.save_runtime_state()

            metrics_line = next(
                line for line in output.getvalue().splitlines()
                if line.startswith("RUNTIME STATE SAVE METRICS:")
            )
            metrics = json.loads(metrics_line.split(":", 1)[1].strip())
            self.assertEqual(metrics["sqlite_integrity"], "ok")
            self.assertEqual(metrics["sqlite_table_counts"]["state"], 1)
            self.assertTrue(metrics["sqlite_state_key_presence"]["telegram_update_offset"])
            self.assertEqual(metrics["sqlite_foreign_key_violations"], 0)
            self.assertEqual(metrics["latest_snapshot_metrics"]["snapshot_id"], "snapshot-test")
            self.assertEqual(metrics["latest_snapshot_metrics"]["map_records"], 2)
            self.assertEqual(metrics["latest_snapshot_metrics"]["post_match_details"], 1)
            self.assertEqual(metrics["latest_snapshot_metrics"]["series_fixtures"], 3)
            self.assertEqual(metrics["latest_snapshot_metrics"]["series_model_samples"], 12)
            self.assertEqual(result, artifact_path)
            encrypted = artifact_path.read_bytes()
            with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                plain = github_runner._decrypt_runtime_state(encrypted)
            with zipfile.ZipFile(io.BytesIO(plain)) as archive:
                self.assertEqual(
                    set(archive.namelist()),
                    {"dota2.sqlite3", "fixtures.json", "latest.json"},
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
            history_path.write_bytes(gzip.compress(b'{"series":[]}' * 100))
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

            with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                plain = github_runner._decrypt_runtime_state(artifact_path.read_bytes())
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


    def test_restore_runtime_state_accepts_new_aes_gcm_v2_artifact(self):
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
                db.execute("INSERT INTO sent_events VALUES ('event:v2', '2026-12-10T00:00:00Z')")
            inner = io.BytesIO()
            with zipfile.ZipFile(inner, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(db_source, "dota2.sqlite3")
                archive.writestr("fixtures.json", '{"fixtures":[]}')
                archive.writestr("latest.json", '{"snapshot_id":"restored-v2"}')
            key = Fernet.generate_key()
            with patch.object(github_runner, "STATE_KEY", key.decode("ascii")):
                encrypted = github_runner._encrypt_runtime_state(inner.getvalue())

            def outer_artifact(payload):
                out = io.BytesIO()
                with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
                    archive.writestr("data/runtime-state.enc", payload)
                return out.getvalue()

            responses = {
                "https://api.github.com/repos/test/repo/actions/artifacts?per_page=100": json.dumps({
                    "artifacts": [{
                        "id": 321,
                        "name": "dota2-runtime-state",
                        "created_at": "2026-12-10T11:00:00Z",
                    }]
                }).encode("utf-8"),
                "https://api.github.com/repos/test/repo/actions/artifacts/321/zip": outer_artifact(encrypted),
            }

            def request(url, accept="application/vnd.github+json"):
                return responses[url]

            with patch.multiple(
                github_runner,
                STATE_KEY=key.decode("ascii"),
                GITHUB_TOKEN="test-token",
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

            with sqlite3.connect(runtime / "dota2.sqlite3") as restored:
                self.assertEqual(
                    restored.execute("SELECT value FROM state WHERE key='telegram_update_offset'").fetchone()[0],
                    "123",
                )
                self.assertEqual(restored.execute("SELECT COUNT(*) FROM sent_events").fetchone()[0], 1)
            self.assertIn("restored-v2", (runtime / "latest.json").read_text(encoding="utf-8"))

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


if __name__ == "__main__":
    unittest.main()
