from __future__ import annotations

from .identity import canonical_team
from .quality import evaluate_grade, parse_time


def _team_pair(radiant, dire):
    if not radiant or not dire:
        return None
    return tuple(sorted((
        canonical_team(radiant) or " ".join(str(radiant).casefold().split()),
        canonical_team(dire) or " ".join(str(dire).casefold().split()),
    )))


def build_map_records(opendota_matches):
    output = []
    seen = set()
    for match in opendota_matches:
        match_id = match.get("match_id")
        if match_id is None or str(match_id) in seen:
            continue
        seen.add(str(match_id))
        radiant = match.get("radiant_name") or match.get("radiant_team")
        dire = match.get("dire_name") or match.get("dire_team")
        teams = [x for x in (radiant, dire) if x]
        tracked = [canonical_team(x) for x in teams if canonical_team(x)]
        if not tracked:
            continue
        start = match.get("start_time")
        result = match.get("radiant_win")
        winner = None
        if isinstance(result, bool):
            winner = radiant if result else dire
        row = {
            "map_id": str(match_id),
            "match_id": str(match_id),
            "series_id": match.get("series_id"),
            "series_type": match.get("series_type"),
            "radiant_team_id": match.get("radiant_team_id"),
            "dire_team_id": match.get("dire_team_id"),
            "start_time": start,
            "radiant_team": radiant,
            "dire_team": dire,
            "teams": teams,
            "tracked_teams": tracked,
            "radiant_win": result,
            "map_winner": winner,
            "duration_seconds": match.get("duration"),
            "league_name": match.get("league_name"),
            "source": "OpenDotaProMatches",
            "source_family": "OpenDota",
            "source_updated_at": None,
        }
        row["quality_grade"] = evaluate_grade({
            "source_count": 1,
            "teams": teams,
            "start_time": start,
            "conflicts": [],
        })
        output.append(row)
    return output


def build_live_map_links(live_games, map_records):
    history_by_id = {str(x.get("map_id")): x for x in map_records if x.get("map_id")}
    output = []
    for live in live_games:
        match_id = str(live.get("match_id") or "")
        historic = history_by_id.get(match_id)
        conflicts = []
        identity_confirmed = False
        result_confirmed = False
        if historic:
            live_pair = _team_pair(live.get("radiant_team"), live.get("dire_team"))
            history_pair = _team_pair(historic.get("radiant_team"), historic.get("dire_team"))
            identity_confirmed = bool(live_pair and history_pair and live_pair == history_pair)
            if not identity_confirmed:
                conflicts.append("match_id_team_identity_conflict")
            result_confirmed = isinstance(historic.get("radiant_win"), bool)
        row = {
            "map_id": match_id,
            "teams": [live.get("radiant_team"), live.get("dire_team")],
            "game_time_seconds": live.get("game_time_seconds"),
            "game_minute": live.get("game_minute"),
            "live_freshness": live.get("freshness"),
            "live_data_age_seconds": live.get("data_age_seconds"),
            "historical_match_found": bool(historic),
            "identity_confirmed": identity_confirmed,
            "result_confirmed": result_confirmed,
            "source_count": 1,
            "independent_source_families": 1,
            "conflicts": conflicts,
        }
        if historic and identity_confirmed:
            row["source_count"] = 2
            # OpenDota /live and /proMatches are the same provider family;
            # they are not counted as independent sources for grade A.
            row["independent_source_families"] = 1
            row["historical_result"] = {
                "radiant_win": historic.get("radiant_win"),
                "map_winner": historic.get("map_winner"),
                "duration_seconds": historic.get("duration_seconds"),
            }
        row["quality_grade"] = evaluate_grade(row)
        output.append(row)
    return output


def build_fixture_map_candidates(fixtures, map_records, window_hours=6):
    output = []
    for fixture in fixtures:
        ptime = parse_time(fixture.get("scheduled_start_utc"))
        pair = _team_pair(*(fixture.get("teams") or [None, None]))
        candidates = []
        if ptime and pair:
            for game in map_records:
                if _team_pair(game.get("radiant_team"), game.get("dire_team")) != pair:
                    continue
                gtime = parse_time(game.get("start_time"))
                if not gtime:
                    continue
                delta = abs((ptime - gtime).total_seconds())
                if delta <= window_hours * 3600:
                    candidates.append({
                        "map_id": game.get("map_id"),
                        "start_time": game.get("start_time"),
                        "map_winner": game.get("map_winner"),
                        "delta_minutes_from_series_start": round(delta / 60, 1),
                    })
        output.append({
            "fixture_id": fixture.get("id"),
            "candidate_maps": sorted(candidates, key=lambda x: x["delta_minutes_from_series_start"]),
            "status": "CANDIDATES_ONLY" if candidates else "NO_MAP_CANDIDATE",
            "quality_grade": "C",
            "warning": "Series fixture and individual map are different entities; this is a time/team candidate only.",
        })
    return output
