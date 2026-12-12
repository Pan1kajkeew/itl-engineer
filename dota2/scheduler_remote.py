from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from .collector_deadline import current_deadline
from .providers.http import read_response_body

from .quality import parse_time
from .scheduler_health import evaluate_scheduler_health
from .store import Store


DEFAULT_REPOSITORY = "Pan1kajkeew/itl-engineer"
DEFAULT_WORKFLOW_ID = "439535751"
DEFAULT_CACHE_SECONDS = 300
DEFAULT_TIMEOUT_SECONDS = 5

_CACHE_LOCK = threading.Lock()
_CACHE = {}


def _now_iso(now=None):
    if now is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc).isoformat()
    return str(now)


def get_render_snapshot_health(now=None, stale_after_seconds=None):
    """Read the persistent Render collector's latest snapshot independently of Actions."""
    if stale_after_seconds is None:
        try:
            snapshot_interval = max(60, int(os.getenv("DOTA2_SNAPSHOT_INTERVAL_SECONDS", "300")))
        except (TypeError, ValueError):
            snapshot_interval = 300
        try:
            configured_stale = int(os.getenv("DOTA2_RENDER_SNAPSHOT_STALE_AFTER_SECONDS", "0"))
        except (TypeError, ValueError):
            configured_stale = 0
        stale_after_seconds = configured_stale if configured_stale > 0 else max(420, snapshot_interval * 2 + 60)
    stale_after_seconds = max(1, int(stale_after_seconds))
    captured = parse_time(_now_iso(now))
    if captured is None:
        return {
            "status": "UNKNOWN",
            "reason_code": "INVALID_RENDER_HEALTH_CAPTURE_TIME",
            "snapshot_id": None,
            "captured_at_utc": None,
            "age_seconds": None,
        }
    try:
        latest = Store().latest_snapshot()
        if not latest:
            return {
                "status": "UNKNOWN",
                "reason_code": "NO_RENDER_SNAPSHOT_RECORDED",
                "snapshot_id": None,
                "captured_at_utc": None,
                "age_seconds": None,
            }
        _, payload_json = latest
        snapshot = json.loads(payload_json)
        captured_snapshot = parse_time(snapshot.get("captured_at_utc"))
        if captured_snapshot is None:
            raise ValueError("Render snapshot has no valid captured_at_utc")
        age = int((captured - captured_snapshot).total_seconds())
        if age < -5:
            status = "UNKNOWN"
            reason = "RENDER_SNAPSHOT_FROM_FUTURE"
        elif age > max(1, int(stale_after_seconds)):
            status = "STALE"
            reason = "RENDER_SNAPSHOT_GAP_EXCEEDED"
        else:
            status = "FRESH"
            reason = "RENDER_SNAPSHOT_WITHIN_ALLOWED_GAP"
        return {
            "status": status,
            "reason_code": reason,
            "snapshot_id": snapshot.get("snapshot_id"),
            "captured_at_utc": captured_snapshot.isoformat().replace("+00:00", "Z"),
            "age_seconds": max(0, age) if age >= 0 else None,
            "stale_after_seconds": max(1, int(stale_after_seconds)),
        }
    except Exception as exc:
        return {
            "status": "UNKNOWN",
            "reason_code": "RENDER_SNAPSHOT_LOOKUP_FAILED",
            "snapshot_id": None,
            "captured_at_utc": None,
            "age_seconds": None,
            "error_type": type(exc).__name__,
        }


def _unknown(now, reason, remote_status="ERROR", error_type=None):
    render_snapshot = get_render_snapshot_health(now)
    result = evaluate_scheduler_health(
        None,
        now,
        trigger_event="external-monitor",
    )
    result.update({
        "status": "UNKNOWN",
        "reason_code": reason,
        "render_snapshot": render_snapshot,
        "render_snapshot_status": render_snapshot.get("status", "UNKNOWN"),
        "authoritative_source": "GitHubActionsWorkflowRuns",
        "remote_lookup_status": remote_status,
        "remote_error_type": error_type,
        "latest_schedule_run_id": None,
        "latest_schedule_run_number": None,
        "latest_schedule_run_status": None,
        "latest_schedule_run_conclusion": None,
        "native_schedule_status": "UNKNOWN",
        "fallback_dispatch_status": "UNKNOWN",
        "effective_cadence_source": None,
    })
    return result


def _validate_config(repository, workflow_id):
    parts = str(repository or "").strip().split("/")
    if len(parts) != 2 or not all(
        re.fullmatch(r"[A-Za-z0-9_.-]+", part or "") for part in parts
    ):
        raise ValueError("DOTA2_SCHEDULER_REPOSITORY must be owner/repository")
    workflow = str(workflow_id or "").strip()
    if not re.fullmatch(r"[0-9]+", workflow):
        raise ValueError("DOTA2_SCHEDULER_WORKFLOW_ID must be numeric")
    return "/".join(parts), workflow


def _completed_at(row):
    """Return a completed run's timestamp across GitHub Actions API payload shapes.

    The Actions workflow-runs REST payload reliably exposes updated_at for a
    completed run, while completed_at is not present in every response shape.
    Never use updated_at for queued/in-progress runs.
    """
    if not isinstance(row, dict) or row.get("status") != "completed":
        return None
    return parse_time(row.get("completed_at")) or parse_time(row.get("updated_at"))


def _timestamp_utc(value):
    parsed = parse_time(value)
    return parsed.isoformat().replace("+00:00", "Z") if parsed else None


def _has_completed_successful_schedule(rows):
    return any(
        isinstance(row, dict)
        and str(row.get("event") or "").lower() == "schedule"
        and row.get("status") == "completed"
        and row.get("conclusion") == "success"
        and _completed_at(row) is not None
        for row in rows
    )


def _fetch_workflow_runs(repository, workflow_id, env, opener):
    encoded_repo = "/".join(urllib.parse.quote(part, safe="") for part in repository.split("/"))
    base_url = (
        f"https://api.github.com/repos/{encoded_repo}/actions/workflows/"
        f"{workflow_id}/runs"
    )
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Dota2ty-Scheduler-Health",
    }
    token = str(env.get("DOTA2_SCHEDULER_GITHUB_TOKEN") or env.get("GITHUB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = env.get("DOTA2_SCHEDULER_API_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
    try:
        timeout = max(1.0, min(15.0, float(timeout)))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SECONDS

    # Query the two accepted trigger classes separately so frequent push runs
    # cannot obscure native schedule or watchdog recovery history.
    rows = []
    seen_ids = set()
    for event in ("schedule", "repository_dispatch"):
        query = urllib.parse.urlencode({"event": event, "per_page": 100, "page": 1})
        request = urllib.request.Request(
            f"{base_url}?{query}", headers=headers, method="GET"
        )
        deadline = current_deadline()
        if deadline is not None:
            if deadline.remaining <= 0:
                raise TimeoutError("Collector execution deadline exhausted")
            request_timeout = min(timeout, deadline.remaining)
        else:
            request_timeout = timeout
        response_context = opener(request, timeout=request_timeout)
        with response_context as response:
            payload = json.loads(read_response_body(response, deadline).decode("utf-8"))
            if deadline is not None and deadline.exhausted:
                raise TimeoutError("Collector execution deadline exhausted")
        if not isinstance(payload, dict) or not isinstance(payload.get("workflow_runs"), list):
            raise ValueError("GitHub Actions API returned an invalid workflow run payload")
        for row in payload["workflow_runs"]:
            if not isinstance(row, dict):
                continue
            row_id = str(row.get("id") or "")
            if row_id and row_id in seen_ids:
                continue
            if row_id:
                seen_ids.add(row_id)
            rows.append(row)
    return rows


def _summarize_runs(rows):
    runs = [
        row for row in rows
        if isinstance(row, dict)
        and str(row.get("event") or "").lower() in {"schedule", "repository_dispatch"}
    ]
    schedule_runs = [row for row in runs if row.get("event") == "schedule"]
    fallback_runs = [row for row in runs if row.get("event") == "repository_dispatch"]

    def sort_created(items):
        return sorted(
            items,
            key=lambda row: parse_time(row.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )

    def last_success(items):
        successful = [
            row for row in items
            if row.get("status") == "completed"
            and row.get("conclusion") == "success"
            and _completed_at(row) is not None
        ]
        successful.sort(key=_completed_at, reverse=True)
        return successful[0] if successful else None

    schedule_runs = sort_created(schedule_runs)
    fallback_runs = sort_created(fallback_runs)
    latest_schedule = schedule_runs[0] if schedule_runs else None
    latest_fallback = fallback_runs[0] if fallback_runs else None
    last_schedule_success = last_success(schedule_runs)
    last_fallback_success = last_success(fallback_runs)
    effective = [
        row for row in (last_schedule_success, last_fallback_success) if row is not None
    ]
    effective.sort(key=_completed_at, reverse=True)
    last_successful = effective[0] if effective else None

    valid_schedule_created = [
        parse_time(row.get("created_at")) for row in schedule_runs
    ]
    valid_schedule_created = [value for value in valid_schedule_created if value is not None]
    oldest = min(valid_schedule_created) if valid_schedule_created else None

    return {
        "last_successful_run_at_utc": _timestamp_utc(_completed_at(last_successful)) if last_successful else None,
        "last_successful_run_id": (
            str(last_successful.get("id")) if last_successful and last_successful.get("id") else None
        ),
        "last_successful_run_number": last_successful.get("run_number") if last_successful else None,
        "last_successful_run_event": last_successful.get("event") if last_successful else None,
        "last_successful_schedule_run_at_utc": (
            _timestamp_utc(_completed_at(last_schedule_success)) if last_schedule_success else None
        ),
        "last_successful_schedule_run_id": (
            str(last_schedule_success.get("id")) if last_schedule_success and last_schedule_success.get("id") else None
        ),
        "last_successful_fallback_run_at_utc": (
            _timestamp_utc(_completed_at(last_fallback_success)) if last_fallback_success else None
        ),
        "last_successful_fallback_run_id": (
            str(last_fallback_success.get("id")) if last_fallback_success and last_fallback_success.get("id") else None
        ),
        "latest_schedule_run_id": str(latest_schedule.get("id")) if latest_schedule and latest_schedule.get("id") else None,
        "latest_schedule_run_number": latest_schedule.get("run_number") if latest_schedule else None,
        "latest_schedule_run_status": latest_schedule.get("status") if latest_schedule else None,
        "latest_schedule_run_conclusion": latest_schedule.get("conclusion") if latest_schedule else None,
        "latest_schedule_run_created_at": latest_schedule.get("created_at") if latest_schedule else None,
        "latest_schedule_run_completed_at": _timestamp_utc(_completed_at(latest_schedule)) if latest_schedule else None,
        "latest_schedule_run_updated_at": latest_schedule.get("updated_at") if latest_schedule else None,
        "latest_fallback_run_id": str(latest_fallback.get("id")) if latest_fallback and latest_fallback.get("id") else None,
        "latest_fallback_run_status": latest_fallback.get("status") if latest_fallback else None,
        "latest_fallback_run_conclusion": latest_fallback.get("conclusion") if latest_fallback else None,
        "latest_fallback_run_created_at": latest_fallback.get("created_at") if latest_fallback else None,
        "schedule_run_count_returned": len(schedule_runs),
        "fallback_run_count_returned": len(fallback_runs),
        "recent_history_window_full": len(schedule_runs) >= 100,
        "history_window_oldest_run_created_at_utc": (
            oldest.isoformat().replace("+00:00", "Z") if oldest else None
        ),
    }


def _classify(summary, now, cached=False):
    result = evaluate_scheduler_health(
        summary.get("last_successful_run_at_utc"),
        now,
        trigger_event="external-monitor",
        run_id=summary.get("last_successful_run_id"),
        run_number=summary.get("last_successful_run_number"),
    )
    native = evaluate_scheduler_health(
        summary.get("last_successful_schedule_run_at_utc"),
        now,
        trigger_event="native-schedule-monitor",
    )
    fallback = evaluate_scheduler_health(
        summary.get("last_successful_fallback_run_at_utc"),
        now,
        trigger_event="fallback-dispatch-monitor",
    )
    result.update(summary)
    render_snapshot = get_render_snapshot_health(now)
    result.update({
        "render_snapshot": render_snapshot,
        "render_snapshot_status": render_snapshot.get("status", "UNKNOWN"),
        "authoritative_source": "GitHubActionsWorkflowRuns",
        "remote_lookup_status": "CACHED" if cached else "OK",
        "remote_error_type": None,
        "effective_cadence_source": summary.get("last_successful_run_event"),
        "native_schedule_status": native["status"],
        "native_schedule_reason_code": native["reason_code"],
        "native_schedule_age_seconds": native["age_seconds"],
        "fallback_dispatch_status": fallback["status"],
        "fallback_dispatch_reason_code": fallback["reason_code"],
        "fallback_dispatch_age_seconds": fallback["age_seconds"],
    })

    # The native schedule remains independently diagnosable if the Render
    # watchdog is keeping the actual collector cadence healthy.
    if summary.get("recent_history_window_full") and not summary.get(
        "last_successful_schedule_run_at_utc"
    ):
        oldest = parse_time(summary.get("history_window_oldest_run_created_at_utc"))
        captured = parse_time(now)
        lower_bound = None
        if oldest is not None and captured is not None:
            lower_bound = max(0, int((captured - oldest).total_seconds()))
        result.update({
            "native_schedule_status": "STALE",
            "native_schedule_reason_code": "NO_SUCCESS_WITHIN_RECENT_HISTORY_WINDOW",
            "native_schedule_age_lower_bound_seconds": lower_bound,
        })
        if not summary.get("last_successful_run_at_utc"):
            result.update({
                "status": "STALE",
                "reason_code": "NO_SUCCESS_WITHIN_RECENT_HISTORY_WINDOW",
                "last_successful_run_age_lower_bound_seconds": lower_bound,
                "estimated_missed_intervals_lower_bound": (
                    lower_bound // result["expected_interval_seconds"]
                    if lower_bound is not None else None
                ),
            })
    else:
        result.update({
            "native_schedule_age_lower_bound_seconds": None,
            "last_successful_run_age_lower_bound_seconds": None,
            "estimated_missed_intervals_lower_bound": None,
        })
    return result


def fetch_authoritative_scheduler_health(
    now=None,
    environ=None,
    opener=None,
    cache_seconds=None,
):
    """Query the canonical GitHub Actions schedule history and classify it at request time.

    This avoids reading an Actions heartbeat from a Render-local SQLite database,
    which is an independent persistent volume and cannot inherit GitHub runner state.
    """
    env = os.environ if environ is None else environ
    captured = _now_iso(now)
    repository = env.get("DOTA2_SCHEDULER_REPOSITORY", DEFAULT_REPOSITORY)
    workflow_id = env.get("DOTA2_SCHEDULER_WORKFLOW_ID", DEFAULT_WORKFLOW_ID)
    try:
        repository, workflow_id = _validate_config(repository, workflow_id)
    except ValueError as exc:
        return _unknown(captured, "SCHEDULE_SOURCE_NOT_CONFIGURED", error_type=type(exc).__name__)

    if cache_seconds is None:
        cache_seconds = env.get("DOTA2_SCHEDULER_CACHE_SECONDS", DEFAULT_CACHE_SECONDS)
    try:
        ttl = max(0, min(900, float(cache_seconds)))
    except (TypeError, ValueError):
        ttl = DEFAULT_CACHE_SECONDS

    key = (repository, workflow_id)
    now_mono = time.monotonic()
    if ttl > 0:
        with _CACHE_LOCK:
            cached = _CACHE.get(key)
        if cached and now_mono - cached["fetched_monotonic"] < ttl:
            if cached.get("error_type"):
                return _unknown(
                    captured,
                    "SCHEDULE_SOURCE_UNAVAILABLE",
                    remote_status="CACHED",
                    error_type=cached["error_type"],
                )
            return _classify(cached["summary"], captured, cached=True)

    fetch = opener or urllib.request.urlopen
    try:
        runs = _fetch_workflow_runs(repository, workflow_id, env, fetch)
        summary = _summarize_runs(runs)
        with _CACHE_LOCK:
            _CACHE[key] = {
                "fetched_monotonic": time.monotonic(),
                "summary": summary,
            }
        result = _classify(summary, captured, cached=False)
        if summary.get("latest_schedule_run_conclusion") == "failure":
            result["latest_schedule_failure_visible"] = True
        else:
            result["latest_schedule_failure_visible"] = False
        return result
    except Exception as exc:
        if ttl > 0:
            with _CACHE_LOCK:
                _CACHE[key] = {
                    "fetched_monotonic": time.monotonic(),
                    "summary": None,
                    "error_type": type(exc).__name__,
                }
        return _unknown(
            captured,
            "SCHEDULE_SOURCE_UNAVAILABLE",
            remote_status="ERROR",
            error_type=type(exc).__name__,
        )


def clear_scheduler_remote_cache():
    """Clear the process cache; used by isolated tests."""
    with _CACHE_LOCK:
        _CACHE.clear()
