from __future__ import annotations

import math

from .identity import canonical_team
from .quality import age_seconds, freshness_status


def _first(record: dict, *keys):
    for key in keys:
        value = record.get(key)
        if value is not None:
            return value
    return None


def _finite_int_or_none(value):
    """Parse a finite numeric value without accepting bool, NaN or infinity."""
    if isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(numeric):
        return None
    try:
        return int(numeric)
    except (TypeError, ValueError, OverflowError):
        return None


def normalize_live_game(
    game: dict,
    captured_at: str,
    stale_after: int = 60,
    team_id_to_name: dict | None = None,
) -> dict:
    updated = _first(game, "last_update_time", "updated_at", "source_updated_at")
    team_id_to_name = team_id_to_name if isinstance(team_id_to_name, dict) else {}
    age = age_seconds(updated, captured_at)
    delay = _first(game, "delay_seconds", "stream_delay_s")
    radiant_raw = _first(game, "radiant_name", "radiant_team_name")
    dire_raw = _first(game, "dire_name", "dire_team_name")
    if radiant_raw is None:
        radiant_raw = team_id_to_name.get(str(game.get("radiant_team_id")))
    if dire_raw is None:
        dire_raw = team_id_to_name.get(str(game.get("dire_team_id")))
    radiant = canonical_team(radiant_raw) or radiant_raw
    dire = canonical_team(dire_raw) or dire_raw
    clock = _finite_int_or_none(
        _first(game, "game_time_seconds", "game_time", "duration")
    )

    freshness = freshness_status(updated, captured_at, stale_after)
    if isinstance(delay, (int, float)) and delay > stale_after:
        freshness = "STALE"
    elif updated is None:
        freshness = "UNKNOWN"

    tracked = [canonical_team(x) for x in (radiant_raw, dire_raw)]
    tracked = [x for x in tracked if x]
    match_id = _first(game, "match_id", "id")
    source_start_time = _finite_int_or_none(
        _first(game, "start_time", "activate_time")
    )

    return {
        "match_id": str(match_id) if match_id is not None else None,
        "source_start_time": source_start_time,
        "map_id": str(match_id) if match_id is not None else None,
        "league_id": game.get("league_id"),
        "radiant_team": radiant,
        "dire_team": dire,
        "tracked_teams": tracked,
        "radiant_score": _first(game, "radiant_score", "radiant_kills"),
        "dire_score": _first(game, "dire_score", "dire_kills"),
        "radiant_lead": _first(game, "radiant_lead", "radiant_net_worth_lead"),
        "game_time_seconds": clock,
        "game_minute": round(clock / 60, 2) if clock is not None else None,
        "map_number": _first(game, "game_number", "map_number"),
        "source_updated_at": updated,
        "captured_at_utc": captured_at,
        "data_age_seconds": age,
        "source_delay_seconds": delay,
        "freshness": freshness,
        "players": game.get("players"),
        "picks_bans": game.get("picks_bans"),
        "spectators": game.get("spectators"),
        "signal_eligible": bool(tracked) and freshness == "FRESH" and clock is not None,
    }


def tracked_live_games(
    payload: dict,
    captured_at: str,
    stale_after: int = 60,
    team_id_to_name: dict | None = None,
) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    matches = payload.get("matches")
    if not isinstance(matches, list):
        return []

    result = []
    for game in matches:
        if not isinstance(game, dict):
            continue
        item = normalize_live_game(game, captured_at, stale_after, team_id_to_name)
        if item["tracked_teams"]:
            result.append(item)
    return result
