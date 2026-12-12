from __future__ import annotations

import math
from collections import Counter, defaultdict

from .decision_engine import assess_series_fixture
from .identity import canonical_team, tracked_team_names


def _name(value):
    return canonical_team(value) or " ".join(
        str(value or "").casefold().replace("_", " ").split()
    )


def _team_result(match, team_name):
    if not isinstance(match, dict):
        return None
    radiant = _name(match.get("radiant_name") or match.get("radiant_team"))
    dire = _name(match.get("dire_name") or match.get("dire_team"))
    won = match.get("radiant_win")
    if not isinstance(won, bool):
        return None
    target = _name(team_name)
    if radiant == target:
        return won
    if dire == target:
        return not won
    return None


def _valid_history_matches(matches):
    """Keep only structurally valid, timestamped historical match records."""
    rows = []
    for row in matches if isinstance(matches, (list, tuple)) else []:
        if not isinstance(row, dict):
            continue
        raw_time = row.get("start_time")
        if isinstance(raw_time, bool):
            continue
        try:
            timestamp = float(raw_time)
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(timestamp) or timestamp <= 0 or not timestamp.is_integer():
            continue
        radiant = _name(row.get("radiant_name") or row.get("radiant_team"))
        dire = _name(row.get("dire_name") or row.get("dire_team"))
        if not radiant or not dire or radiant == dire:
            continue
        if not isinstance(row.get("radiant_win"), bool):
            continue
        rows.append({**row, "start_time": int(timestamp)})
    return rows


def build_form(matches, window=20, teams=None):
    ordered = sorted(
        _valid_history_matches(matches),
        key=lambda x: x["start_time"],
        reverse=True,
    )
    try:
        limit = int(window)
        if isinstance(window, bool) or limit <= 0:
            limit = 20
    except (TypeError, ValueError, OverflowError):
        limit = 20
    requested_teams = teams if isinstance(teams, (list, tuple, set)) else []
    requested = list(dict.fromkeys([
        *tracked_team_names(), *(_name(x) for x in requested_teams if _name(x))
    ]))
    result = {}
    for team in requested:
        games = []
        for match in ordered:
            outcome = _team_result(match, team)
            if outcome is None:
                continue
            radiant = _name(match.get("radiant_name") or match.get("radiant_team"))
            opponent = match.get("dire_name") if radiant == _name(team) else match.get("radiant_name")
            games.append({
                "match_id": str(match.get("match_id")) if match.get("match_id") is not None else None,
                "opponent": opponent,
                "start_time": match.get("start_time"),
                "win": outcome,
                "league_name": match.get("league_name"),
            })
            if len(games) >= limit:
                break
        wins = sum(1 for x in games if x["win"])
        result[team] = {
            "games": len(games),
            "wins": wins,
            "losses": len(games) - wins,
            "win_rate": round(wins / len(games), 4) if games else None,
            "window_limit": limit,
            "sample_status": "INSUFFICIENT_SAMPLE" if len(games) < 10 else "DESCRIPTIVE_ONLY",
            "recent_matches": games,
        }
    return result


def build_elo(matches, k=32.0):
    if isinstance(k, bool) or not isinstance(k, (int, float)):
        return {}
    try:
        k_value = float(k)
    except (TypeError, ValueError, OverflowError):
        return {}
    if not math.isfinite(k_value) or not 0.0 < k_value <= 100.0:
        return {}

    ratings = defaultdict(lambda: 1500.0)
    counts = Counter()
    ordered = sorted(
        _valid_history_matches(matches),
        key=lambda x: x["start_time"],
    )
    for match in ordered:
        radiant = _name(match.get("radiant_name") or match.get("radiant_team"))
        dire = _name(match.get("dire_name") or match.get("dire_team"))
        result = match.get("radiant_win")
        if not radiant or not dire or radiant == dire or not isinstance(result, bool):
            continue
        ra, rb = ratings[radiant], ratings[dire]
        log_odds = (rb - ra) * (math.log(10.0) / 400.0)
        if not math.isfinite(log_odds):
            continue
        if log_odds >= 0:
            exp_term = math.exp(-min(log_odds, 745.0))
            expected_a = exp_term / (1.0 + exp_term)
        else:
            exp_term = math.exp(max(log_odds, -745.0))
            expected_a = 1.0 / (1.0 + exp_term)
        score_a = 1.0 if result else 0.0
        next_ra = ra + k_value * (score_a - expected_a)
        next_rb = rb + k_value * ((1.0 - score_a) - (1.0 - expected_a))
        if not math.isfinite(next_ra) or not math.isfinite(next_rb):
            continue
        ratings[radiant] = next_ra
        ratings[dire] = next_rb
        counts[radiant] += 1
        counts[dire] += 1
    tracked = set(tracked_team_names())
    return {
        team: {
            "rating": round(ratings[team], 1),
            "matches_in_sample": counts[team],
            "status": "DESCRIPTIVE_ONLY" if counts[team] >= 5 else "INSUFFICIENT_SAMPLE",
            "tracked": team in tracked,
        }
        for team in ratings
    }


def analyze_fixtures(matches, fixtures, captured_at=None, history_source_status="OK", schedule_source_status="OK"):
    elo = build_elo(matches)
    fixture_teams = [
        team
        for fixture in fixtures
        for team in (fixture.get("teams") or [])
    ]
    form = build_form(matches, teams=fixture_teams)

    analysis = []
    for fixture in fixtures:
        row = assess_series_fixture(
            fixture=fixture,
            matches=matches,
            form=form,
            elo=elo,
            captured_at=captured_at,
            history_source_status=history_source_status,
            schedule_source_status=schedule_source_status,
        )
        row["descriptive_elo_lean"] = row.get("candidate_team") or "NO_CLEAR_LEAN"
        row["is_calibrated_probability"] = False
        analysis.append(row)

    eligible = [row for row in analysis if row.get("decision") == "BET"]
    selected = eligible[0] if eligible else None
    if selected:
        overall_decision = {
            "series": "BET",
            "recommended_team": selected.get("recommended_team"),
            "market": "series_winner",
            "fixture_id": selected.get("fixture_id"),
            "opponent": selected.get("opponent"),
            "reason": selected.get("reason"),
        }
    elif analysis:
        candidate_row = next(
            (row for row in analysis if row.get("candidate_team")),
            None,
        )
        overall_decision = {
            "series": "WAIT",
            "recommended_team": None,
            "candidate_team": candidate_row.get("candidate_team") if candidate_row else None,
            "candidate_opponent": candidate_row.get("opponent") if candidate_row else None,
            "candidate_fixture_id": candidate_row.get("fixture_id") if candidate_row else None,
            "candidate_market_label": candidate_row.get("market_label") if candidate_row else None,
            "market": "series_winner",
            "fixture_id": None,
            "reason": "Нет серии, прошедшей все условия направленного сигнала; смотри blocker по каждой серии.",
        }
    else:
        overall_decision = {
            "series": "PASS",
            "recommended_team": None,
            "market": "series_winner",
            "fixture_id": None,
            "reason": "Нет подтверждённых предстоящих серий с отслеживаемыми командами.",
        }

    return {
        "form": form,
        "descriptive_elo": elo,
        "fixture_lean": analysis,
        "model_status": "NOT_CALIBRATED",
        "numeric_probabilities_emitted": False,
        "decision": overall_decision,
        "map_decision": {
            "decision": "WAIT",
            "recommended_team": None,
            "market": "map_winner",
            "reason": "Прогноз карты требует подтверждённого game/map ID и драфта; прогноз серии не копируется автоматически на карту.",
        },
    }
