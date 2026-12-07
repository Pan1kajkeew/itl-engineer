from __future__ import annotations

import math

from .historical_calibration import predict_map_probability
from .identity import canonical_team


def build_confirmed_live_map_baselines(
    live_games,
    calibration_report,
    stale_after=60,
):
    """Emit a team-form baseline for exact, fresh OpenDota live maps.

    This is captured after the map appears in the live feed, not before map
    start. It excludes in-game state (clock, kills, net worth and draft) and
    never authorizes a BET decision.
    """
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
            "forecast_type": "LIVE_MAP_TEAM_FORM_BASELINE",
            "model_role": "historical_team_form_baseline_captured_during_live_map",
            "market": "map_winner",
            "data_age_seconds": age,
            "observed_at_utc": game.get("captured_at_utc"),
            "source_updated_at": game.get("source_updated_at"),
            "game_time_seconds": game.get("game_time_seconds"),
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

        if (
            game.get("signal_eligible") is not True
            or game.get("freshness") != "FRESH"
            or isinstance(age, bool)
            or not isinstance(age, (int, float))
            or age < 0
            or age > max(0, int(stale_after))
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
        if not isinstance(radiant_probability, (int, float)) or not isinstance(dire_probability, (int, float)):
            record.update({
                "status": "WAIT_INVALID_MODEL_OUTPUT",
                "reason": ["The calibrated predictor returned no numeric probability pair."],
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
                "This team-form baseline was captured while the exact map appeared in the live feed.",
                "Current live state, draft, kills and net worth are not model inputs.",
                "The value excludes current in-game state and does not authorize a BET.",
            ],
        })
        rows.append(record)

    return rows


def _team_key(value):
    return canonical_team(value) or " ".join(str(value or "").casefold().split())


def audit_completed_map(map_record, forecast_record):
    """Compare a completed map with its archived forecast captured before the result."""
    map_id = str((map_record or {}).get("map_id") or (map_record or {}).get("match_id") or "")
    if not isinstance(forecast_record, dict):
        return {
            "status": "NO_ARCHIVED_FORECAST",
            "map_id": map_id or None,
            "reason": "No forecast record was found in the persistent archive for this exact map ID.",
            "accuracy_scored": False,
        }

    forecast_status = str(forecast_record.get("status") or "UNKNOWN")
    observed_at = forecast_record.get("observed_at_utc")
    base = {
        "map_id": map_id or None,
        "forecast_status": forecast_status,
        "forecast_observed_at_utc": observed_at,
        "game_time_seconds": forecast_record.get("game_time_seconds"),
        "model_trained_at_utc": forecast_record.get("trained_at_utc"),
        "forecast_type": forecast_record.get("forecast_type"),
        "radiant_team": forecast_record.get("radiant_team"),
        "dire_team": forecast_record.get("dire_team"),
        "radiant_win_probability": forecast_record.get("radiant_win_probability"),
        "dire_win_probability": forecast_record.get("dire_win_probability"),
    }
    if forecast_status != "CALIBRATED":
        return {
            **base,
            "status": "FORECAST_WITHHELD",
            "reason": "The system recorded a map observation, but the calibrated model did not issue a numeric probability.",
            "accuracy_scored": False,
        }

    radiant_probability = forecast_record.get("radiant_win_probability")
    dire_probability = forecast_record.get("dire_win_probability")
    if (
        isinstance(radiant_probability, bool)
        or isinstance(dire_probability, bool)
        or not isinstance(radiant_probability, (int, float))
        or not isinstance(dire_probability, (int, float))
        or not math.isfinite(float(radiant_probability))
        or not math.isfinite(float(dire_probability))
        or not 0.0 <= float(radiant_probability) <= 1.0
        or not 0.0 <= float(dire_probability) <= 1.0
        or not math.isclose(
            float(radiant_probability) + float(dire_probability),
            1.0,
            rel_tol=0.0,
            abs_tol=0.01,
        )
    ):
        return {
            **base,
            "status": "INVALID_ARCHIVED_FORECAST",
            "reason": "Archived forecast does not contain a valid probability pair.",
            "accuracy_scored": False,
        }

    radiant = (map_record or {}).get("radiant_team")
    dire = (map_record or {}).get("dire_team")
    if not radiant or not dire:
        teams = (map_record or {}).get("teams") or []
        radiant = radiant or (teams[0] if len(teams) > 0 else None)
        dire = dire or (teams[1] if len(teams) > 1 else None)
    if (
        _team_key(radiant) != _team_key(forecast_record.get("radiant_team"))
        or _team_key(dire) != _team_key(forecast_record.get("dire_team"))
    ):
        return {
            **base,
            "status": "FORECAST_IDENTITY_MISMATCH",
            "result_radiant_team": radiant,
            "result_dire_team": dire,
            "reason": "Map ID exists, but team sides do not match the archived forecast; scoring is blocked.",
            "accuracy_scored": False,
        }

    radiant_win = (map_record or {}).get("radiant_win")
    if not isinstance(radiant_win, bool):
        return {
            **base,
            "status": "RESULT_NOT_CONFIRMED",
            "reason": "The map result does not contain a confirmed Radiant win/loss value.",
            "accuracy_scored": False,
        }

    p_radiant = float(radiant_probability)
    p_dire = float(dire_probability)
    actual_winner = radiant if radiant_win else dire
    if p_radiant > 0.5:
        predicted_winner = radiant
    elif p_radiant < 0.5:
        predicted_winner = dire
    else:
        predicted_winner = None
    actual_probability = p_radiant if radiant_win else p_dire
    target = 1.0 if radiant_win else 0.0
    return {
        **base,
        "status": "AUDITABLE",
        "predicted_winner": predicted_winner,
        "actual_winner": actual_winner,
        "correct": (predicted_winner == actual_winner) if predicted_winner else None,
        "actual_outcome_probability": round(actual_probability, 8),
        "brier_score": round((p_radiant - target) ** 2, 8),
        "log_loss": round(-math.log(max(1e-12, actual_probability)), 8),
        "accuracy_scored": True,
        "reason": "Scored against the first archived calibrated probability for this exact map ID.",
    )


def format_map_audit_caption(audit):
    """Produce a truthful human-readable audit summary for a Telegram result."""
    if not isinstance(audit, dict):
        return "⚠️ Аудит не выполнен: статус аудита отсутствует."
    status = audit.get("status")
    if status == "AUDITABLE":
        verdict = "✅ ПОПАДАНИЕ" if audit.get("correct") is True else (
            "❌ ПРОМАХ" if audit.get("correct") is False else "➖ БЕЗ НАПРАВЛЕНИЯ"
        )
        return (
            f"📊 Архивная оценка: Radiant {float(audit['radiant_win_probability']):.1%} / "
            f"Dire {float(audit['dire_win_probability']):.1%}\n"
            f"🕒 Снимок на {round(float(audit.get('game_time_seconds') or 0) / 60, 1):.1f} мин игры\n"
            f"🎯 Прогноз: {audit.get('predicted_winner') or 'без перевеса'} · "
            f"факт: {audit.get('actual_winner')} · {verdict}\n"
            f"📉 Brier: {audit.get('brier_score')} · LogLoss: {audit.get('log_loss')}"
        )
    if status == "FORECAST_WITHHELD":
        return (
            "⏸ Численный прогноз не выдавался: модель или входные данные не прошли контроль. "
            f"Статус: {audit.get('forecast_status')}."
        )
    if status == "FORECAST_IDENTITY_MISMATCH":
        return "⚠️ Прогноз по Map ID найден, но стороны команд не совпали. Оценка точности заблокирована."
    if status == "NO_ARCHIVED_FORECAST":
        return (
            "⚠️ Архивного прогноза по этому Map ID нет. Нельзя подтвердить, что оценка была сохранена; "
            "ретроспективный пересчёт не выдаётся за исходный прогноз."
        )
    return f"⚠️ Аудит не выполнен: {audit.get('reason') or status or 'UNKNOWN'}."
