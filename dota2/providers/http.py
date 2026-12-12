from __future__ import annotations

import json
import os
import random
import socket
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from .quota import authorize_request, finish_request
from ..collector_deadline import current_deadline, emit_collector_event


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _retry_after(headers) -> float | None:
    raw = (headers or {}).get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        try:
            target = parsedate_to_datetime(str(raw))
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _error_category(exc, status=None) -> str:
    if status is not None:
        return f"HTTP_{int(status)}"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "TIMEOUT"
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "TIMEOUT"
        return "CONNECTION_ERROR"
    if isinstance(exc, (ValueError, UnicodeDecodeError)):
        return "INVALID_RESPONSE"
    return type(exc).__name__.upper()


def _retry_delay(status: int | None, retry_after: float | None, retry_count: int) -> float:
    if retry_after is not None:
        return min(600.0, max(0.0, retry_after))
    base = 2.0 if status == 429 else 3.0 if status == 521 else 1.5
    return min(60.0, base * (2 ** retry_count)) + random.uniform(0.0, 0.75)


def _retry_sleep_budget_seconds() -> float:
    """Return the per-request cumulative retry-sleep budget (default 30 seconds)."""
    try:
        value = float(os.getenv("OPENDOTA_RETRY_SLEEP_BUDGET_SECONDS", "30"))
    except (TypeError, ValueError):
        value = 30.0
    return min(120.0, max(0.0, value))


class CollectorDeadlineExceeded(TimeoutError):
    """Raised when a response body cannot be completed within the active deadline."""


def read_response_body(response, deadline, *, max_bytes: int | None = None) -> bytes:
    if deadline is None:
        return response.read(max_bytes) if max_bytes is not None else response.read()

    # urllib's addinfourl wraps an http.client.HTTPResponse in .fp. Prefer
    # read1() so a streaming response is checked between socket reads.
    stream = response
    if not callable(getattr(type(stream), "read1", None)):
        candidate = getattr(response, "fp", None)
        if callable(getattr(type(candidate), "read1", None)):
            stream = candidate

    if not callable(getattr(type(stream), "read1", None)):
        payload = response.read(max_bytes) if max_bytes is not None else response.read()
        if deadline.exhausted:
            raise CollectorDeadlineExceeded()
        return payload

    chunks = []
    total = 0
    while True:
        remaining = deadline.remaining
        if remaining <= 0:
            raise CollectorDeadlineExceeded()
        read_size = 64 * 1024 if max_bytes is None else min(64 * 1024, max_bytes - total)
        if read_size <= 0:
            break
        inner = getattr(stream, "fp", None)
        raw = getattr(inner, "raw", None)
        sock = getattr(raw, "_sock", None)
        if sock is not None:
            sock.settimeout(max(0.001, remaining))
        chunk = stream.read1(read_size)
        if deadline.exhausted:
            raise CollectorDeadlineExceeded()
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def _deadline_failure(retry_count: int, reason: str) -> tuple[None, dict]:
    if retry_count > 0:
        emit_collector_event("retry_skipped_deadline", retry_count=retry_count)
    emit_collector_event("deadline_exhausted", retry_count=retry_count, reason=reason)
    return None, {
        "status": "DEADLINE_EXHAUSTED",
        "error_category": "COLLECTOR_DEADLINE_EXHAUSTED",
        "retry_count": retry_count,
        "retry_deferred": True,
        "retry_defer_reason": reason,
        "fetched_at_utc": utc_now(),
    }


def get_json(url: str, headers: dict | None = None, timeout: int = 20) -> tuple[object | None, dict]:
    """Fetch JSON with legacy behavior or the active collector-wide monotonic deadline."""
    is_opendota = urlsplit(url).hostname == "api.opendota.com"
    max_retries = 0
    if is_opendota:
        try:
            max_retries = max(0, min(5, int(os.getenv("OPENDOTA_MAX_RETRIES", "3"))))
        except (TypeError, ValueError):
            max_retries = 3

    last_meta: dict = {}
    started_retry_budget = time.monotonic()
    retry_deadline = started_retry_budget + _retry_sleep_budget_seconds()
    deadline = current_deadline()
    if deadline is not None:
        retry_deadline = min(retry_deadline, deadline.deadline_at)

    for retry_count in range(max_retries + 1):
        remaining = deadline.remaining if deadline is not None else None
        if deadline is not None and remaining <= 0:
            return _deadline_failure(retry_count, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED")
        if retry_count and time.monotonic() >= retry_deadline:
            reason = (
                "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED"
                if deadline is not None and deadline.exhausted
                else "CUMULATIVE_RETRY_SLEEP_BUDGET_EXHAUSTED"
            )
            if deadline is not None and deadline.exhausted:
                return _deadline_failure(retry_count, reason)
            last_meta.update({"retry_deferred": True, "retry_defer_reason": reason})
            break

        reservation = None
        if is_opendota:
            try:
                reservation = authorize_request(
                    url,
                    retry_count=retry_count,
                    timeout_seconds=deadline.remaining if deadline is not None else 30.0,
                )
            except Exception:
                if deadline is not None and deadline.exhausted:
                    return _deadline_failure(
                        retry_count, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED"
                    )
                return None, {
                    "status": "ERROR", "error": "OpenDota quota ledger unavailable",
                    "error_category": "QUOTA_MANAGER_UNAVAILABLE",
                    "fetched_at_utc": utc_now(), "retry_count": retry_count,
                }
            if not reservation.get("allowed"):
                return None, {
                    "status": "BUDGET_EXHAUSTED",
                    "error": reservation.get("error_category") or "BUDGET_EXHAUSTED",
                    "error_category": reservation.get("error_category") or "BUDGET_EXHAUSTED",
                    "fetched_at_utc": utc_now(), "retry_count": retry_count,
                    "request_priority": reservation.get("priority"),
                    "endpoint": reservation.get("endpoint"),
                    "budget_usage": {
                        "monthly": reservation.get("monthly_used"),
                        "daily": reservation.get("daily_used"),
                    },
                }

        if deadline is not None:
            remaining = deadline.remaining
            if remaining <= 0:
                return _deadline_failure(retry_count, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED")
            effective_timeout = min(max(0.001, float(timeout)), remaining)
        else:
            effective_timeout = timeout

        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "ITL-Dota2-Intelligence/1.0",
                **(headers or {}),
            },
        )
        started = time.monotonic()
        fetched_at = utc_now()
        payload = None
        meta = {}
        http_status = None
        error_category = None
        emit_collector_event(
            "request_started", retry_count=retry_count,
            timeout_seconds=round(effective_timeout, 3),
            deadline_remaining_seconds=round(deadline.remaining, 3) if deadline else None,
        )
        try:
            with urllib.request.urlopen(request, timeout=effective_timeout) as response:
                http_status = response.status
                response_body = read_response_body(response, deadline)
                payload = json.loads(response_body.decode("utf-8"))
                if deadline is not None and deadline.exhausted:
                    raise CollectorDeadlineExceeded()
                meta = {
                    "status": "OK",
                    "http_status": http_status,
                    "fetched_at_utc": fetched_at,
                    "rate_limit_remaining": response.headers.get("X-Rate-Limit-Remaining"),
                    "retry_count": retry_count,
                }
        except CollectorDeadlineExceeded:
            error_category = "COLLECTOR_DEADLINE_EXHAUSTED"
            meta = _deadline_failure(
                retry_count, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED"
            )[1]
        except urllib.error.HTTPError as exc:
            http_status = exc.code
            try:
                body = read_response_body(exc, deadline, max_bytes=1024).decode(
                    "utf-8", errors="replace"
                ).strip()
            except CollectorDeadlineExceeded:
                meta = _deadline_failure(
                    retry_count, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED"
                )[1]
                error_category = meta["error_category"]
                body = ""
            except Exception:
                body = ""
            if meta.get("status") != "DEADLINE_EXHAUSTED":
                safe_body = " ".join(body.split())[:240]
                retry_after_seconds = _retry_after(exc.headers)
                error_category = _error_category(exc, http_status)
                meta = {
                    "status": "ERROR",
                    "http_status": http_status,
                    "fetched_at_utc": fetched_at,
                    "retry_after_seconds": retry_after_seconds,
                    "rate_limit_remaining": (exc.headers or {}).get("X-Rate-Limit-Remaining"),
                    "error_category": error_category,
                    "retry_count": retry_count,
                    "error": f"HTTP {http_status}" + (f": {safe_body}" if safe_body else ""),
                }
        except (urllib.error.URLError, TimeoutError, socket.timeout, ValueError, UnicodeDecodeError) as exc:
            error_category = _error_category(exc)
            meta = {
                "status": "ERROR",
                "fetched_at_utc": fetched_at,
                "error_category": error_category,
                "retry_count": retry_count,
                "error": type(exc).__name__ + ": " + str(exc)[:240],
            }

        duration_ms = int((time.monotonic() - started) * 1000)
        if is_opendota and reservation:
            try:
                finish_request(
                    reservation["request_id"], http_status,
                    meta.get("status", "ERROR"), duration_ms,
                    retry_count=retry_count, error_category=error_category,
                    timeout_seconds=deadline.remaining if deadline is not None else 30.0,
                )
            except Exception:
                meta["ledger_update_error"] = True

        if meta.get("status") == "OK":
            return payload, meta

        last_meta = meta
        retryable = (
            http_status == 429
            or (http_status is not None and 500 <= http_status <= 599)
            or error_category in {"TIMEOUT", "CONNECTION_ERROR"}
        )
        if not is_opendota or not retryable or retry_count >= max_retries:
            break

        if deadline is not None and deadline.exhausted:
            return _deadline_failure(retry_count + 1, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED")

        delay = _retry_delay(http_status, meta.get("retry_after_seconds"), retry_count)
        remaining_retry_budget = max(0.0, retry_deadline - time.monotonic())
        remaining_execution = deadline.remaining if deadline is not None else remaining_retry_budget
        allowed_sleep = min(remaining_retry_budget, remaining_execution)
        if allowed_sleep <= 0:
            if deadline is not None and deadline.exhausted:
                return _deadline_failure(retry_count + 1, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED")
            last_meta.update({
                "retry_deferred": True,
                "retry_defer_reason": "CUMULATIVE_RETRY_SLEEP_BUDGET_EXHAUSTED",
            })
            break

        sleep_for = min(delay, allowed_sleep)
        emit_collector_event(
            "retry_scheduled", retry_count=retry_count + 1,
            delay_seconds=round(sleep_for, 3),
            deadline_remaining_seconds=round(deadline.remaining, 3) if deadline else None,
        )
        time.sleep(sleep_for)
        if sleep_for < delay:
            if deadline is not None and deadline.exhausted:
                emit_collector_event("retry_skipped_deadline", retry_count=retry_count + 1)
                return _deadline_failure(retry_count + 1, "COLLECTOR_EXECUTION_DEADLINE_EXHAUSTED")
            last_meta.update({
                "retry_deferred": True,
                "retry_defer_reason": "RETRY_DELAY_EXCEEDS_REMAINING_BUDGET",
                "retry_delay_seconds": delay,
                "retry_sleep_budget_remaining_seconds": 0.0,
            })
            break

    return None, last_meta


__all__ = ["get_json", "read_response_body", "CollectorDeadlineExceeded", "utc_now"]
