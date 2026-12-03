from __future__ import annotations

from collections import Counter, defaultdict

from .identity import canonical_team, tracked_team_names


TARGETS = tuple(tracked_team_names())


def _name(value):
    return canonical_team(value) or " ".join(str(value or "").casefold().replace("_", " ").split())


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


def build_form(matches, window=20):
    ordered = sorted(
        [x for x in matches if x.get("start_time") is not None],
        key=lambda x: x.get("start_time") or 0,
        reverse=True,
    )
    result = {}
    for team in TARGETS:
        games = []
        for match in ordered:
            outcome = _team_result(match, team)
            if outcome is None:
                continue
            radiant = _name(match.get("radiant_name") or match.get("radiant_team"))
            dire = _name(match.get("dire_name") or match.get("dire_team"))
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


def analyze_fixtures(matches, fixtures):
    elo = build_elo(matches)
    analysis = []
    for fixture in fixtures:
        teams = fixture.get("teams") or []
        if len(teams) != 2:
            continue
        a, b = _name(teams[0]), _name(teams[1])
        ra = elo.get(a, {}).get("rating")
        rb = elo.get(b, {}).get("rating")
        ca = elo.get(a, {}).get("matches_in_sample", 0)
        cb = elo.get(b, {}).get("matches_in_sample", 0)
        lean = "INSUFFICIENT_DATA"
        if ca >= 5 and cb >= 5 and ra is not None and rb is not None:
            delta = ra - rb
            if delta >= 50:
                lean = teams[0]
            elif delta <= -50:
                lean = teams[1]
            else:
                lean = "NO_CLEAR_LEAN"
        analysis.append({
            "fixture_id": fixture.get("id"),
            "teams": teams,
            "scheduled_start_utc": fixture.get("scheduled_start_utc"),
            "descriptive_elo_lean": lean,
            "is_calibrated_probability": False,
            "decision": "NO_PICK",
            "reason": "Elo is descriptive and has not passed temporal holdout/calibration.",
        })
    return {
        "form": build_form(matches),
        "descriptive_elo": elo,
        "fixture_lean": analysis,
        "model_status": "NOT_CALIBRATED",
        "numeric_probabilities_emitted": False,
        "decision": "NO_PICK",
    }
