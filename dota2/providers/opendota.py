from __future__ import annotations

import os
import time
import urllib.parse

from .http import get_json


BASE = "https://api.opendota.com/api"


def _url(path: str, params: dict | None = None) -> str:
    query = dict(params or {})
    key = os.getenv("OPENDOTA_API_KEY", "").strip()
    if key:
        query["api_key"] = key
    return BASE + path + (("?" + urllib.parse.urlencode(query)) if query else "")


def fetch_pro_matches(limit: int = 1000) -> dict:
    payload, meta = get_json(_url("/proMatches", {"limit": min(max(limit, 1), 1000)}))
    if not isinstance(payload, list):
        return {"source": "OpenDotaProMatches", "status": meta["status"], "matches": [], "meta": meta}
    return {"source": "OpenDotaProMatches", "status": "OK", "matches": payload, "meta": meta}


def fetch_live() -> dict:
    payload, meta = get_json(_url("/live"))
    if not isinstance(payload, list):
        return {"source": "OpenDotaLive", "status": meta["status"], "matches": [], "meta": meta}
    return {"source": "OpenDotaLive", "status": "OK", "matches": payload, "meta": meta}


def fetch_match_details(match_id) -> dict:
    payload, meta = get_json(_url(f"/matches/{int(match_id)}"))
    if not isinstance(payload, dict):
        return {"source": "OpenDotaMatchDetails", "status": meta["status"], "match": None, "meta": meta}
    return {"source": "OpenDotaMatchDetails", "status": "OK", "match": payload, "meta": meta}


def fetch_recent_target_details(matches, limit=3, pause_seconds=1.1):
    selected = sorted(
        [x for x in matches if x.get("match_id") is not None],
        key=lambda x: x.get("start_time") or 0,
        reverse=True,
    )[:max(0, min(int(limit), 5))]
    results = []
    for index, row in enumerate(selected):
        if index:
            time.sleep(max(0.0, pause_seconds))
        results.append(fetch_match_details(row["match_id"]))
    return results
