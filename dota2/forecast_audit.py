from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite


def _map_start_utc(map_record: dict) -> str | None:
    value = map_record.get("start_time")
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        stamp = int(value)
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()


def audit_map_forecast(store, map_record: dict) -> dict:
    """Audit the stored evidence for a map without reconstructing a prediction after its result."""
    map_id = str(map_record.get("map_id") or map_record.get("match_id") or "").strip()
    if not map_id:
        return {
            "status": "NO_EXACT_MAP_ID",
            "timing": "UNKNOWN",
            "prediction_available": False,
            "reason": "The result record has no exact map ID to match against forecast observations.",
        }

    archived = store.find_map_forecast(
        map_id,
        map_start_utc=_map_start_utc(map_record),
    )
    if not archived:
        return {
            "status": "NO_FORECAST_OBSERVATION_ARCHIVED",
            "timing": "NOT_FOUND",
            "prediction_available": False,
            "reason": (
                "No forecast observation for this exact map ID was saved before the result. "
                "This is a missing pre-match capture; a prediction will not be reconstructed from the outcome."
            ),
            "observations_found": 0,
        }

    forecast = archived.get("forecast") or {}
    timing = archived.get("timing", "TIMING_UNKNOWN")
    status = forecast.get("status", "UNKNOWN")
    radiant_probability = forecast.get("radiant_win_probability")
    dire_probability = forecast.get("dire_win_probability")
    has_numeric_pair = (
        isinstance(radiant_probability, (int, float))
        and not isinstance(radiant_probability, bool)
        and isfinite(float(radiant_probability))
        and 0.0 < float(radiant_probability) < 1.0
        and isinstance(dire_probability, (int, float))
        and not isinstance(dire_probability, bool)
        and isfinite(float(dire_probability))
        and 0.0 < float(dire_probability) < 1.0
        and abs(float(radiant_probability) + float(dire_probability) - 1.0) <= 1e-6
    )

    base = {
        "timing": timing,
        "forecast_status": status,
        "captured_at_utc": archived.get("captured_at_utc"),
        "observations_found": archived.get("observations_found", 0),
        "radiant_team": forecast.get("radiant_team"),
        "dire_team": forecast.get("dire_team"),
        "game_time_seconds": forecast.get("game_time_seconds"),
        "probability": (
            {"radiant": radiant_probability, "dire": dire_probability}
            if has_numeric_pair else None
        ),
        "prediction_available": False,
    }

    if timing == "AFTER_MAP_START":
        return {
            **base,
            "status": "POST_START_BASELINE_ONLY",
            "reason": (
                "An observation exists, but it was captured after the map start. "
                "It is not a pre-match prediction and is excluded from pre-match accuracy scoring."
            ),
        }

    if timing == "BEFORE_MAP_START" and status == "CALIBRATED" and has_numeric_pair:
        return {
            **base,
            "status": "PREMATCH_FORECAST_FOUND",
            "prediction_available": True,
            "reason": "An exact-map calibrated forecast was archived before map start.",
        }

    if timing == "BEFORE_MAP_START":
        return {
            **base,
            "status": "PREMATCH_ATTEMPT_BLOCKED",
            "reason": (
                "A pre-start observation was saved, but its model status did not authorize "
                "a numeric calibrated probability."
            ),
        }

    return {
        **base,
        "status": "FORECAST_TIMING_UNVERIFIED",
        "reason": (
            "A forecast observation exists, but there is no reliable map-start timestamp "
            "to prove it was captured before the result began."
        ),
    }
