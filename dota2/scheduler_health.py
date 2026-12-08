from __future__ import annotations

import os
from .quality import parse_time

# Kept for backwards compatibility with existing encrypted runtime-state artifacts.
LAST_SUCCESSFUL_SCHEDULE_KEY = "github_actions_last_successful_scheduled_cycle_at_utc"
LAST_SUCCESSFUL_PIPELINE_KEY = LAST_SUCCESSFUL_SCHEDULE_KEY
LAST_SUCCESSFUL_TRIGGER_EVENT_KEY = "github_actions_last_successful_trigger_event"
LAST_SUCCESSFUL_TRIGGER_ACTION_KEY = "github_actions_last_successful_trigger_action"
FALLBACK_DISPATCH_EVENT = "dota2-schedule-fallback"
DEFAULT_INTERVAL_SECONDS = 300
DEFAULT_GRACE_INTERVALS = 3


def _positive_int(value, default):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def evaluate_scheduler_health(
    last_successful_run_at,
    captured_at,
    *,
    trigger_event="unknown",
    trigger_action=None,
    run_id=None,
    run_number=None,
    expected_interval_seconds=DEFAULT_INTERVAL_SECONDS,
    grace_intervals=DEFAULT_GRACE_INTERVALS,
):
    """Classify successful collector cycles, separately from provider response health."""
    interval = _positive_int(expected_interval_seconds, DEFAULT_INTERVAL_SECONDS)
    grace = _positive_int(grace_intervals, DEFAULT_GRACE_INTERVALS)
    stale_after = interval * grace
    previous = parse_time(last_successful_run_at)
    captured = parse_time(captured_at)
    age = None if previous is None or captured is None else int(
        (captured - previous).total_seconds()
    )

    if previous is None:
        status, reason = "UNKNOWN", "NO_SUCCESSFUL_COLLECTOR_CYCLE_RECORDED"
    elif captured is None:
        status, reason = "UNKNOWN", "INVALID_CAPTURE_TIMESTAMP"
    elif age < -5:
        status, reason = "UNKNOWN", "LAST_SUCCESS_AFTER_CAPTURE_TIME"
    elif age > stale_after:
        status, reason = "STALE", "COLLECTOR_CYCLE_GAP_EXCEEDED"
    else:
        status, reason = "FRESH", "LAST_SUCCESS_WITHIN_ALLOWED_GAP"

    missed = None if age is None or age < 0 else max(
        0, (age + interval - 1) // interval - 1
    )
    trigger = str(trigger_event or "unknown").strip().lower() or "unknown"
    action = str(trigger_action or "").strip() or None
    is_fallback = trigger == "repository_dispatch" and action == FALLBACK_DISPATCH_EVENT
    return {
        "status": status,
        "reason_code": reason,
        "observed_trigger": trigger,
        "observed_trigger_action": action,
        "current_run_is_schedule": trigger == "schedule",
        "current_run_is_fallback": is_fallback,
        "current_run_id": str(run_id) if run_id else None,
        "current_run_number": str(run_number) if run_number else None,
        "expected_interval_seconds": interval,
        "grace_intervals": grace,
        "stale_after_seconds": stale_after,
        "last_successful_run_at_utc": (
            previous.isoformat().replace("+00:00", "Z") if previous else None
        ),
        "age_seconds": max(0, age) if age is not None else None,
        "estimated_missed_intervals": missed,
        "source_health_is_independent": True,
        "diagnostic_scope": "GITHUB_ACTIONS_COLLECTOR_CADENCE",
        "note": (
            "Collector cadence uses successful native schedule or approved fallback "
            "dispatch cycles. Native schedule health is reported separately; provider "
            "response status and record counts are evaluated independently."
        ),
    }


def build_scheduler_health(store, captured_at, environ=None):
    """Build cadence diagnostic from restored state and this Actions run metadata."""
    env = os.environ if environ is None else environ
    result = evaluate_scheduler_health(
        store.get_state(LAST_SUCCESSFUL_PIPELINE_KEY),
        captured_at,
        trigger_event=env.get("GITHUB_EVENT_NAME", "local"),
        trigger_action=env.get("GITHUB_EVENT_ACTION"),
        run_id=env.get("GITHUB_RUN_ID"),
        run_number=env.get("GITHUB_RUN_NUMBER"),
        expected_interval_seconds=env.get(
            "DOTA2_SCHEDULE_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS
        ),
        grace_intervals=env.get(
            "DOTA2_SCHEDULE_GRACE_INTERVALS", DEFAULT_GRACE_INTERVALS
        ),
    )
    result["last_successful_trigger_event"] = store.get_state(
        LAST_SUCCESSFUL_TRIGGER_EVENT_KEY
    )
    result["last_successful_trigger_action"] = store.get_state(
        LAST_SUCCESSFUL_TRIGGER_ACTION_KEY
    )
    return result


def record_successful_collector_cycle(
    store, completed_at, trigger_event, trigger_action=None
):
    """Persist only native schedule or the explicitly approved recovery dispatch."""
    event = str(trigger_event or "").strip().lower()
    action = str(trigger_action or "").strip() or None
    allowed = event == "schedule" or (
        event == "repository_dispatch" and action == FALLBACK_DISPATCH_EVENT
    )
    if not allowed:
        return False
    completed = parse_time(completed_at)
    if completed is None:
        return False
    store.set_state(
        LAST_SUCCESSFUL_PIPELINE_KEY,
        completed.isoformat().replace("+00:00", "Z"),
    )
    store.set_state(LAST_SUCCESSFUL_TRIGGER_EVENT_KEY, event)
    store.set_state(LAST_SUCCESSFUL_TRIGGER_ACTION_KEY, action)
    return True


def record_successful_scheduled_run(store, completed_at, trigger_event):
    """Backward-compatible helper: only a native schedule event is accepted."""
    return record_successful_collector_cycle(store, completed_at, trigger_event)
