from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote

from .identity import canonical_team
from .quality import parse_time
from .providers.pandascore import fetch_upcoming_matches, fetch_running_matches
from .fixtures import FIXTURES_PATH, read_fixtures
import json


DOC_URL = "https://developers.pandascore.co/reference/get_dota2_matches_upcoming"


def _opponents(match):
    rows = []
    for item in match.get("opponents") or []:
        opponent = item.get("opponent") or {}
        name = str(opponent.get("name") or "").strip()
        if name:
            rows.append(name)
    return rows


def normalize_pandascore_fixture(match):
    if not isinstance(match, dict) or match.get("id") is None:
        return None
    teams = _opponents(match)
    if len(teams) != 2 or not any(canonical_team(x) for x in teams):
        return None
    status = str(match.get("status") or "").lower()
    if status in {"canceled", "cancelled", "finished", "postponed"}:
        return None
    scheduled = match.get("scheduled_at") or match.get("begin_at")
    parsed = parse_time(scheduled)
    if parsed is None:
        return None
    now = datetime.now(timezone.utc)
    if status != "running" and parsed < now:
        return None

    number = match.get("number_of_games")
    try:
        number = int(number)
    except (TypeError, ValueError):
        number = None
    series_format = f"BO{number}" if number in (1, 3, 5) else "UNKNOWN"

    match_id = str(match["id"])
    league = (match.get("league") or {}).get("name")
    tournament = (match.get("tournament") or {}).get("name")
    games = []
    for game in match.get("games") or []:
        if not isinstance(game, dict):
            continue
        games.append({
            "pandascore_game_id": str(game.get("id")) if game.get("id") is not None else None,
            "map_number": game.get("position") or game.get("number") or game.get("game_number"),
            "status": game.get("status"),
            "begin_at": game.get("begin_at"),
            "end_at": game.get("end_at"),
            "complete": game.get("complete"),
            "winner_id": game.get("winner_id"),
        })
    return {
        "id": f"pandascore-{match_id}",
        "external_match_id": match_id,
        "pandascore_serie_id": match.get("serie_id"),
        "pandascore_tournament_id": match.get("tournament_id"),
        "pandascore_league_id": match.get("league_id"),
        "teams": teams,
        "games": games,
        "scheduled_start_utc": parsed.isoformat().replace("+00:00", "Z"),
        "series_format": series_format,
        "source_name": "PandaScore API",
        "source_url": f"https://api.pandascore.co/dota2/matches/{quote(match_id)}",
        "source_docs_url": DOC_URL,
        "source_updated_at": match.get("modified_at"),
        "original_scheduled_at": match.get("original_scheduled_at"),
        "rescheduled": match.get("rescheduled"),
        "status": status or "unknown",
        "league": league,
        "tournament": tournament,
        "added_at_utc": datetime.now(timezone.utc).isoformat(),
        "verification": "PANDASCORE_FIXTURE_RECORD_ONLY",
    }


def sync_pandascore_fixtures():
    upcoming = fetch_upcoming_matches()
    running = fetch_running_matches()
    fetch_times = [
        str((result.get("meta") or {}).get("fetched_at_utc"))
        for result in (upcoming, running)
        if isinstance(result, dict)
        and (result.get("meta") or {}).get("fetched_at_utc")
    ]
    fetched_at_utc = max(fetch_times) if fetch_times else None
    if upcoming.get("status") == "SKIPPED_NO_TOKEN":
        return {
            "status": "SKIPPED_NO_TOKEN",
            "created": 0,
            "updated": 0,
            "removed": 0,
            "matches_seen": 0,
            "fetched_at_utc": fetched_at_utc,
        }
    if upcoming.get("status") != "OK" or running.get("status") != "OK":
        # A partial response must never delete fixtures from the failed endpoint.
        return {
            "status": "PARTIAL",
            "created": 0,
            "updated": 0,
            "removed": 0,
            "matches_seen": 0,
            "errors": [upcoming.get("meta"), running.get("meta")],
            "fetched_at_utc": fetched_at_utc,
        }

    candidates = {}
    for result in (upcoming, running):
        if result.get("status") != "OK":
            continue
        for match in result.get("matches", []):
            fixture = normalize_pandascore_fixture(match)
            if fixture:
                candidates[fixture["id"]] = fixture

    existing = read_fixtures()
    manual = [x for x in existing if not str(x.get("id", "")).startswith("pandascore-")]
    old_auto = {
        x.get("id"): x for x in existing
        if str(x.get("id", "")).startswith("pandascore-")
    }
    for key, fixture in candidates.items():
        if key in old_auto:
            fixture["added_at_utc"] = old_auto[key].get("added_at_utc", fixture["added_at_utc"])
    created = sum(1 for key in candidates if key not in old_auto)
    updated = sum(
        1 for key in candidates
        if key in old_auto and {
            k: v for k, v in candidates[key].items() if k != "added_at_utc"
        } != {
            k: v for k, v in old_auto[key].items() if k != "added_at_utc"
        }
    )
    removed = len(set(old_auto) - set(candidates))
    merged = manual + sorted(candidates.values(), key=lambda x: x["scheduled_start_utc"])
    FIXTURES_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = FIXTURES_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps({"fixtures": merged}, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(FIXTURES_PATH)
    return {
        "status": "OK",
        "created": created,
        "updated": updated,
        "removed": removed,
        "matches_seen": len(candidates),
        "fetched_at_utc": fetched_at_utc,
        "upcoming_status": upcoming.get("status"),
        "running_status": running.get("status"),
    }
