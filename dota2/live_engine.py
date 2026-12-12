from __future__ import annotations

import math

from .identity import canonical_team
from .quality import parse_time


MIN_SIGNAL_GAME_TIME_SECONDS = 15 * 60
MIN_GOLD_LEAD = 5000
MIN_KILL_LEAD = 3
MIN_PREVIOUS_GOLD_LEAD = 3500
MIN_PREVIOUS_KILL_LEAD = 2
MIN_CONFIRMATION_GAP_SECONDS = 180
MAX_CONFIRMATION_GAP_SECONDS = 900
MAX_LIVE_AGE_SECONDS = 60


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def assess_live_game(
    game: dict,
    previous: dict | None = None,
    captured_at: str | None = None,
) -> dict:
    """Return a cautious, explainable live-state assessment.

    This is a rule-based directional screen, not a trained or calibrated
    probability model. It only creates a candidate after two fresh,
    time-separated observations agree on both net-worth lead and kill lead.
    """
    match_id = str(game.get("match_id") or game.get("map_id") or "")
    result = {
        "status": "NOT_ELIGIBLE",
        "decision": "PASS",
        "market": "current_map_winner",
        "recommended_team": None,
        "candidate_team": None,
        "match_id": match_id or None,
        "map_number": game.get("map_number"),
        "direction": None,
        "team": None,
        "opponent": None,
        "game_time_seconds": None,
        "game_minute": None,
        "radiant_score": None,
        "dire_score": None,
        "gold_lead": None,
        "kill_diff": None,
        "data_age_seconds": game.get("data_age_seconds"),
        "confirmation_gap_seconds": None,
        "reason": [],
        "observation": None,
    }

    if not match_id:
        result["reason"].append("Live record has no match ID.")
        return result

    age = _number(game.get("data_age_seconds"))
    delay = _number(game.get("source_delay_seconds"))
    raw_delay = game.get("source_delay_seconds")
    if (
        game.get("signal_eligible") is not True
        or game.get("freshness") != "FRESH"
        or age is None
        or age < 0
        or age > MAX_LIVE_AGE_SECONDS
        or (raw_delay is not None and delay is None)
        or (delay is not None and (delay < 0 or delay > MAX_LIVE_AGE_SECONDS))
    ):
        result["reason"].append("Live source is not confirmed fresh (maximum age 60 seconds).")
        return result

    clock = _number(game.get("game_time_seconds"))
    radiant_score = _number(game.get("radiant_score"))
    dire_score = _number(game.get("dire_score"))
    gold_lead = _number(game.get("radiant_lead"))
    if clock is None or radiant_score is None or dire_score is None or gold_lead is None:
        result["status"] = "WAIT"
        result["reason"].append("Required game clock, kill score, or net-worth lead is unknown or invalid.")
        return result
    if radiant_score < 0 or dire_score < 0:
        result["status"] = "WAIT"
        result["reason"].append("Live kill scores must be non-negative.")
        return result

    if clock < MIN_SIGNAL_GAME_TIME_SECONDS:
        result["status"] = "WAIT"
        result["reason"].append("Minimum live review point is 15:00.")
        return result

    kill_diff = radiant_score - dire_score
    direction = None
    if gold_lead > 0 and kill_diff > 0:
        direction = "radiant"
    elif gold_lead < 0 and kill_diff < 0:
        direction = "dire"

    radiant = game.get("radiant_team")
    dire = game.get("dire_team")
    tracked = {canonical_team(name) for name in (game.get("tracked_teams") or [])}
    team = radiant if direction == "radiant" else dire if direction == "dire" else None
    opponent = dire if direction == "radiant" else radiant if direction == "dire" else None
    canonical_pick = canonical_team(team) if team else None
    if canonical_pick not in tracked:
        direction = None
        team = None
        opponent = None

    captured_value = captured_at or game.get("captured_at_utc")
    observation = {
        "captured_at_utc": captured_value,
        "direction": direction,
        "gold_lead": gold_lead,
        "kill_diff": kill_diff,
        "game_time_seconds": int(clock),
    }
    result.update({
        "status": "WAIT",
        "decision": "WAIT",
        "candidate_team": team,
        "direction": direction,
        "team": team,
        "opponent": opponent,
        "game_time_seconds": int(clock),
        "game_minute": round(clock / 60, 2),
        "radiant_score": int(radiant_score),
        "dire_score": int(dire_score),
        "gold_lead": gold_lead,
        "kill_diff": int(kill_diff),
        "data_age_seconds": int(age),
        "observation": observation,
    })

    if direction is None:
        result["reason"].append(
            "Net-worth lead and kill lead do not point to the same tracked team."
        )
        return result

    side_gold = abs(gold_lead)
    side_kills = abs(kill_diff)
    if side_gold < MIN_GOLD_LEAD or side_kills < MIN_KILL_LEAD:
        result["reason"].append(
            f"Current edge is below the screen threshold ({MIN_GOLD_LEAD} net worth and {MIN_KILL_LEAD} kills)."
        )
        return result

    prior_time = parse_time((previous or {}).get("captured_at_utc"))
    current_time = parse_time(captured_value)
    prior_gold = _number((previous or {}).get("gold_lead"))
    prior_kills = _number((previous or {}).get("kill_diff"))
    prior_clock = _number((previous or {}).get("game_time_seconds"))
    gap = (
        (current_time - prior_time).total_seconds()
        if current_time is not None and prior_time is not None
        else None
    )
    result["confirmation_gap_seconds"] = int(gap) if gap is not None else None

    prior_direction = (previous or {}).get("direction")
    prior_matches = (
        prior_direction == direction
        and gap is not None
        and MIN_CONFIRMATION_GAP_SECONDS <= gap <= MAX_CONFIRMATION_GAP_SECONDS
        and prior_gold is not None
        and abs(prior_gold) >= MIN_PREVIOUS_GOLD_LEAD
        and ((prior_gold > 0) if direction == "radiant" else (prior_gold < 0))
        and prior_kills is not None
        and abs(prior_kills) >= MIN_PREVIOUS_KILL_LEAD
        and ((prior_kills > 0) if direction == "radiant" else (prior_kills < 0))
        and prior_clock is not None
        and clock > prior_clock
    )
    if not prior_matches:
        result["reason"].append(
            "Current edge is not yet confirmed by a second fresh observation 3–15 minutes later."
        )
        return result

    strong = (
        side_gold >= 8000
        and side_kills >= 5
        and prior_gold is not None
        and abs(prior_gold) >= MIN_GOLD_LEAD
        and prior_kills is not None
        and abs(prior_kills) >= MIN_KILL_LEAD
    )
    result["status"] = "STRONG_LEAN" if strong else "LEAN"
    result["decision"] = "WAIT"
    result["bet_allowed"] = False
    result["recommended_team"] = None
    result["candidate_team"] = team
    result["confidence"] = "HIGH" if strong else "MEDIUM"
    result["reason"] = [
        "Fresh net-worth and kill advantages point to the same tracked team.",
        "The advantage persisted across two time-separated live observations.",
        "These metrics come from the same live-data source and are not independent confirmations.",
        "Model NOT_CALIBRATED: this is a live candidate, not an approved betting action.",
    ]
    return result
