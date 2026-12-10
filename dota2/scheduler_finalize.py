from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .quality import parse_time
from .scheduler_health import (
    FALLBACK_DISPATCH_EVENT,
    record_successful_collector_cycle,
)
from .store import Store


def _supported_trigger(env):
    event = str(env.get("GITHUB_EVENT_NAME") or "").strip().lower()
    action = str(env.get("GITHUB_EVENT_ACTION") or "").strip()
    if event == "schedule":
        return "native_schedule"
    if event == "repository_dispatch" and action == FALLBACK_DISPATCH_EVENT:
        return "fallback_dispatch"
    return None


def _finalized_scheduler_fields(scheduler, timestamp, environ):
    """Stamp the exact published run as the latest successful cadence heartbeat."""
    completed = parse_time(timestamp)
    if completed is None:
        raise RuntimeError("Successful collector timestamp is invalid")
    completed_at_utc = completed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    env = environ
    event = str(env.get("GITHUB_EVENT_NAME") or "").strip().lower()
    action = str(env.get("GITHUB_EVENT_ACTION") or "").strip() or None
    run_id = str(env.get("GITHUB_RUN_ID") or "").strip()
    run_number = str(env.get("GITHUB_RUN_NUMBER") or "").strip() or None
    result = dict(scheduler)
    result.update({
        "status": "FRESH",
        "reason_code": "LAST_SUCCESS_WITHIN_ALLOWED_GAP",
        "observed_trigger": event,
        "observed_trigger_action": action,
        "current_run_is_schedule": event == "schedule",
        "current_run_is_fallback": (
            event == "repository_dispatch" and action == FALLBACK_DISPATCH_EVENT
        ),
        "current_run_id": run_id,
        "current_run_number": run_number,
        "last_successful_run_at_utc": completed_at_utc,
        "last_successful_run_id": run_id,
        "last_successful_run_number": run_number,
        "last_successful_run_event": event,
        "last_successful_trigger_event": event,
        "last_successful_trigger_action": action,
        "effective_cadence_source": event,
        "age_seconds": 0,
        "estimated_missed_intervals": 0,
    })
    if event == "schedule":
        result.update({
            "native_schedule_status": "FRESH",
            "native_schedule_reason_code": "CURRENT_RUN_COMPLETED_SUCCESSFULLY",
            "native_schedule_age_seconds": 0,
            "last_successful_schedule_run_at_utc": completed_at_utc,
            "last_successful_schedule_run_id": run_id,
            "latest_schedule_run_id": run_id,
            "latest_schedule_run_number": run_number,
            "latest_schedule_run_status": "completed",
            "latest_schedule_run_conclusion": "success",
            "latest_schedule_run_completed_at": completed_at_utc,
        })
    elif event == "repository_dispatch" and action == FALLBACK_DISPATCH_EVENT:
        result.update({
            "fallback_dispatch_status": "FRESH",
            "fallback_dispatch_reason_code": "CURRENT_RUN_COMPLETED_SUCCESSFULLY",
            "fallback_dispatch_age_seconds": 0,
            "last_successful_fallback_run_at_utc": completed_at_utc,
            "last_successful_fallback_run_id": run_id,
            "latest_fallback_run_id": run_id,
            "latest_fallback_run_number": run_number,
            "latest_fallback_run_status": "completed",
            "latest_fallback_run_conclusion": "success",
            "latest_fallback_run_completed_at": completed_at_utc,
        })
    return result


def _update_published_snapshot_scheduler(snapshot, timestamp, environ):
    """Update heartbeat only after the exact snapshot has been published and verified."""
    scheduler = snapshot.get("scheduler_health")
    if not isinstance(scheduler, dict):
        source_health = snapshot.get("source_health")
        scheduler = (
            source_health.get("GitHubActionsScheduler")
            if isinstance(source_health, dict) else None
        )
    if not isinstance(scheduler, dict):
        raise RuntimeError("Published snapshot has no scheduler health metadata")

    finalized = _finalized_scheduler_fields(scheduler, timestamp, environ)
    snapshot["scheduler_health"] = finalized
    source_health = snapshot.get("source_health")
    if isinstance(source_health, dict):
        source_row = source_health.get("GitHubActionsScheduler")
        if isinstance(source_row, dict):
            source_health["GitHubActionsScheduler"] = _finalized_scheduler_fields(
                source_row, timestamp, environ
            )
    return snapshot


def finalize_scheduled_cycle(
    store=None,
    save_state=None,
    restore_state=None,
    environ=None,
    completed_at=None,
    snapshot_path=None,
):
    """Persist a successful collector cycle only after snapshot publication."""
    env = os.environ if environ is None else environ
    trigger_kind = _supported_trigger(env)
    if trigger_kind is None:
        return False

    event = str(env.get("GITHUB_EVENT_NAME") or "").strip().lower()
    action = str(env.get("GITHUB_EVENT_ACTION") or "").strip() or None
    run_id = str(env.get("GITHUB_RUN_ID") or "").strip()
    if not run_id:
        raise RuntimeError("GITHUB_RUN_ID is required to verify the published snapshot")

    latest_path = Path(
        snapshot_path or (Path(env.get("OUTPUT_DIR", "dota2/output")) / "latest.json")
    )
    try:
        snapshot = json.loads(latest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("Published Dota2ty snapshot is missing or invalid") from exc
    if not isinstance(snapshot, dict):
        raise RuntimeError("Published Dota2ty snapshot must be a JSON object")

    scheduler = snapshot.get("scheduler_health")
    if not isinstance(scheduler, dict):
        source_health = snapshot.get("source_health")
        scheduler = (
            source_health.get("GitHubActionsScheduler")
            if isinstance(source_health, dict) else None
        )
    if not isinstance(scheduler, dict):
        raise RuntimeError("Published snapshot has no scheduler health metadata")
    if str(scheduler.get("current_run_id") or "") != run_id:
        raise RuntimeError("Published snapshot does not belong to this GitHub Actions run")
    if trigger_kind == "native_schedule" and scheduler.get("current_run_is_schedule") is not True:
        raise RuntimeError("Published snapshot is not marked as a schedule-triggered run")
    if trigger_kind == "fallback_dispatch" and (
        scheduler.get("current_run_is_fallback") is not True
        or scheduler.get("observed_trigger") != "repository_dispatch"
        or scheduler.get("observed_trigger_action") != FALLBACK_DISPATCH_EVENT
    ):
        raise RuntimeError("Published snapshot is not marked as the approved fallback dispatch")
    if parse_time(snapshot.get("captured_at_utc")) is None:
        raise RuntimeError("Published snapshot has no valid captured_at_utc timestamp")

    timestamp = completed_at or datetime.now(timezone.utc).isoformat()
    state = store
    if state is None:
        restore = restore_state
        if restore is None:
            from .github_runner import restore_local_runtime_state_artifact
            restore = restore_local_runtime_state_artifact
        restore()
        state = Store()

    if not record_successful_collector_cycle(state, timestamp, event, action):
        raise RuntimeError("Could not persist a valid successful collector cycle timestamp")

    # The first publication has been verified against this run ID. Stamp the
    # successful heartbeat into the canonical file so the post-finalizer
    # publication can immediately expose current scheduler freshness.
    snapshot = _update_published_snapshot_scheduler(snapshot, timestamp, env)
    latest_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    saver = save_state
    if saver is None:
        from .github_runner import save_runtime_state
        saver = save_runtime_state
    # The encrypted artifact uploaded by the workflow carries this timestamp
    # across the next scheduled or recovery runner restart.
    saver()
    print("DOTA2 COLLECTOR CYCLE FINALIZED:", trigger_kind, "|", timestamp)
    return True


def main():
    finalize_scheduled_cycle()


if __name__ == "__main__":
    main()
