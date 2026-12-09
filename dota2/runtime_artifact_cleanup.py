from __future__ import annotations

import json
from datetime import datetime, timezone
import os
import urllib.parse
import urllib.request


ARTIFACT_NAME = "dota2-runtime-state"
DEFAULT_KEEP_COUNT = 5
DEFAULT_PAGE_SIZE = 100
MAX_PAGES = 20
DEFAULT_API_TIMEOUT_SECONDS = 15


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


def cleanup_runtime_artifacts(environ=None, opener=None, keep_count=None):
    """Keep the newest complete recovery window; delete only older Dota2ty state artifacts.

    This is deliberately fail-open: a cleanup outage must never stop the collector
    successor chain. The newly uploaded artifact is always retained because it is
    among the newest candidates when this step runs after upload.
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
            # Never delete artifacts if the listing is truncated by our safety cap:
            # an unknown older/newer artifact ordering is not safe for rotation.
            result = {
                "status": "SKIPPED_PAGINATION_LIMIT",
                "artifact_name": ARTIFACT_NAME,
                "kept": 0,
                "deleted": [],
                "errors": ["artifact list exceeded safe pagination limit"],
            }
            print("::warning::Dota2ty runtime artifact cleanup skipped: pagination limit")
            print("DOTA2 RUNTIME ARTIFACT CLEANUP:", json.dumps(result))
            return result

        candidates = [
            row for row in artifacts
            if row.get("name") == ARTIFACT_NAME
            and not row.get("expired")
            and row.get("id") is not None
        ]

        # upload-artifact exposes the exact ID before the Actions artifacts list
        # endpoint is guaranteed to include the new artifact. Pin that ID into
        # the candidate set so an eventually-consistent listing cannot make the
        # previous five artifacts survive alongside the new sixth artifact.
        uploaded_artifact_id = str(env.get("DOTA2_RUNTIME_ARTIFACT_ID") or "").strip()
        if uploaded_artifact_id and not uploaded_artifact_id.isdigit():
            raise ValueError("DOTA2_RUNTIME_ARTIFACT_ID must be a positive numeric artifact ID")
        uploaded_artifact_added = False
        if uploaded_artifact_id:
            uploaded_candidate = next(
                (row for row in candidates if str(row.get("id")) == uploaded_artifact_id),
                None,
            )
            if uploaded_candidate is None:
                candidates.append({
                    "id": uploaded_artifact_id,
                    "name": ARTIFACT_NAME,
                    "expired": False,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                })
                uploaded_artifact_added = True

        candidates.sort(
            key=lambda row: (
                bool(uploaded_artifact_id and str(row.get("id")) == uploaded_artifact_id),
                str(row.get("created_at") or ""),
            ),
            reverse=True,
        )
        keep = candidates[:retention]
        remove = candidates[retention:]
        deleted = []
        errors = []

        for artifact in remove:
            artifact_id = str(artifact["id"])
            try:
                _request(
                    f"https://api.github.com/repos/{repository}/actions/artifacts/{urllib.parse.quote(artifact_id, safe='')}",
                    token,
                    opener,
                    method="DELETE",
                    timeout=timeout,
                )
                deleted.append(artifact_id)
            except Exception as exc:
                errors.append({
                    "artifact_id": artifact_id,
                    "error_type": type(exc).__name__,
                })
                print(
                    "::warning::Could not delete old Dota2ty runtime artifact "
                    + artifact_id
                    + ": "
                    + type(exc).__name__
                )

        result = {
            "status": "OK" if not errors else "PARTIAL",
            "artifact_name": ARTIFACT_NAME,
            "keep_count": retention,
            "found": len(candidates),
            "uploaded_artifact_id": uploaded_artifact_id or None,
            "uploaded_artifact_added_from_upload_output": uploaded_artifact_added,
            "kept": len(keep),
            "kept_ids": [str(row["id"]) for row in keep],
            "deleted": deleted,
            "errors": errors,
        }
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
