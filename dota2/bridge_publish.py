from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request


API_ROOT = "https://api.github.com"


def _github_request(method, url, token, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Dota2ty-Render-Worker",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def publish_snapshot(snapshot):
    """Publish only the public evidence snapshot; never publish secrets or runtime DB state."""
    token = os.getenv("GITHUB_TOKEN", "").strip()
    repository = os.getenv("GITHUB_REPOSITORY", "Pan1kajkeew/itl-engineer").strip()
    branch = os.getenv("DOTA2_BRIDGE_BRANCH", "chatgpt-bridge-inbox").strip()
    if not token:
        return {"status": "SKIPPED", "reason": "GITHUB_TOKEN_NOT_CONFIGURED"}
    if not isinstance(snapshot, dict) or not snapshot.get("snapshot_id"):
        return {"status": "ERROR", "reason": "INVALID_SNAPSHOT"}

    path = "bridge/latest.json"
    endpoint = f"{API_ROOT}/repos/{repository}/contents/{path}"
    encoded = base64.b64encode(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    for attempt in range(2):
        sha = None
        try:
            current = _github_request(
                "GET", f"{endpoint}?ref={branch}", token
            )
            sha = current.get("sha")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                return {"status": "ERROR", "reason": f"GITHUB_READ_HTTP_{exc.code}"}
        payload = {
            "message": f"data(dota2): publish Render snapshot {snapshot['snapshot_id']}",
            "content": encoded,
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        try:
            result = _github_request("PUT", endpoint, token, payload)
            return {
                "status": "PUBLISHED",
                "branch": branch,
                "path": path,
                "snapshot_id": snapshot["snapshot_id"],
                "commit_sha": (result.get("commit") or {}).get("sha"),
            }
        except urllib.error.HTTPError as exc:
            if exc.code in {409, 422} and attempt == 0:
                continue
            return {"status": "ERROR", "reason": f"GITHUB_WRITE_HTTP_{exc.code}"}
        except (OSError, ValueError, urllib.error.URLError) as exc:
            return {"status": "ERROR", "reason": type(exc).__name__}
    return {"status": "ERROR", "reason": "GITHUB_WRITE_CONFLICT"}
