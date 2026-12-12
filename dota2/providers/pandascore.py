from __future__ import annotations

import os
import urllib.parse
import urllib.request
import json
from datetime import datetime, timezone

from ..collector_deadline import current_deadline, emit_collector_event
from .http import read_response_body


BASE = "https://api.pandascore.co/dota2/matches"


def _fetch_page(path: str, page: int, per_page: int, token: str):
    query = urllib.parse.urlencode({
        "page": page,
        "per_page": min(max(int(per_page), 1), 100),
        "sort": "begin_at",
    })
    request = urllib.request.Request(
        f"{BASE}/{path}?{query}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    deadline = current_deadline()
    if deadline is not None and deadline.remaining <= 0:
        raise TimeoutError("Collector execution deadline exhausted")
    timeout = min(25.0, deadline.remaining) if deadline is not None else 25
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(read_response_body(response, deadline).decode("utf-8"))
        if deadline is not None and deadline.exhausted:
            raise TimeoutError("Collector execution deadline exhausted")
        return payload, response.status, response.headers.get("X-Rate-Limit-Remaining")


def _fetch(path: str, per_page: int = 100, max_pages: int | None = None) -> dict:
    if max_pages is None:
        try:
            max_pages = int(os.getenv("PANDASCORE_MAX_PAGES", "1"))
        except ValueError:
            max_pages = 1
    max_pages = min(max(int(max_pages), 1), 2)
    token = os.getenv("PANDASCORE_TOKEN", "").strip()
    fetched = datetime.now(timezone.utc).isoformat()
    if not token:
        return {
            "source": "PandaScore",
            "status": "SKIPPED_NO_TOKEN",
            "matches": [],
            "meta": {"fetched_at_utc": fetched},
        }
    matches = []
    statuses = []
    remaining = None
    try:
        for page in range(1, max(1, int(max_pages)) + 1):
            deadline = current_deadline()
            if deadline is not None and deadline.remaining <= 0:
                emit_collector_event("deadline_exhausted", provider="pandascore", page=page)
                return {
                    "source": "PandaScore", "status": "DEADLINE_EXHAUSTED",
                    "matches": matches,
                    "meta": {"fetched_at_utc": fetched, "pages_fetched": len(statuses),
                             "error_category": "COLLECTOR_DEADLINE_EXHAUSTED"},
                }
            payload, http_status, remaining = _fetch_page(path, page, per_page, token)
            if not isinstance(payload, list):
                raise ValueError("Unexpected PandaScore response shape")
            matches.extend(payload)
            statuses.append(http_status)
            if len(payload) < min(max(int(per_page), 1), 100):
                break
        return {
            "source": "PandaScore",
            "status": "OK",
            "matches": matches,
            "meta": {
                "http_status": statuses[-1] if statuses else None,
                "pages_fetched": len(statuses),
                "records_received": len(matches),
                "rate_limit_remaining": remaining,
                "fetched_at_utc": fetched,
            },
        }
    except Exception as exc:
        deadline = current_deadline()
        if deadline is not None and deadline.exhausted:
            return {
                "source": "PandaScore", "status": "DEADLINE_EXHAUSTED",
                "matches": matches,
                "meta": {"fetched_at_utc": fetched, "pages_fetched": len(statuses),
                         "error_category": "COLLECTOR_DEADLINE_EXHAUSTED"},
            }
        return {
            "source": "PandaScore",
            "status": "ERROR",
            "matches": [],
            "meta": {
                "fetched_at_utc": fetched,
                "pages_fetched": len(statuses),
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            },
        }


def fetch_upcoming_matches(per_page: int = 100) -> dict:
    return _fetch("upcoming", per_page)


def fetch_running_matches(per_page: int = 100) -> dict:
    return _fetch("running", per_page)
