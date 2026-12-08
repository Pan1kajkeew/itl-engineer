from __future__ import annotations

import json
import os
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from .quality import parse_time
from .scheduler_health import FALLBACK_DISPATCH_EVENT
from .scheduler_remote import get_render_snapshot_health

DEFAULT_REPOSITORY = "Pan1kajkeew/itl-engineer"
DEFAULT_WORKFLOW_ID = "439535751"
DEFAULT_STALE_AFTER_SECONDS = 420
DEFAULT_RETRY_COOLDOWN_SECONDS = 300
DEFAULT_CHECK_INTERVAL_SECONDS = 60
DEFAULT_API_TIMEOUT_SECONDS = 15
ACTIVE_STATUSES = {"queued", "in_progress", "waiting", "requested", "pending"}


def _positive_int(value, default, maximum=86400):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return min(maximum, parsed) if parsed > 0 else default


def _now_utc(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    parsed = parse_time(value)
    if parsed is None:
        raise ValueError("now must be a valid ISO-8601 timestamp")
    return parsed


def _timestamp(row, *, completed=False):
    if not isinstance(row, dict):
        return None
    if completed:
        if row.get("status") != "completed":
            return None
        return parse_time(row.get("completed_at")) or parse_time(row.get("updated_at"))
    return parse_time(row.get("created_at"))


def _api_request(url, token, opener, *, method="GET", payload=None, timeout=DEFAULT_API_TIMEOUT_SECONDS):
    data = None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Dota2ty-Render-Schedule-Watchdog",
    }
    if payload is not None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    response_context = opener(request, timeout=timeout)
    with response_context as response:
        raw = response.read()
    if not raw:
        return {}
    decoded = json.loads(raw.decode("utf-8"))
    if not isinstance(decoded, dict):
        raise ValueError("GitHub API returned a non-object response")
    return decoded


def _validate_config(env):
    repository = str(env.get("DOTA2_SCHEDULER_REPOSITORY", DEFAULT_REPOSITORY)).strip()
    parts = repository.split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError("DOTA2_SCHEDULER_REPOSITORY must be owner/repository")
    workflow_id = str(env.get("DOTA2_SCHEDULER_WORKFLOW_ID", DEFAULT_WORKFLOW_ID)).strip()
    if not workflow_id.isdigit():
        raise ValueError("DOTA2_SCHEDULER_WORKFLOW_ID must be numeric")
    token = str(
        env.get("DOTA2_SCHEDULER_GITHUB_TOKEN") or env.get("GITHUB_TOKEN") or ""
    ).strip()
    if not token:
        raise RuntimeError("DOTA2_SCHEDULER_GITHUB_TOKEN is not configured")
    return repository, workflow_id, token


def _fetch_event_runs(repository, workflow_id, token, event, opener, timeout):
    query = urllib.parse.urlencode({"event": event, "per_page": 100, "page": 1})
    url = (
        f"https://api.github.com/repos/{repository}/actions/workflows/"
        f"{workflow_id}/runs?{query}"
    )
    payload = _api_request(url, token, opener, timeout=timeout)
    rows = payload.get("workflow_runs")
    if not isinstance(rows, list):
        raise ValueError("GitHub Actions API returned an invalid workflow run list")
    return rows


def check_scheduler_watchdog(now=None, environ=None, opener=None):
    """Dispatch a recovery cycle only when native schedule and prior recovery are stale."""
    env = os.environ if environ is None else environ
    repository, workflow_id, token = _validate_config(env)
    captured = _now_utc(now)
    stale_after = _positive_int(
        env.get("DOTA2_SCHEDULER_STALE_AFTER_SECONDS"),
        DEFAULT_STALE_AFTER_SECONDS,
        maximum=3600,
    )
    retry_cooldown = _positive_int(
        env.get("DOTA2_SCHEDULER_RETRY_COOLDOWN_SECONDS"),
        DEFAULT_RETRY_COOLDOWN_SECONDS,
        maximum=3600,
    )
    try:
        timeout = max(3, min(30, int(env.get(
            "DOTA2_SCHEDULER_API_TIMEOUT_SECONDS", DEFAULT_API_TIMEOUT_SECONDS
        ))))
    except (TypeError, ValueError):
        timeout = DEFAULT_API_TIMEOUT_SECONDS
    fetch = opener or urllib.request.urlopen

    schedule_runs = _fetch_event_runs(
        repository, workflow_id, token, "schedule", fetch, timeout
    )
    fallback_runs = _fetch_event_runs(
        repository, workflow_id, token, "repository_dispatch", fetch, timeout
    )
    fallback_runs = [
        row for row in fallback_runs
        if isinstance(row, dict)
        and str(row.get("event") or "").lower() == "repository_dispatch"
    ]
    relevant_runs = schedule_runs + fallback_runs

    try:
        snapshot_interval = max(
            60, int(env.get("DOTA2_SNAPSHOT_INTERVAL_SECONDS", "300"))
        )
    except (TypeError, ValueError):
        snapshot_interval = 300
    try:
        configured_render_stale = int(
            env.get("DOTA2_RENDER_SNAPSHOT_STALE_AFTER_SECONDS", "0")
        )
    except (TypeError, ValueError):
        configured_render_stale = 0
    render_stale_after = (
        configured_render_stale
        if configured_render_stale > 0
        else max(420, snapshot_interval * 2 + 60)
    )
    render_snapshot = get_render_snapshot_health(
        captured,
        stale_after_seconds=render_stale_after,
    )

    active = [
        row for row in relevant_runs
        if isinstance(row, dict) and row.get("status") in ACTIVE_STATUSES
    ]
    if active:
        active.sort(
            key=lambda row: parse_time(row.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        current = active[0]
        return {
            "action": "skip",
            "reason": "collector_workflow_already_running_or_queued",
            "active_run_id": str(current.get("id")) if current.get("id") else None,
            "active_run_event": current.get("event"),
        }

    successes = [
        row for row in relevant_runs
        if isinstance(row, dict)
        and row.get("status") == "completed"
        and row.get("conclusion") == "success"
        and _timestamp(row, completed=True) is not None
    ]
    successes.sort(key=lambda row: _timestamp(row, completed=True), reverse=True)
    latest_success = successes[0] if successes else None
    last_success_at = _timestamp(latest_success, completed=True) if latest_success else None
    age_seconds = (
        max(0, int((captured - last_success_at).total_seconds()))
        if last_success_at is not None else None
    )

    fallback_attempts = [
        row for row in fallback_runs if _timestamp(row) is not None
    ]
    fallback_attempts.sort(key=_timestamp, reverse=True)
    latest_fallback = fallback_attempts[0] if fallback_attempts else None
    last_fallback_attempt_at = _timestamp(latest_fallback) if latest_fallback else None

    if render_snapshot.get("status") == "FRESH":
        return {
            "action": "healthy",
            "reason": "render_persistent_snapshot_fresh",
            "effective_cadence_source": "render_snapshot",
            "render_snapshot": render_snapshot,
            "last_successful_run_id": str(latest_success.get("id")) if latest_success and latest_success.get("id") else None,
            "last_successful_run_event": latest_success.get("event") if latest_success else None,
            "last_successful_run_at_utc": (
                last_success_at.isoformat().replace("+00:00", "Z")
                if last_success_at else None
            ),
            "age_seconds": render_snapshot.get("age_seconds"),
            "stale_after_seconds": render_stale_after,
        }

    if age_seconds is not None and age_seconds <= stale_after:
        return {
            "action": "healthy",
            "reason": "recent_successful_github_actions_cycle",
            "effective_cadence_source": latest_success.get("event"),
            "render_snapshot": render_snapshot,
            "last_successful_run_id": str(latest_success.get("id")) if latest_success.get("id") else None,
            "last_successful_run_event": latest_success.get("event"),
            "last_successful_run_at_utc": last_success_at.isoformat().replace("+00:00", "Z"),
            "age_seconds": age_seconds,
            "stale_after_seconds": stale_after,
        }

    fallback_attempt_age = (
        max(0, int((captured - last_fallback_attempt_at).total_seconds()))
        if last_fallback_attempt_at is not None else None
    )
    if fallback_attempt_age is not None and fallback_attempt_age < retry_cooldown:
        return {
            "action": "skip",
            "reason": "fallback_retry_cooldown",
            "render_snapshot": render_snapshot,
            "last_fallback_run_id": (
                str(latest_fallback.get("id")) if latest_fallback and latest_fallback.get("id") else None
            ),
            "fallback_attempt_age_seconds": fallback_attempt_age,
            "retry_cooldown_seconds": retry_cooldown,
            "last_successful_run_at_utc": (
                last_success_at.isoformat().replace("+00:00", "Z") if last_success_at else None
            ),
            "age_seconds": age_seconds,
            "stale_after_seconds": stale_after,
        }

    schedule_attempts = [
        row for row in schedule_runs
        if isinstance(row, dict) and _timestamp(row) is not None
    ]
    schedule_attempts.sort(key=_timestamp, reverse=True)
    latest_schedule = schedule_attempts[0] if schedule_attempts else None
    dispatch_payload = {
        "event_type": FALLBACK_DISPATCH_EVENT,
        "client_payload": {
            "requested_at_utc": captured.isoformat().replace("+00:00", "Z"),
            "reason": "render_snapshot_and_github_actions_cycle_stale",
            "render_snapshot": render_snapshot,
            "last_successful_run_id": (
                str(latest_success.get("id"))
                if latest_success and latest_success.get("id") else None
            ),
            "last_successful_run_at_utc": (
                last_success_at.isoformat().replace("+00:00", "Z") if last_success_at else None
            ),
            "latest_native_schedule_run_id": (
                str(latest_schedule.get("id"))
                if latest_schedule and latest_schedule.get("id") else None
            ),
            "watchdog": "render-background-worker",
            "render_snapshot_id": render_snapshot.get("snapshot_id"),
            "render_snapshot_at_utc": render_snapshot.get("captured_at_utc"),
            "render_snapshot_age_seconds": render_snapshot.get("age_seconds"),
        },
    }
    _api_request(
        f"https://api.github.com/repos/{repository}/dispatches",
        token,
        fetch,
        method="POST",
        payload=dispatch_payload,
        timeout=timeout,
    )
    return {
        "action": "dispatched",
        "reason": "render_snapshot_and_github_actions_cycle_stale",
        "render_snapshot": render_snapshot,
        "event_type": FALLBACK_DISPATCH_EVENT,
        "last_successful_run_id": (
            str(latest_success.get("id"))
            if latest_success and latest_success.get("id") else None
        ),
        "last_successful_run_at_utc": (
            last_success_at.isoformat().replace("+00:00", "Z") if last_success_at else None
        ),
        "age_seconds": age_seconds,
        "stale_after_seconds": stale_after,
        "retry_cooldown_seconds": retry_cooldown,
    }


def _watchdog_loop(stop_event):
    while not stop_event.is_set():
        try:
            result = check_scheduler_watchdog()
            print("DOTA2 SCHEDULE WATCHDOG:", json.dumps(result, ensure_ascii=False))
        except Exception as exc:
            # A watchdog failure must never stop the Telegram worker.
            print("DOTA2 SCHEDULE WATCHDOG ERROR:", type(exc).__name__)
        stop_event.wait(_positive_int(
            os.getenv("DOTA2_SCHEDULER_WATCHDOG_INTERVAL_SECONDS"),
            DEFAULT_CHECK_INTERVAL_SECONDS,
            maximum=600,
        ))


def start_watchdog_thread(stop_event):
    """Start the independent schedule monitor inside the existing Render worker."""
    if not str(
        os.getenv("DOTA2_SCHEDULER_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN") or ""
    ).strip():
        print(
            "DOTA2 SCHEDULE WATCHDOG DISABLED: "
            "DOTA2_SCHEDULER_GITHUB_TOKEN is not configured"
        )
        return None
    thread = threading.Thread(
        target=_watchdog_loop,
        args=(stop_event,),
        name="dota2-schedule-watchdog",
        daemon=True,
    )
    thread.start()
    return thread
