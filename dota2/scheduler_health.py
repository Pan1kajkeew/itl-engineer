from __future__ import annotations

import os
from datetime import datetime, timezone

from .quality import parse_time

LAST_SUCCESSFUL_SCHEDULE_KEY = "github_actions_last_successful_scheduled_cycle_at_utc"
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
    run_id=None,
    run_number=None,
    expected_interval_seconds=DEFAULT_INTERVAL_SECONDS,
    grace_intervals=DEFAULT_GRACE_INTERVALS,
):
    """Classify the last successful scheduled collector cycle, independently of provider responses."""
    interval = _positive_int(expected_interval_seconds, DEFAULT_INTERVAL_SECONDS)
    grace = _positive_int(grace_intervals, DEFAULT_GRACE_INTERVALS)
    stale_after = interval * grace
    previous = parse_time(last_successful_run_at)
    captured = parse_time(captured_at)
    age = None if previous is None or captured is None else int(
        (captured - previous).total_seconds()
    )

    if previous is None:
        status = "UNKNOWN"
        reason = "NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED"
    elif captured is None:
        status = "UNKNOWN"
        reason = "INVALID_CAPTURE_TIMESTAMP"
    elif age < -5:
        status = "UNKNOWN"
        reason = "LAST_SUCCESS_AFTER_CAPTURE_TIME"
    elif age > stale_after:
        status = "STALE"
        reason = "SCHEDULE_GAP_EXCEEDED"
    else:
        status = "FRESH"
        reason = "LAST_SUCCESS_WITHIN_ALLOWED_GAP"

    # Count completed schedule opportunities that have passed, excluding
    # the currently due/in-progress interval. Ceil is required for partial
    # intervals: at 5m01s one five-minute opportunity has already been missed.
    missed = None if age is None or age < 0 else max(
        0, (age + interval - 1) // interval - 1
    )
    trigger = str(trigger_event or "unknown").strip().lower() or "unknown"
    return {
        "status": status,
        "reason_code": reason,
        "observed_trigger": trigger,
        "current_run_is_schedule": trigger == "schedule",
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
        "diagnostic_scope": "GITHUB_ACTIONS_SCHEDULE_ONLY",
        "note": (
            "Scheduler cadence is evaluated from successful schedule-triggered cycles. "
            "Provider response status and record counts are evaluated separately; an empty "
            "successful provider response does not prove a scheduler gap."
        ),
    }


def build_scheduler_health(store, captured_at, environ=None):
    """Build the scheduler diagnostic from persisted state and GitHub Actions metadata."""
    env = os.environ if environ is None else environ
    return evaluate_scheduler_health(
        store.get_state(LAST_SUCCESSFUL_SCHEDULE_KEY),
        captured_at,
        trigger_event=env.get("GITHUB_EVENT_NAME", "local"),
        run_id=env.get("GITHUB_RUN_ID"),
        run_number=env.get("GITHUB_RUN_NUMBER"),
        expected_interval_seconds=env.get(
            "DOTA2_SCHEDULE_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS
        ),
        grace_intervals=env.get(
            "DOTA2_SCHEDULE_GRACE_INTERVALS", DEFAULT_GRACE_INTERVALS
        ),
    )


def record_successful_scheduled_run(store, completed_at, trigger_event):
    """Persist only successful schedule events; push/manual runs must not reset scheduler age."""
    if str(trigger_event or "").strip().lower() != "schedule":
        return False
    completed = parse_time(completed_at)
    if completed is None:
        return False
    store.set_state(
        LAST_SUCCESSFUL_SCHEDULE_KEY,
        completed.isoformat().replace("+00:00", "Z"),
    )
    return True
