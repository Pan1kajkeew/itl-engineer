from __future__ import annotations

import json
import unittest
from urllib.parse import parse_qs, urlparse

from dota2.runtime_artifact_cleanup import (
    ARTIFACT_NAME,
    cleanup_runtime_artifacts,
)


class _Response:
    def __init__(self, payload=b"", status=200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self.payload


class RuntimeArtifactCleanupTests(unittest.TestCase):
    def test_keeps_newest_five_and_deletes_only_older_dota_runtime_artifacts(self):
        artifacts = [
            {
                "id": index,
                "name": ARTIFACT_NAME,
                "expired": False,
                "created_at": f"2026-12-09T06:{index:02d}:00Z",
            }
            for index in range(1, 8)
        ]
        artifacts.append({
            "id": 99,
            "name": "unrelated-ci-artifact",
            "expired": False,
            "created_at": "2026-12-09T00:00:00Z",
        })
        calls = []

        def opener(request, timeout):
            calls.append((request, timeout))
            if request.method == "GET":
                return _Response(
                    json.dumps({"total_count": len(artifacts), "artifacts": artifacts}).encode()
                )
            deleted_id = int(request.full_url.rsplit("/", 1)[-1])
            artifacts[:] = [row for row in artifacts if row.get("id") != deleted_id]
            return _Response(b"", status=204)

        report = cleanup_runtime_artifacts(
            environ={
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
            },
            opener=opener,
            sleep_fn=lambda _: None,
        )

        self.assertEqual(report["status"], "OK")
        self.assertEqual(report["found"], 7)
        self.assertEqual(report["kept"], 5)
        self.assertEqual(report["kept_ids"], ["7", "6", "5", "4", "3"])
        self.assertEqual(report["deleted"], ["2", "1"])
        self.assertEqual(report["verified_count"], 5)
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0][0].method, "GET")
        self.assertEqual(
            parse_qs(urlparse(calls[0][0].full_url).query)["name"],
            [ARTIFACT_NAME],
        )
        self.assertTrue(calls[1][0].full_url.endswith("/actions/artifacts/2"))
        self.assertTrue(calls[2][0].full_url.endswith("/actions/artifacts/1"))
        self.assertEqual(calls[3][0].method, "GET")
        self.assertTrue(all(call[1] == 15 for call in calls))

    def test_waits_for_current_run_artifact_to_appear_before_rotating(self):
        artifacts = [
            {
                "id": index,
                "name": ARTIFACT_NAME,
                "expired": False,
                "created_at": f"2026-12-09T06:0{index}:00Z",
            }
            for index in range(1, 6)
        ]
        current = {
            "id": 6,
            "name": ARTIFACT_NAME,
            "expired": False,
            "created_at": "2026-12-09T06:06:00Z",
            "workflow_run": {"id": 12345},
        }
        get_calls = 0
        deleted = []
        sleeps = []

        def opener(request, timeout):
            nonlocal get_calls
            if request.method == "GET":
                get_calls += 1
                visible = artifacts + ([current] if get_calls >= 3 else [])
                return _Response(json.dumps({"artifacts": visible}).encode())
            artifact_id = int(request.full_url.rsplit("/", 1)[-1])
            deleted.append(artifact_id)
            artifacts[:] = [row for row in artifacts if row["id"] != artifact_id]
            return _Response(b"", status=204)

        report = cleanup_runtime_artifacts(
            environ={
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_RUN_ID": "12345",
                "DOTA2_RUNTIME_ARTIFACT_VISIBILITY_ATTEMPTS": "5",
                "DOTA2_RUNTIME_ARTIFACT_VISIBILITY_RETRY_SECONDS": "2",
            },
            opener=opener,
            sleep_fn=sleeps.append,
        )

        self.assertEqual(get_calls, 4)
        self.assertEqual(sleeps[:2], [2, 2])
        self.assertEqual(deleted, [1])
        self.assertEqual(report["status"], "OK")
        self.assertEqual(report["found"], 6)
        self.assertEqual(report["verified_count"], 5)
        self.assertIn("6", report["kept_ids"])

    def test_skips_rotation_if_current_run_artifact_never_becomes_visible(self):
        artifacts = [{
            "id": index,
            "name": ARTIFACT_NAME,
            "expired": False,
            "created_at": f"2026-12-09T06:0{index}:00Z",
        } for index in range(1, 6)]
        calls = []

        def opener(request, timeout):
            calls.append(request)
            return _Response(json.dumps({"artifacts": artifacts}).encode())

        report = cleanup_runtime_artifacts(
            environ={
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_RUN_ID": "999",
                "DOTA2_RUNTIME_ARTIFACT_VISIBILITY_ATTEMPTS": "3",
                "DOTA2_RUNTIME_ARTIFACT_VISIBILITY_RETRY_SECONDS": "1",
            },
            opener=opener,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(report["status"], "UNVERIFIED_CURRENT_RUN_ARTIFACT")
        self.assertEqual(report["deleted"], [])
        self.assertEqual(len(calls), 3)

    def test_does_not_delete_when_five_or_fewer_runtime_artifacts_exist(self):
        artifacts = [{
            "id": index,
            "name": ARTIFACT_NAME,
            "expired": False,
            "created_at": f"2026-12-09T06:0{index}:00Z",
        } for index in range(1, 6)]
        calls = []

        def opener(request, timeout):
            calls.append(request)
            return _Response(json.dumps({"artifacts": artifacts}).encode())

        report = cleanup_runtime_artifacts(
            environ={
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
            },
            opener=opener,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(report["kept"], 5)
        self.assertEqual(report["deleted"], [])
        self.assertEqual(len(calls), 1)

    def test_excludes_expired_runtime_artifacts_from_retention_window(self):
        artifacts = [
            {
                "id": 1,
                "name": ARTIFACT_NAME,
                "expired": True,
                "created_at": "2026-12-09T06:10:00Z",
            },
            {
                "id": 2,
                "name": ARTIFACT_NAME,
                "expired": False,
                "created_at": "2026-12-09T06:09:00Z",
            },
        ]

        def opener(request, timeout):
            return _Response(json.dumps({"artifacts": artifacts}).encode())

        report = cleanup_runtime_artifacts(
            environ={
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
            },
            opener=opener,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(report["found"], 1)
        self.assertEqual(report["kept_ids"], ["2"])

    def test_cleanup_api_failure_fails_open_without_raising(self):
        def broken_opener(*_args, **_kwargs):
            raise OSError("GitHub API unavailable")

        report = cleanup_runtime_artifacts(
            environ={
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
            },
            opener=broken_opener,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(report["status"], "FAILED_OPEN")
        self.assertEqual(report["deleted"], [])

    def test_missing_token_skips_cleanup_without_raising(self):
        report = cleanup_runtime_artifacts(
            environ={"GITHUB_REPOSITORY": "owner/repo"}
        )
        self.assertEqual(report["status"], "SKIPPED_NO_TOKEN")

    def test_invalid_repository_never_deletes_artifacts(self):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            return _Response(b"{}")

        report = cleanup_runtime_artifacts(
            environ={
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo/extra",
            },
            opener=opener,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(report["status"], "FAILED_OPEN")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
