from __future__ import annotations

import os
import time
import urllib.parse

from .http import get_json
from ..collector_deadline import current_deadline, emit_collector_event
from ..identity import canonical_team, tracked_team_names


BASE = "https://api.opendota.com/api"


def _url(path: str, params: dict | None = None) -> str:
    query = dict(params or {})
    key = os.getenv("OPENDOTA_API_KEY", "").strip()
    if key:
        query["api_key"] = key
    return BASE + path + (("?" + urllib.parse.urlencode(query)) if query else "")



def _fetch_list_with_retry(
    path: str,
    source: str,
    params: dict | None = None,
) -> tuple[list | None, dict]:
    """Fetch one list endpoint; shared HTTP layer owns retries and quota accounting."""
    payload, meta = get_json(_url(path, params))
    if not isinstance(payload, list):
        return None, {
            **(meta or {}),
            "source": source,
            "error": (meta or {}).get("error") or "INVALID_LIST_RESPONSE",
        }
    return payload, {**(meta or {}), "source": source}


def fetch_pro_matches_page(less_than_match_id=None) -> dict:
    """Fetch one 100-row page from the official OpenDota pro-match feed."""
    params = {}
    if less_than_match_id is not None:
        params["less_than_match_id"] = int(less_than_match_id)
    payload, meta = _fetch_list_with_retry(
        "/proMatches",
        "OpenDotaProMatches",
        params=params,
    )
    if not isinstance(payload, list):
        return {
            "source": "OpenDotaProMatches",
            "status": meta.get("status", "ERROR"),
            "matches": [],
            "meta": meta,
        }
    return {
        "source": "OpenDotaProMatches",
        "status": "OK",
        "matches": payload,
        "meta": meta,
    }


def fetch_pro_matches(limit: int = 1000) -> dict:
    """Fetch the newest OpenDota pro-match page (the API returns at most 100 rows)."""
    return fetch_pro_matches_page()


def fetch_teams() -> dict:
    payload, meta = _fetch_list_with_retry("/teams", "OpenDotaTeams")
    if not isinstance(payload, list):
        return {"source": "OpenDotaTeams", "status": meta["status"], "teams": [], "meta": meta}
    return {"source": "OpenDotaTeams", "status": "OK", "teams": payload, "meta": meta}



def fetch_team_matches(team_id) -> dict:
    """Fetch the public OpenDota history for one professional team."""
    try:
        normalized_id = int(team_id)
    except (TypeError, ValueError):
        return {
            "source": "OpenDotaTeamMatches",
            "status": "ERROR",
            "matches": [],
            "meta": {"error": "INVALID_TEAM_ID"},
        }
    payload, meta = _fetch_list_with_retry(f"/teams/{normalized_id}/matches", "OpenDotaTeamMatches")
    if not isinstance(payload, list):
        return {
            "source": "OpenDotaTeamMatches",
            "status": meta["status"],
            "matches": [],
            "meta": meta,
        }
    return {
        "source": "OpenDotaTeamMatches",
        "status": "OK",
        "matches": payload,
        "meta": meta,
    }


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


def fetch_recent_target_details(
    matches, limit=8, pause_seconds=1.1, priority_teams=None,
    exclude_match_ids=None,
):
    """Fetch recent detail rows with coverage across the configured tracked teams.

    One latest map per tracked team is selected first, then remaining slots are
    filled by newest unique matches. The returned detail fields remain post-match
    evidence and must never be treated as pre-match/live information.
    """
    cap = max(0, min(int(limit), 8))
    if cap == 0:
        return []
    ordered = sorted(
        [x for x in matches if x.get("match_id") is not None],
        key=lambda x: x.get("start_time") or 0,
        reverse=True,
    )
    # Successful detail IDs are persisted by the caller in canonical SQLite state.
    # Excluding them here makes the rotating selector advance to unseen maps instead
    # of spending the same provider budget on the newest already-enriched matches.
    excluded_ids = {str(value).strip() for value in (exclude_match_ids or set()) if str(value).strip()}
    selected = []
    selected_ids = set()

    priority = []
    for name in priority_teams or []:
        normalized = canonical_team(name)
        if normalized and normalized not in priority:
            priority.append(normalized)
    priority.extend(name for name in tracked_team_names() if name not in priority)

    for tracked in priority:
        for row in ordered:
            match_id = str(row.get("match_id"))
            if match_id in selected_ids or match_id in excluded_ids:
                continue
            names = (
                row.get("radiant_name") or row.get("radiant_team"),
                row.get("dire_name") or row.get("dire_team"),
            )
            if any(canonical_team(name) == tracked for name in names):
                selected.append(row)
                selected_ids.add(match_id)
                break
        if len(selected) >= cap:
            break

    if len(selected) < cap:
        for row in ordered:
            match_id = str(row.get("match_id"))
            if match_id in selected_ids or match_id in excluded_ids:
                continue
            selected.append(row)
            selected_ids.add(match_id)
            if len(selected) >= cap:
                break

    results = []
    for index, row in enumerate(selected):
        deadline = current_deadline()
        if deadline is not None and deadline.exhausted:
            emit_collector_event("deadline_exhausted", provider="opendota_details", completed=len(results))
            break
        if index:
            pause = max(0.0, pause_seconds)
            if deadline is not None:
                pause = min(pause, deadline.remaining)
            if pause > 0:
                time.sleep(pause)
            deadline = current_deadline()
            if deadline is not None and deadline.exhausted:
                emit_collector_event("deadline_exhausted", provider="opendota_details", completed=len(results))
                break
        detail = fetch_match_details(row["match_id"])
        if isinstance(detail, dict):
            # Preserve the exact requested map ID even when the provider fails
            # before returning a match payload (for example HTTP 429 / 5xx).
            detail = dict(detail)
            detail["requested_match_id"] = str(row["match_id"])
        results.append(detail)
    return results
