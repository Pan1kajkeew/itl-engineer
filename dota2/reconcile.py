from __future__ import annotations
from .identity import canonical_team
from .quality import parse_time


def _team_name(match, side):
    value = match.get(f"{side}_name")
    if value is None:
        value = match.get(f"{side}_team")
    if isinstance(value, dict):
        value = value.get("name") or value.get("team_name")
    return value


def _opponent_rows(match):
    result = []
    for row in match.get("opponents") or []:
        opponent = row.get("opponent") if isinstance(row, dict) else None
        opponent = opponent if isinstance(opponent, dict) else (row if isinstance(row, dict) else {})
        result.append({"team_id": opponent.get("id"), "name": opponent.get("name")})
    return result


def _series_score(match):
    teams = {str(x["team_id"]): x["name"] for x in _opponent_rows(match) if x.get("team_id") is not None}
    return [
        {"team_id": str(x.get("team_id")), "team_name": teams.get(str(x.get("team_id"))), "score": x.get("score")}
        for x in (match.get("results") or [])
    ]


def build_series_records(pandascore_matches):
    output = []
    for match in pandascore_matches:
        opponents = _opponent_rows(match)
        names = [x.get("name") for x in opponents if x.get("name")]
        tracked = [canonical_team(x) for x in names if canonical_team(x)]
        if not tracked:
            continue
        output.append({
            "series_fixture_id": str(match.get("match_id")), "series_id": match.get("serie_id"),
            "name": match.get("name"), "teams": names, "tracked_teams": tracked,
            "begin_at": match.get("begin_at"), "scheduled_at": match.get("scheduled_at"),
            "status": match.get("status"), "number_of_games": match.get("number_of_games"),
            "series_score": _series_score(match), "league": match.get("league"),
            "tournament": match.get("tournament"), "source": "PandaScore fixtures",
            "quality_grade": "C",
            "quality_reason": "Fixtures tier confirms series-level context; it does not expose per-game map data."
        })
    return output


def build_map_records(opendota_matches):
    output = []
    for match in opendota_matches:
        radiant, dire = _team_name(match, "radiant"), _team_name(match, "dire")
        tracked = [canonical_team(x) for x in (radiant, dire) if canonical_team(x)]
        if not tracked:
            continue
        winner = None
        if isinstance(match.get("radiant_win"), bool):
            winner = radiant if match["radiant_win"] else dire
        output.append({
            "map_id": str(match.get("match_id")), "series_id": None,
            "start_time": match.get("start_time"), "radiant_team": radiant,
            "dire_team": dire, "radiant_win": match.get("radiant_win"),
            "map_winner": winner, "duration_seconds": match.get("duration"),
            "league_name": match.get("league_name"), "source": "OpenDota proMatches",
            "quality_grade": "C",
            "quality_reason": "Single map-level provider record; exact series linkage is not established."
        })
    return output


def build_series_map_candidates(series_records, map_records, window_hours=6):
    output = []
    for series in series_records:
        ptime = parse_time(series.get("begin_at") or series.get("scheduled_at"))
        series_names = sorted((canonical_team(x) or " ".join(str(x).casefold().split())) for x in series.get("teams", []))
        candidates = []
        for game in map_records:
            game_names = sorted((canonical_team(x) or " ".join(str(x).casefold().split()))
                                for x in (game.get("radiant_team"), game.get("dire_team")) if x)
            if game_names != series_names:
                continue
            gtime = parse_time(game.get("start_time"))
            if ptime is None or gtime is None:
                continue
            delta = abs((ptime - gtime).total_seconds())
            if delta <= window_hours * 3600:
                candidates.append({
                    "map_id": game["map_id"], "start_time": game.get("start_time"),
                    "map_winner": game.get("map_winner"),
                    "delta_minutes_from_series_start": round(delta / 60, 1)
                })
        output.append({
            "series_fixture_id": series.get("series_fixture_id"),
            "candidate_maps": sorted(candidates, key=lambda x: x["delta_minutes_from_series_start"]),
            "status": "CANDIDATES_ONLY" if candidates else "NO_MAP_CANDIDATE",
            "quality_grade": "C",
            "warning": "Series fixture is not the same entity as a single map; candidate links are not verified."
        })
    return output
