from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .quality import parse_time

DEFAULT_REPOSITORY = "Pan1kajkeew/itl-engineer"
DEFAULT_WORKFLOW_ID = "439535751"
DEFAULT_INTERVAL_SECONDS = 300
DEFAULT_CHAIN_ACTIVE_SECONDS = 900
CHAIN_EVENT_TYPE = "dota2-schedule-fallback"
BOOTSTRAP_COMMIT_MARKER = "[dota2ty-bootstrap-chain]"


def _epoch(value):
    parsed = parse_time(value)
    return int(parsed.timestamp()) if parsed is not None else None


def _positive_int(value, default, minimum=1, maximum=3600):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return min(maximum, max(minimum, parsed))


def _event_payload_message(environ):
    event_path = str(environ.get("GITHUB_EVENT_PATH") or "").strip()
    if event_path:
        try:
            payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
            head = payload.get("head_commit") or {}
            message = head.get("message")
            if message:
                return str(message)
        except (OSError, ValueError, TypeError):
            pass
    return str(environ.get("GITHUB_EVENT_HEAD_COMMIT_MESSAGE") or "")


def _recent_dispatch_state(latest_dispatch):
    """Classify whether a recent repository_dispatch already owns the chain."""
    if not isinstance(latest_dispatch, dict):
        return "unknown"
    status = str(latest_dispatch.get("status") or "").strip().lower()
    conclusion = str(latest_dispatch.get("conclusion") or "").strip().lower()
    if status in {"queued", "in_progress"}:
        return "active"
    if status == "completed" and conclusion == "success":
        return "successful"
    if status == "completed" and conclusion:
        return "failed"
    return "unknown"


def evaluate_chain_guard(
    event_name,
    event_action=None,
    now_epoch=None,
    latest_dispatch=None,
    push_message="",
    chain_active_seconds=DEFAULT_CHAIN_ACTIVE_SECONDS,
):
    """Choose one collector owner and keep a live dispatch chain single-threaded."""
    event = str(event_name or "").strip().lower()
    action = str(event_action or "").strip()
    now_value = int(time.time() if now_epoch is None else now_epoch)
    active_window = _positive_int(chain_active_seconds, DEFAULT_CHAIN_ACTIVE_SECONDS)

    if event == "repository_dispatch":
        if action != CHAIN_EVENT_TYPE:
            return {
                "run_collector": False,
                "continue_chain": False,
                "cycle_anchor_epoch": now_value,
                "reason": "unsupported_repository_dispatch_action",
            }
        return {
            "run_collector": True,
            "continue_chain": True,
            "cycle_anchor_epoch": now_value,
            "reason": "continue_repository_dispatch_chain",
        }

    if event in {"schedule", "workflow_dispatch"}:
        latest_created = (
            _epoch(latest_dispatch.get("created_at"))
            if isinstance(latest_dispatch, dict) else None
        )
        age = now_value - latest_created if latest_created is not None else None
        if age is not None and -5 <= age < active_window:
            dispatch_state = _recent_dispatch_state(latest_dispatch)
            if dispatch_state == "failed":
                # A cancelled/failed dispatch cannot queue its own successor.
                # Reseed from this native/manual event and resume the chain.
                return {
                    "run_collector": True,
                    "continue_chain": True,
                    "cycle_anchor_epoch": now_value,
                    "reason": "reseed_after_failed_recent_dispatch",
                    "latest_dispatch_age_seconds": max(0, age),
                }
            # A queued/in-progress dispatch owns the next cycle. A successful
            # completed dispatch has already queued its successor before exit.
            # Unknown states fail closed to avoid replacing a pending owner.
            reason = {
                "active": "recent_dispatch_already_owns_chain",
                "successful": "recent_successful_dispatch_has_successor",
                "unknown": "recent_dispatch_state_unknown_no_duplicate",
            }[dispatch_state]
            return {
                "run_collector": False,
                "continue_chain": False,
                "cycle_anchor_epoch": latest_created,
                "reason": reason,
                "latest_dispatch_age_seconds": max(0, age),
                "latest_dispatch_state": dispatch_state,
            }
        return {
            "run_collector": True,
            "continue_chain": True,
            "cycle_anchor_epoch": now_value,
            "reason": "seed_chain_from_native_or_manual_trigger",
            "latest_dispatch_age_seconds": age,
        }

    if event == "push":
        bootstrap = BOOTSTRAP_COMMIT_MARKER in str(push_message or "")
        if bootstrap:
            return {
                "run_collector": True,
                "continue_chain": True,
                "cycle_anchor_epoch": now_value,
                "reason": "bootstrap_chain_from_marked_merge",
            }
        latest_created = (
            _epoch(latest_dispatch.get("created_at"))
            if isinstance(latest_dispatch, dict) else None
        )
        age = now_value - latest_created if latest_created is not None else None
        if age is not None and -5 <= age < active_window:
            dispatch_state = _recent_dispatch_state(latest_dispatch)
            if dispatch_state == "failed":
                # The last dispatch was cancelled/failed, so no active owner
                # can publish a successor. Recover immediately on this push.
                return {
                    "run_collector": True,
                    "continue_chain": True,
                    "cycle_anchor_epoch": now_value,
                    "reason": "reseed_after_failed_recent_dispatch_for_push",
                    "latest_dispatch_age_seconds": max(0, age),
                }
            # Do not let a push become a second chain owner. In particular,
            # queuing another successor would cancel an already queued dispatch
            # under GitHub's one-pending-run concurrency semantics.
            reason = {
                "active": "recent_dispatch_already_owns_chain_for_push",
                "successful": "recent_successful_dispatch_has_successor_for_push",
                "unknown": "recent_dispatch_state_unknown_no_duplicate_for_push",
            }[dispatch_state]
            return {
                "run_collector": False,
                "continue_chain": False,
                "cycle_anchor_epoch": latest_created,
                "reason": reason,
                "latest_dispatch_age_seconds": max(0, age),
                "latest_dispatch_state": dispatch_state,
            }
        return {
            "run_collector": True,
            "continue_chain": False,
            "cycle_anchor_epoch": now_value,
            "reason": "push_smoke_test_only",
        }

    return {
        "run_collector": False,
        "continue_chain": False,
        "cycle_anchor_epoch": now_value,
        "reason": "unsupported_trigger",
    }


def _api_request(url, token, opener=None, method="GET", payload=None, timeout=15):
    body = None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Dota2ty-Self-Chained-Scheduler",
    }
    if payload is not None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    fetch = opener or urllib.request.urlopen
    with fetch(request, timeout=timeout) as response:
        raw = response.read()
        status = getattr(response, "status", None)
    if status is not None and status not in (200, 201, 202, 204):
        raise RuntimeError(f"GitHub API returned HTTP {status}")
    return json.loads(raw.decode("utf-8")) if raw else {}


def _validate_repository(repository):
    parts = str(repository or "").strip().split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError("GITHUB_REPOSITORY must be owner/repository")
    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
    if any(not part or any(char not in allowed for char in part) for part in parts):
        raise ValueError("GITHUB_REPOSITORY contains invalid characters")
    return "/".join(urllib.parse.quote(part, safe="") for part in parts)


def fetch_latest_dispatch(environ=None, opener=None):
    env = os.environ if environ is None else environ
    token = str(env.get("GITHUB_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is required to maintain the collector chain")
    repository = _validate_repository(env.get("GITHUB_REPOSITORY", DEFAULT_REPOSITORY))
    workflow_id = str(env.get("DOTA2_SCHEDULER_WORKFLOW_ID", DEFAULT_WORKFLOW_ID)).strip()
    if not workflow_id.isdigit():
        raise ValueError("DOTA2_SCHEDULER_WORKFLOW_ID must be numeric")
    url = (
        f"https://api.github.com/repos/{repository}/actions/workflows/"
        f"{workflow_id}/runs?{urllib.parse.urlencode({'event': 'repository_dispatch', 'per_page': 1, 'page': 1})}"
    )
    payload = _api_request(
        url, token, opener=opener,
        timeout=_positive_int(env.get("DOTA2_SCHEDULER_API_TIMEOUT_SECONDS"), 15, 3, 30),
    )
    rows = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("GitHub Actions API returned an invalid workflow run list")
    return next((row for row in rows if isinstance(row, dict)), None)


def _write_outputs(result, environ=None):
    env = os.environ if environ is None else environ
    values = {
        "run_collector": str(bool(result.get("run_collector"))).lower(),
        "continue_chain": str(bool(result.get("continue_chain"))).lower(),
        "cycle_anchor_epoch": str(int(result.get("cycle_anchor_epoch") or time.time())),
        "chain_guard_reason": str(result.get("reason") or "unknown"),
    }
    output_path = str(env.get("GITHUB_OUTPUT") or "").strip()
    content = "".join(f"{key}={value}\n" for key, value in values.items())
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output:
            output.write(content)
    else:
        sys.stdout.write(content)
    print("DOTA2 SCHEDULER CHAIN GUARD:", json.dumps(result, ensure_ascii=False))
    return values


def run_guard(environ=None, opener=None, now_epoch=None):
    env = os.environ if environ is None else environ
    event = env.get("GITHUB_EVENT_NAME", "")
    action = env.get("GITHUB_EVENT_ACTION", "")
    message = _event_payload_message(env) if str(event).lower() == "push" else ""
    latest = None
    query_error = None

    normalized_event = str(event).strip().lower()
    needs_chain_lookup = normalized_event in {"schedule", "workflow_dispatch"} or (
        normalized_event == "push"
        and BOOTSTRAP_COMMIT_MARKER not in message
    )
    if needs_chain_lookup:
        try:
            latest = fetch_latest_dispatch(env, opener=opener)
        except Exception as exc:
            # Fail open: keep collecting and seed/reseed the chain. The serial
            # concurrency group remains the final no-overlap guard.
            query_error = type(exc).__name__

    result = evaluate_chain_guard(
        event,
        action,
        now_epoch=now_epoch,
        latest_dispatch=latest,
        push_message=message,
        chain_active_seconds=env.get(
            "DOTA2_CHAIN_ACTIVE_SECONDS", DEFAULT_CHAIN_ACTIVE_SECONDS
        ),
    )
    if query_error:
        result["chain_guard_lookup_error"] = query_error
        result["run_collector"] = True
        result["continue_chain"] = True
        result["cycle_anchor_epoch"] = int(time.time() if now_epoch is None else now_epoch)
        result["reason"] = "chain_lookup_failed_fail_open"
    _write_outputs(result, env)
    return result


def _should_queue_successor(latest_dispatch, current_run_id, now_epoch, active_window=DEFAULT_CHAIN_ACTIVE_SECONDS):
    """Return whether this run should enqueue a successor after a fresh postflight lookup."""
    if not isinstance(latest_dispatch, dict):
        return True, "no_recent_dispatch"
    latest_id = str(latest_dispatch.get("id") or "").strip()
    if latest_id and latest_id == str(current_run_id or "").strip():
        # A repository_dispatch run is itself the newest dispatch. It must queue
        # its own successor after the collection cycle.
        return True, "current_dispatch_owns_cycle"
    created = _epoch(latest_dispatch.get("created_at"))
    age = float(now_epoch) - created if created is not None else None
    state = _recent_dispatch_state(latest_dispatch)
    if age is not None and -5 <= age < active_window:
        if state == "failed":
            return True, "recent_dispatch_failed_or_cancelled"
        if state == "active":
            return False, "another_dispatch_already_queued_or_running"
        if state == "successful":
            return False, "recent_successful_dispatch_has_queued_successor"
        return False, "recent_dispatch_state_unknown_fail_closed"
    if age is not None and age >= active_window:
        return True, "no_active_dispatch_within_window"
    if state == "active":
        return False, "active_dispatch_without_timestamp_fail_closed"
    return True, "dispatch_state_not_active"


def queue_next_cycle(
    cycle_anchor_epoch,
    environ=None,
    opener=None,
    now_epoch=None,
    sleep_fn=None,
):
    """Dispatch one successor, pacing starts to the configured interval."""
    env = os.environ if environ is None else environ
    token = str(env.get("GITHUB_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is required to queue the next collector cycle")
    repository = _validate_repository(env.get("GITHUB_REPOSITORY", DEFAULT_REPOSITORY))
    interval = _positive_int(
        env.get("DOTA2_SCHEDULE_INTERVAL_SECONDS"), DEFAULT_INTERVAL_SECONDS, 60, 3600
    )
    anchor = int(cycle_anchor_epoch)
    current = float(time.time() if now_epoch is None else now_epoch)
    remaining = max(0.0, float(anchor + interval) - current)
    if remaining:
        (sleep_fn or time.sleep)(remaining)

    # Re-check immediately before dispatching. A different run may have queued
    # its successor while this job was sleeping; GitHub concurrency allows only
    # one pending run in this group, so a duplicate dispatch would cancel it.
    check_now = float(time.time() if now_epoch is None else max(now_epoch, anchor + interval))
    latest_dispatch = fetch_latest_dispatch(env, opener=opener)
    should_queue, queue_reason = _should_queue_successor(
        latest_dispatch,
        env.get("GITHUB_RUN_ID"),
        check_now,
        active_window=_positive_int(
            env.get("DOTA2_CHAIN_ACTIVE_SECONDS"), DEFAULT_CHAIN_ACTIVE_SECONDS
        ),
    )
    if not should_queue:
        result = {
            "status": "SKIPPED",
            "reason": queue_reason,
            "latest_dispatch_id": (latest_dispatch or {}).get("id"),
            "latest_dispatch_status": (latest_dispatch or {}).get("status"),
            "latest_dispatch_conclusion": (latest_dispatch or {}).get("conclusion"),
            "expected_interval_seconds": interval,
        }
        print("DOTA2 SCHEDULER CHAIN NOT DISPATCHED:", json.dumps(result))
        return result

    requested_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    payload = {
        "event_type": CHAIN_EVENT_TYPE,
        "client_payload": {
            "requested_at_utc": requested_at,
            "reason": "self_chained_collector_cycle",
            "parent_run_id": str(env.get("GITHUB_RUN_ID") or ""),
            "parent_event": str(env.get("GITHUB_EVENT_NAME") or ""),
            "cycle_anchor_epoch": anchor,
            "expected_interval_seconds": interval,
        },
    }
    _api_request(
        f"https://api.github.com/repos/{repository}/dispatches",
        token,
        opener=opener,
        method="POST",
        payload=payload,
        timeout=_positive_int(
            env.get("DOTA2_SCHEDULER_API_TIMEOUT_SECONDS"), 15, 3, 30
        ),
    )
    print(
        "DOTA2 SCHEDULER CHAIN DISPATCHED:",
        json.dumps({
            "event_type": CHAIN_EVENT_TYPE,
            "parent_run_id": str(env.get("GITHUB_RUN_ID") or ""),
            "remaining_wait_seconds": round(remaining, 3),
            "expected_interval_seconds": interval,
        }),
    )
    return payload


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python -m dota2.scheduler_chain guard|continue")
    command = sys.argv[1].strip().lower()
    if command == "guard":
        run_guard()
        return
    if command == "continue":
        anchor = os.environ.get("DOTA2_CYCLE_ANCHOR_EPOCH")
        if not anchor:
            raise SystemExit("DOTA2_CYCLE_ANCHOR_EPOCH is required")
        queue_next_cycle(anchor)
        return
    raise SystemExit(f"Unknown scheduler-chain command: {command}")


if __name__ == "__main__":
    main()
