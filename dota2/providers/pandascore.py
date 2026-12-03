from __future__ import annotations

import os
import urllib.parse

from .http import get_json


BASE = "https://api.pandascore.co/dota2/matches"
ENDPOINTS = ("upcoming", "running", "past")


def _team_names(match: dict) -> list[str]:
    names = []
    for row in match.get("opponents") or []:
        opponent = row.get("opponent") if isinstance(row, dict) else None
        if isinstance(opponent, dict) and opponent.get("name"):
            names.append(str(opponent["name"]))
        elif isinstance(row, dict) and row.get("name"):
            names.append(str(row["name"]))
    return names


def _safe_match(match: dict, endpoint: str) -> dict:
    opponents = []
    for row in match.get("opponents") or []:
        opponent = row.get("opponent") if isinstance(row, dict) else None
        if not isinstance(opponent, dict):
            opponent = row if isinstance(row, dict) else {}
        opponents.append({
            "team_id": opponent.get("id"),
            "name": opponent.get("name"),
            "acronym": opponent.get("acronym"),
        })

    # Deliberately whitelist fixture/result fields. Odds, bookmakers and markets
    # are never requested, stored, or forwarded to the analysis model.
    return {
        "provider": "PandaScore",
        "endpoint": endpoint,
        "match_id": match.get("id"),
        "name": match.get("name"),
        "begin_at": match.get("begin_at"),
        "scheduled_at": match.get("scheduled_at"),
        "end_at": match.get("end_at"),
        "status": match.get("status"),
        "number_of_games": match.get("number_of_games"),
        "results": [
            {"team_id": r.get("team_id"), "score": r.get("score")}
            for r in (match.get("results") or [])
            if isinstance(r, dict)
        ],
        "opponents": opponents,
        "league": (match.get("league") or {}).get("name"),
        "league_id": (match.get("league") or {}).get("id"),
        "serie": (match.get("serie") or {}).get("full_name") or (match.get("serie") or {}).get("name"),
        "serie_id": (match.get("serie") or {}).get("id"),
        "tournament": (match.get("tournament") or {}).get("name"),
        "tournament_id": (match.get("tournament") or {}).get("id"),
        "updated_at": match.get("updated_at"),
    }


def fetch_matches(per_page: int = 100) -> dict:
    token = os.getenv("PANDASCORE_TOKEN", "").strip()
    if not token:
        return {
            "source": "PandaScore",
            "status": "SKIPPED_NO_TOKEN",
            "matches": [],
            "endpoints": {},
        }

    all_matches: dict[str, dict] = {}
    endpoint_health = {}

    for endpoint in ENDPOINTS:
        query = urllib.parse.urlencode({"per_page": min(max(per_page, 1), 100), "page": 1})
        payload, meta = get_json(
            f"{BASE}/{endpoint}?{query}",
            headers={"Authorization": f"Bearer {token}"},
        )
        endpoint_health[endpoint] = meta
        if not isinstance(payload, list):
            continue
        for match in payload:
            if not isinstance(match, dict) or match.get("id") is None:
                continue
            safe = _safe_match(match, endpoint)
            all_matches[str(match["id"])] = safe

    status = "OK" if all(meta.get("status") == "OK" for meta in endpoint_health.values()) else "PARTIAL"
    return {
        "source": "PandaScore",
        "status": status,
        "matches": list(all_matches.values()),
        "endpoints": endpoint_health,
        "plan_scope": "fixtures_results_only",
        "per_game_statistics_available": False,
        "live_frames_available": False,
    }
