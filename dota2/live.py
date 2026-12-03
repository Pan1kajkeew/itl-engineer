from __future__ import annotations
from .identity import canonical_team
from .quality import age_seconds, freshness_status


def _first(record: dict, *keys):
    for key in keys:
        value = record.get(key)
        if value is not None:
            return value
    return None


def _name(value):
    if isinstance(value, dict):
        value = value.get("name") or value.get("team_name")
    return canonical_team(value) or value


def normalize_live_game(game: dict, captured_at: str, stale_after: int = 60,
                        team_id_to_name: dict | None = None) -> dict:
    updated = _first(game, "last_update_time", "updated_at", "source_updated_at")
    age = age_seconds(updated, captured_at)
    delay = _first(game, "delay_seconds", "stream_delay_s")
    radiant_value = _first(game, "radiant_name", "radiant_team_name", "radiant_team")
    dire_value = _first(game, "dire_name", "dire_team_name", "dire_team")
    radiant = _name(radiant_value)
    dire = _name(dire_value)

    team_id_to_name = team_id_to_name or {}
    if not radiant:
        radiant = canonical_team(team_id_to_name.get(str(game.get("radiant_team_id"))))
    if not dire:
        dire = canonical_team(team_id_to_name.get(str(game.get("dire_team_id"))))

    clock = _first(game, "game_time", "game_time_seconds", "duration")
    if clock is not None:
        try:
            clock = int(clock)
        except (ValueError, TypeError):
            clock = None

    freshness = freshness_status(updated, captured_at, stale_after)
    if delay is not None and (not isinstance(delay, (int, float)) or delay > stale_after):
        freshness = "STALE"

    tracked = [team for team in (radiant, dire) if team in ("Team Yandex", "Team Liquid")]
    return {
        "match_id": str(_first(game, "match_id", "id") or ""),
        "league_id": game.get("league_id"),
        "radiant_team": radiant,
        "dire_team": dire,
        "tracked_teams": tracked,
        "radiant_score": _first(game, "radiant_score", "radiant_kills"),
        "dire_score": _first(game, "dire_score", "dire_kills"),
        "radiant_lead": _first(game, "radiant_lead", "radiant_net_worth_lead"),
        "game_time_seconds": clock,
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


def tracked_live_games(payload: dict, captured_at: str, stale_after: int = 60,
                       team_id_to_name: dict | None = None) -> list[dict]:
    result = []
    for game in payload.get("matches", []):
        if not isinstance(game, dict):
            continue
        item = normalize_live_game(game, captured_at, stale_after, team_id_to_name)
        if item["tracked_teams"]:
            result.append(item)
    return result
