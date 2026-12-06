from __future__ import annotations

from collections import Counter, defaultdict

from .decision_engine import assess_series_fixture
from .identity import canonical_team, tracked_team_names


TARGETS = tuple(tracked_team_names())


def _name(value):
    return canonical_team(value) or " ".join(
        str(value or "").casefold().replace("_", " ").split()
    )


def _team_result(match, team_name):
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


def build_form(matches, window=20, teams=None):
    ordered = sorted(
        [x for x in matches if x.get("start_time") is not None],
        key=lambda x: x.get("start_time") or 0,
        reverse=True,
    )
    requested = list(dict.fromkeys([*TARGETS, *(_name(x) for x in (teams or []))]))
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
            if len(games) >= window:
                break
        wins = sum(1 for x in games if x["win"])
        result[team] = {
            "games": len(games),
            "wins": wins,
            "losses": len(games) - wins,
            "win_rate": round(wins / len(games), 4) if games else None,
            "window_limit": window,
            "sample_status": "INSUFFICIENT_SAMPLE" if len(games) < 10 else "DESCRIPTIVE_ONLY",
            "recent_matches": games,
        }
    return result


def build_elo(matches, k=32.0):
    ratings = defaultdict(lambda: 1500.0)
    counts = Counter()
    ordered = sorted(
        [x for x in matches if x.get("start_time") is not None],
        key=lambda x: x.get("start_time") or 0,
    )
    for match in ordered:
        radiant = _name(match.get("radiant_name") or match.get("radiant_team"))
        dire = _name(match.get("dire_name") or match.get("dire_team"))
        result = match.get("radiant_win")
        if not radiant or not dire or radiant == dire or not isinstance(result, bool):
            continue
        ra, rb = ratings[radiant], ratings[dire]
        expected_a = 1.0 / (1.0 + 10 ** ((rb - ra) / 400.0))
        score_a = 1.0 if result else 0.0
        ratings[radiant] = ra + k * (score_a - expected_a)
        ratings[dire] = rb + k * ((1.0 - score_a) - (1.0 - expected_a))
        counts[radiant] += 1
        counts[dire] += 1
    tracked = set(TARGETS)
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
