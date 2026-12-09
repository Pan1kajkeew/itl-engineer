from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request


ARTIFACT_NAME = "dota2-runtime-state"
DEFAULT_KEEP_COUNT = 5
DEFAULT_PAGE_SIZE = 100
MAX_PAGES = 20
DEFAULT_API_TIMEOUT_SECONDS = 15
DEFAULT_VISIBILITY_ATTEMPTS = 5
DEFAULT_VISIBILITY_RETRY_SECONDS = 2
DEFAULT_VERIFICATION_ATTEMPTS = 3


def _positive_int(value, default, minimum=1, maximum=100):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return min(maximum, max(minimum, parsed))


def _repository_path(value):
    parts = str(value or "").strip().split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError("GITHUB_REPOSITORY must be owner/repository")
    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
    if any(any(char not in allowed for char in part) for part in parts):
        raise ValueError("GITHUB_REPOSITORY contains invalid characters")
    return "/".join(urllib.parse.quote(part, safe="") for part in parts)


def _request(url, token, opener, method="GET", timeout=DEFAULT_API_TIMEOUT_SECONDS):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "Dota2ty-Runtime-Artifact-Rotation",
        },
        method=method,
    )
    fetch = opener or urllib.request.urlopen
    with fetch(request, timeout=timeout) as response:
        raw = response.read()
        status = getattr(response, "status", None)
    if status is not None and status not in (200, 201, 202, 204):
        raise RuntimeError(f"GitHub Actions artifact API returned HTTP {status}")
    if not raw:
        return {}
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("GitHub Actions artifact API returned a non-object response")
    return payload


def _list_candidates(repository, token, opener, timeout):
    """Read the complete active artifact set; never rotate a truncated listing."""
    artifacts = []
    page = 1
    while page <= MAX_PAGES:
        url = (
            f"https://api.github.com/repos/{repository}/actions/artifacts?"
            + urllib.parse.urlencode({
                "name": ARTIFACT_NAME,
                "per_page": DEFAULT_PAGE_SIZE,
                "page": page,
            })
        )
        payload = _request(url, token, opener, timeout=timeout)
        rows = payload.get("artifacts")
        if not isinstance(rows, list):
            raise ValueError("GitHub Actions API returned an invalid artifacts list")
        artifacts.extend(row for row in rows if isinstance(row, dict))
        if len(rows) < DEFAULT_PAGE_SIZE:
            break
        page += 1
    else:
        raise RuntimeError("artifact list exceeded safe pagination limit")

    candidates = [
        row for row in artifacts
        if row.get("name") == ARTIFACT_NAME
        and not row.get("expired")
        and row.get("id") is not None
    ]
    candidates.sort(
        key=lambda row: str(row.get("created_at") or ""),
        reverse=True,
    )
    return candidates


def _current_run_artifact_visible(candidates, run_id):
    if not run_id:
        return True
    expected = str(run_id)
    for artifact in candidates:
        workflow_run = artifact.get("workflow_run")
        if isinstance(workflow_run, dict) and str(workflow_run.get("id") or "") == expected:
            return True
    return False


def _delete_artifact(repository, token, opener, timeout, artifact_id):
    try:
        _request(
            f"https://api.github.com/repos/{repository}/actions/artifacts/"
            f"{urllib.parse.quote(str(artifact_id), safe='')}",
            token,
            opener,
            method="DELETE",
            timeout=timeout,
        )
        return True, None
    except Exception as exc:
        # A concurrent/previous cleanup may already have removed this artifact.
        if getattr(exc, "code", None) == 404:
            return True, None
        return False, type(exc).__name__


def cleanup_runtime_artifacts(environ=None, opener=None, keep_count=None, sleep_fn=None):
    """Keep the newest recovery window and verify it after GitHub's eventual indexing.

    GitHub can accept an upload before the artifact appears in the list-artifacts API.
    Wait for this run's artifact to become visible before calculating the retention
    window; otherwise every cycle can observe only the previous five artifacts and
    leave the newly uploaded sixth artifact in place.
    """
    env = os.environ if environ is None else environ
    token = str(env.get("GITHUB_TOKEN") or "").strip()
    if not token:
        result = {
            "status": "SKIPPED_NO_TOKEN",
            "artifact_name": ARTIFACT_NAME,
            "kept": 0,
            "deleted": [],
            "errors": [],
        }
        print("DOTA2 RUNTIME ARTIFACT CLEANUP:", json.dumps(result))
        return result

    try:
        repository = _repository_path(env.get("GITHUB_REPOSITORY"))
        retention = (
            _positive_int(keep_count, DEFAULT_KEEP_COUNT)
            if keep_count is not None
            else _positive_int(env.get("DOTA2_RUNTIME_ARTIFACT_KEEP_COUNT"), DEFAULT_KEEP_COUNT)
        )
        timeout = _positive_int(
            env.get("DOTA2_SCHEDULER_API_TIMEOUT_SECONDS"),
            DEFAULT_API_TIMEOUT_SECONDS,
            minimum=3,
            maximum=30,
        )
        current_run_id = str(env.get("GITHUB_RUN_ID") or "").strip()
        visibility_attempts = _positive_int(
            env.get("DOTA2_RUNTIME_ARTIFACT_VISIBILITY_ATTEMPTS"),
            DEFAULT_VISIBILITY_ATTEMPTS,
            minimum=1,
            maximum=10,
        )
        visibility_delay = _positive_int(
            env.get("DOTA2_RUNTIME_ARTIFACT_VISIBILITY_RETRY_SECONDS"),
            DEFAULT_VISIBILITY_RETRY_SECONDS,
            minimum=1,
            maximum=10,
        )
        verification_attempts = _positive_int(
            env.get("DOTA2_RUNTIME_ARTIFACT_VERIFICATION_ATTEMPTS"),
            DEFAULT_VERIFICATION_ATTEMPTS,
            minimum=1,
            maximum=5,
        )
        sleep = sleep_fn or time.sleep

        candidates = []
        visible = False
        for attempt in range(visibility_attempts):
            candidates = _list_candidates(repository, token, opener, timeout)
            if _current_run_artifact_visible(candidates, current_run_id):
                visible = True
                break
            if attempt + 1 < visibility_attempts:
                sleep(visibility_delay)

        if not visible:
            result = {
                "status": "UNVERIFIED_CURRENT_RUN_ARTIFACT",
                "artifact_name": ARTIFACT_NAME,
                "keep_count": retention,
                "current_run_id": current_run_id or None,
                "visibility_attempts": visibility_attempts,
                "found": len(candidates),
                "kept": len(candidates),
                "deleted": [],
                "errors": ["current run artifact did not become visible in list-artifacts API"],
            }
            print("::warning::Dota2ty runtime artifact is not yet visible; rotation skipped safely")
            print("DOTA2 RUNTIME ARTIFACT CLEANUP:", json.dumps(result))
            return result

        deleted = []
        errors = []
        # The list can also be briefly stale after DELETE. Re-list and retry only
        # while more than the configured number of active runtime artifacts remain.
        verified_count = len(candidates)
        verified_ids = [str(row["id"]) for row in candidates]
        for attempt in range(verification_attempts):
            remove = candidates[retention:]
            if not remove:
                verified_count = len(candidates)
                verified_ids = [str(row["id"]) for row in candidates]
                break

            for artifact in remove:
                artifact_id = str(artifact["id"])
                if artifact_id in deleted:
                    continue
                ok, error_type = _delete_artifact(
                    repository, token, opener, timeout, artifact_id
                )
                if ok:
                    deleted.append(artifact_id)
                else:
                    errors.append({
                        "artifact_id": artifact_id,
                        "error_type": error_type,
                    })
                    print(
                        "::warning::Could not delete old Dota2ty runtime artifact "
                        + artifact_id
                        + ": "
                        + str(error_type)
                    )

            if attempt + 1 < verification_attempts:
                sleep(1)
                candidates = _list_candidates(repository, token, opener, timeout)
                verified_count = len(candidates)
                verified_ids = [str(row["id"]) for row in candidates]
                if verified_count <= retention:
                    break
            else:
                verified_count = len(candidates)
                verified_ids = [str(row["id"]) for row in candidates]

        verified = verified_count <= retention
        result = {
            "status": "OK" if verified and not errors else (
                "PARTIAL" if verified else "UNVERIFIED_RETENTION"
            ),
            "artifact_name": ARTIFACT_NAME,
            "keep_count": retention,
            "found": len(candidates) if verified_count == len(candidates) else verified_count,
            "kept": min(retention, verified_count),
            "kept_ids": verified_ids[:retention],
            "deleted": deleted,
            "verified_count": verified_count,
            "verification_attempts": verification_attempts,
            "errors": errors,
        }
        if not verified:
            result["errors"].append(
                f"retention verification still sees {verified_count} active artifacts"
            )
            print("::warning::Dota2ty runtime artifact retention could not be verified")
        print("DOTA2 RUNTIME ARTIFACT CLEANUP:", json.dumps(result))
        return result
    except Exception as exc:
        # Cleanup is protective housekeeping, never a critical collector gate.
        result = {
            "status": "FAILED_OPEN",
            "artifact_name": ARTIFACT_NAME,
            "kept": 0,
            "deleted": [],
            "errors": [{"error_type": type(exc).__name__}],
        }
        print("::warning::Dota2ty runtime artifact cleanup unavailable: " + type(exc).__name__)
        print("DOTA2 RUNTIME ARTIFACT CLEANUP:", json.dumps(result))
        return result


def main():
    cleanup_runtime_artifacts()


if __name__ == "__main__":
    main()
