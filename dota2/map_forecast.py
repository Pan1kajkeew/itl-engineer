from __future__ import annotations

import math

from .historical_calibration import predict_map_probability


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def build_confirmed_live_map_baselines(
    live_games,
    calibration_report,
    stale_after=60,
):
    """Emit a pre-match map baseline only for exact, fresh OpenDota live maps.

    These values are not live-state probabilities: kills, net worth, game clock,
    draft and current match events are deliberately not model inputs. The result
    is context only and never authorizes a BET decision.
    """
    age_limit = _finite_number(stale_after)
    age_policy_valid = age_limit is not None and age_limit >= 0
    max_age = int(age_limit) if age_policy_valid else 0
    rows = []
    for game in live_games if isinstance(live_games, list) else []:
        if not isinstance(game, dict):
            continue

        match_id = str(game.get("match_id") or game.get("map_id") or "").strip()
        radiant = game.get("radiant_team")
        dire = game.get("dire_team")
        age = game.get("data_age_seconds")
        record = {
            "match_id": match_id or None,
            "map_number": game.get("map_number"),
            "radiant_team": radiant,
            "dire_team": dire,
            "forecast_type": "PREMATCH_TEAM_FORM_BASELINE_FOR_CONFIRMED_LIVE_MAP",
            "model_role": "independent_pre_match_baseline",
            "market": "map_winner",
            "data_age_seconds": age,
            "captured_at_utc": game.get("captured_at_utc"),
            "game_time_seconds": game.get("game_time_seconds"),
            "source_start_time": game.get("source_start_time"),
            "probability": None,
            "radiant_win_probability": None,
            "dire_win_probability": None,
            "decision": "WAIT",
            "bet_allowed": False,
            "live_state_used": False,
            "bookmaker_data_used": False,
            "reason": [],
        }

        if not match_id:
            record.update({
                "status": "WAIT_UNCONFIRMED_MAP_ID",
                "reason": ["OpenDota live record has no exact match_id/map_id."],
            })
            rows.append(record)
            continue

        if not age_policy_valid:
            record.update({
                "status": "WAIT_INVALID_STALE_AGE_POLICY",
                "reason": ["The configured live source-age limit is invalid."],
            })
            rows.append(record)
            continue

        age_value = _finite_number(age)
        if (
            game.get("signal_eligible") is not True
            or game.get("freshness") != "FRESH"
            or age_value is None
            or age_value < 0
            or age_value > max_age
        ):
            record.update({
                "status": "WAIT_LIVE_IDENTITY_NOT_FRESH",
                "reason": ["The live record is not confirmed fresh within the configured source-age limit."],
            })
            rows.append(record)
            continue

        if (
            not isinstance(radiant, str)
            or not radiant.strip()
            or not isinstance(dire, str)
            or not dire.strip()
            or radiant.strip().casefold() == dire.strip().casefold()
        ):
            record.update({
                "status": "WAIT_UNKNOWN_TEAM_SIDES",
                "reason": ["Radiant and Dire team identities are not both confirmed."],
            })
            rows.append(record)
            continue

        prediction = predict_map_probability(
            calibration_report,
            team_radiant=radiant,
            team_dire=dire,
        )
        record["status"] = prediction.get("status", "WAIT_UNKNOWN_PREDICTION_STATUS")
        record["reason"] = []
        if prediction.get("status") != "CALIBRATED":
            record["reason"].append(
                "The map baseline is blocked by model status or insufficient team history."
            )
            rows.append(record)
            continue

        radiant_probability = prediction.get("radiant_win_probability")
        dire_probability = prediction.get("dire_win_probability")
        radiant_value = _finite_number(radiant_probability)
        dire_value = _finite_number(dire_probability)
        valid_probability_pair = (
            radiant_value is not None
            and dire_value is not None
            and 0.0 <= radiant_value <= 1.0
            and 0.0 <= dire_value <= 1.0
            and abs((radiant_value + dire_value) - 1.0) <= 1e-5
        )
        if not valid_probability_pair:
            record.update({
                "status": "WAIT_INVALID_MODEL_OUTPUT",
                "reason": ["The calibrated predictor returned a non-finite, out-of-range or inconsistent probability pair."],
            })
            rows.append(record)
            continue

        record.update({
            "probability": {
                "radiant": radiant_probability,
                "dire": dire_probability,
            },
            "radiant_win_probability": radiant_probability,
            "dire_win_probability": dire_probability,
            "feature_values": prediction.get("feature_values", {}),
            "trained_at_utc": calibration_report.get("trained_at_utc"),
            "reason": [
                "This is a pre-match team-form baseline for the exact live map.",
                "Current live state, draft, kills and net worth are not model inputs.",
                "The value is context only; it does not authorize a live BET.",
            ],
        })
        rows.append(record)

    return rows
