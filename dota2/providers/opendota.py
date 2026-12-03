from __future__ import annotations

import os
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
