from __future__ import annotations

import os
import urllib.parse
import urllib.request
import json
from datetime import datetime, timezone


BASE = "https://api.pandascore.co/dota2/matches"


def _fetch(path: str, per_page: int = 100) -> dict:
    token = os.getenv("PANDASCORE_TOKEN", "").strip()
    if not token:
        return {
            "source": "PandaScore",
            "status": "SKIPPED_NO_TOKEN",
            "matches": [],
            "meta": {"fetched_at_utc": datetime.now(timezone.utc).isoformat()},
        }
    query = urllib.parse.urlencode({"per_page": min(max(int(per_page), 1), 100), "sort": "begin_at"})
    request = urllib.request.Request(
        f"{BASE}/{path}?{query}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    fetched = datetime.now(timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            payload = json.loads(response.read().decode("utf-8"))
            meta = {
                "http_status": response.status,
                "fetched_at_utc": fetched,
                "status": "OK",
            }
        if not isinstance(payload, list):
            raise ValueError("Unexpected PandaScore response shape")
        return {"source": "PandaScore", "status": "OK", "matches": payload, "meta": meta}
    except Exception as exc:
        return {
            "source": "PandaScore",
            "status": "ERROR",
            "matches": [],
            "meta": {
                "fetched_at_utc": fetched,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            },
        }


def fetch_upcoming_matches(per_page: int = 100) -> dict:
    return _fetch("upcoming", per_page)


def fetch_running_matches(per_page: int = 100) -> dict:
    return _fetch("running", per_page)
