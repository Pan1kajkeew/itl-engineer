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

from .quality import parse_time
from .scheduler_health import evaluate_scheduler_health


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


def _unknown(now, reason, remote_status="ERROR", error_type=None):
    result = evaluate_scheduler_health(
        None,
        now,
        trigger_event="external-monitor",
    )
    result.update({
        "status": "UNKNOWN",
        "reason_code": reason,
        "authoritative_source": "GitHubActionsWorkflowRuns",
        "remote_lookup_status": remote_status,
        "remote_error_type": error_type,
        "latest_schedule_run_id": None,
        "latest_schedule_run_number": None,
        "latest_schedule_run_status": None,
        "latest_schedule_run_conclusion": None,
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


def _has_completed_successful_schedule(rows):
    return any(
        isinstance(row, dict)
        and str(row.get("event") or "").lower() == "schedule"
        and row.get("status") == "completed"
        and row.get("conclusion") == "success"
        and parse_time(row.get("completed_at")) is not None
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
    token = str(env.get("GITHUB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = env.get("DOTA2_SCHEDULER_API_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
    try:
        timeout = max(1.0, min(15.0, float(timeout)))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SECONDS

    # GitHub returns newest runs first. Keep paging while the recent history
    # contains no successful scheduled cycle; otherwise a long outage with
    # more than 100 failed runs would hide the last known successful heartbeat.
    all_runs = []
    page = 1
    while True:
        query = urllib.parse.urlencode({
            "event": "schedule",
            "per_page": 100,
            "page": page,
        })
        request = urllib.request.Request(
            f"{base_url}?{query}",
            headers=headers,
            method="GET",
        )
        response_context = opener(request, timeout=timeout)
        with response_context as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("workflow_runs"), list):
            raise ValueError("GitHub Actions API returned an invalid workflow run payload")

        page_runs = payload["workflow_runs"]
        all_runs.extend(page_runs)
        if _has_completed_successful_schedule(page_runs) or len(page_runs) < 100:
            return all_runs
        page += 1


def _summarize_runs(rows):
    runs = [
        row for row in rows
        if isinstance(row, dict) and str(row.get("event") or "").lower() == "schedule"
    ]
    runs.sort(
        key=lambda row: parse_time(row.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    latest = runs[0] if runs else None
    successful = [
        row for row in runs
        if row.get("status") == "completed"
        and row.get("conclusion") == "success"
        and parse_time(row.get("completed_at")) is not None
    ]
    successful.sort(
        key=lambda row: parse_time(row.get("completed_at")),
        reverse=True,
    )
    last_success = successful[0] if successful else None
    return {
        "last_successful_run_at_utc": (
            last_success.get("completed_at") if last_success else None
        ),
        "last_successful_run_id": (
            str(last_success.get("id")) if last_success and last_success.get("id") else None
        ),
        "last_successful_run_number": (
            last_success.get("run_number") if last_success else None
        ),
        "latest_schedule_run_id": (
            str(latest.get("id")) if latest and latest.get("id") else None
        ),
        "latest_schedule_run_number": latest.get("run_number") if latest else None,
        "latest_schedule_run_status": latest.get("status") if latest else None,
        "latest_schedule_run_conclusion": latest.get("conclusion") if latest else None,
        "latest_schedule_run_created_at": latest.get("created_at") if latest else None,
        "latest_schedule_run_completed_at": latest.get("completed_at") if latest else None,
        "schedule_run_count_returned": len(runs),
    }


def _classify(summary, now, cached=False):
    result = evaluate_scheduler_health(
        summary.get("last_successful_run_at_utc"),
        now,
        trigger_event="external-monitor",
        run_id=summary.get("last_successful_run_id"),
        run_number=summary.get("last_successful_run_number"),
    )
    result.update(summary)
    result.update({
        "authoritative_source": "GitHubActionsWorkflowRuns",
        "remote_lookup_status": "CACHED" if cached else "OK",
        "remote_error_type": None,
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
