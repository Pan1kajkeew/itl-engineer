from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit


def _db_path() -> Path:
    return Path(os.getenv("DATA_DIR", "data/runtime")) / "dota2.sqlite3"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _int_env(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def _config() -> dict:
    try:
        endpoint_budget = json.loads(os.getenv("OPENDOTA_ENDPOINT_BUDGET", "{}"))
        if not isinstance(endpoint_budget, dict):
            endpoint_budget = {}
    except (TypeError, ValueError):
        endpoint_budget = {}
    try:
        priorities = json.loads(os.getenv("OPENDOTA_REQUEST_PRIORITY", "{}"))
        if not isinstance(priorities, dict):
            priorities = {}
    except (TypeError, ValueError):
        priorities = {}
    return {
        # These are Dota2ty safety ceilings, not a statement of provider limits.
        "monthly_budget": _int_env("OPENDOTA_MONTHLY_BUDGET", 45000),
        "daily_budget": _int_env("OPENDOTA_DAILY_BUDGET", 1500),
        "critical_reserve": _int_env("OPENDOTA_CRITICAL_RESERVE", 3000),
        "retry_budget": _int_env("OPENDOTA_RETRY_BUDGET", 3000),
        "per_minute_budget": _int_env("OPENDOTA_PER_MINUTE_BUDGET", 55),
        "endpoint_budget": endpoint_budget,
        "request_priority": priorities,
    }


def _connect(timeout_seconds: float = 30.0) -> sqlite3.Connection:
    path = _db_path()
    try:
        selected_timeout = max(0.001, min(30.0, float(timeout_seconds)))
    except (TypeError, ValueError):
        selected_timeout = 30.0
    busy_timeout_ms = max(1, int(selected_timeout * 1000))
    from ..sqlite_db import connect_sqlite

    db = connect_sqlite(
        path, timeout=selected_timeout, busy_timeout_ms=busy_timeout_ms
    )
    # The quota ledger owns explicit BEGIN IMMEDIATE / commit boundaries.
    db.isolation_level = None
    db.execute("""
        CREATE TABLE IF NOT EXISTS provider_request_ledger (
            request_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            timestamp_utc TEXT NOT NULL,
            http_method TEXT NOT NULL,
            http_status INTEGER,
            request_priority TEXT NOT NULL,
            response_status TEXT NOT NULL,
            duration_ms INTEGER,
            retry_count INTEGER NOT NULL DEFAULT 0,
            cache_hit INTEGER NOT NULL DEFAULT 0,
            charged INTEGER NOT NULL DEFAULT 0,
            error_category TEXT,
            match_id TEXT
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_ledger_time ON provider_request_ledger(timestamp_utc)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_ledger_provider ON provider_request_ledger(provider,timestamp_utc)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_ledger_endpoint ON provider_request_ledger(endpoint,timestamp_utc)")
    return db


def _classify(url: str) -> tuple[str, str, str | None]:
    parsed = urlsplit(url)
    endpoint = parsed.path or "/"
    if endpoint.startswith("/api/"):
        endpoint = endpoint[4:]
    match = re.search(r"/matches/(\d+)", endpoint)
    match_id = match.group(1) if match else None
    if endpoint == "/proMatches" or endpoint == "/live":
        priority = "P0"
    elif endpoint.startswith("/matches/") or endpoint == "/teams":
        priority = "P1"
    else:
        priority = "P2"
    configured = _config()["request_priority"]
    for key, value in configured.items():
        if endpoint == key or endpoint.startswith(str(key).rstrip("/") + "/"):
            if str(value).upper() in {"P0", "P1", "P2"}:
                priority = str(value).upper()
            break
    return endpoint, priority, match_id


def _usage(db: sqlite3.Connection, since: datetime, endpoint: str | None = None) -> int:
    query = "SELECT COUNT(*) FROM provider_request_ledger WHERE provider='opendota' AND charged=1 AND timestamp_utc>=?"
    params: list[object] = [_iso(since)]
    if endpoint is not None:
        query += " AND endpoint=?"
        params.append(endpoint)
    row = db.execute(query, params).fetchone()
    return int(row[0] or 0)


def authorize_request(url: str, retry_count: int = 0, timeout_seconds: float = 30.0) -> dict:
    """Atomically reserve one physical OpenDota HTTP attempt against configured budgets."""
    endpoint, priority, match_id = _classify(url)
    now = _now()
    request_id = str(uuid.uuid4())
    cfg = _config()
    monthly_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    daily_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    db = _connect(timeout_seconds)
    try:
        db.execute("BEGIN IMMEDIATE")
        monthly_used = _usage(db, monthly_start)
        daily_used = _usage(db, daily_start)
        minute_used = _usage(db, now - timedelta(minutes=1))
        retry_used = db.execute(
            "SELECT COUNT(*) FROM provider_request_ledger WHERE provider='opendota' AND charged=1 AND retry_count>0 AND timestamp_utc>=?",
            (_iso(monthly_start),),
        ).fetchone()[0]
        endpoint_limit = cfg["endpoint_budget"].get(endpoint)
        endpoint_used = _usage(db, monthly_start, endpoint)
        reason = None
        if cfg["monthly_budget"] > 0 and monthly_used >= cfg["monthly_budget"]:
            reason = "MONTHLY_BUDGET_EXHAUSTED"
        elif cfg["per_minute_budget"] > 0 and minute_used >= cfg["per_minute_budget"]:
            reason = "PER_MINUTE_BUDGET_EXHAUSTED"
        elif cfg["daily_budget"] > 0 and daily_used >= cfg["daily_budget"]:
            reason = "DAILY_BUDGET_EXHAUSTED"
        elif priority != "P0" and cfg["monthly_budget"] > 0 and (
            cfg["monthly_budget"] - monthly_used <= cfg["critical_reserve"]
        ):
            reason = "CRITICAL_RESERVE_PROTECTED"
        elif retry_count > 0 and cfg["retry_budget"] > 0 and retry_used >= cfg["retry_budget"]:
            reason = "RETRY_BUDGET_EXHAUSTED"
        elif endpoint_limit is not None and int(endpoint_limit) > 0 and endpoint_used >= int(endpoint_limit):
            reason = "ENDPOINT_BUDGET_EXHAUSTED"

        charged = reason is None
        response_status = "PENDING" if charged else "BUDGET_EXHAUSTED"
        db.execute(
            """INSERT INTO provider_request_ledger
            (request_id,provider,endpoint,timestamp_utc,http_method,http_status,request_priority,
             response_status,retry_count,cache_hit,charged,error_category,match_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (request_id, "opendota", endpoint, _iso(now), "GET", None, priority,
             response_status, int(retry_count), 0, int(charged), reason, match_id),
        )
        db.commit()
        return {
            "allowed": charged,
            "request_id": request_id,
            "provider": "opendota",
            "endpoint": endpoint,
            "priority": priority,
            "match_id": match_id,
            "error_category": reason,
            "monthly_used": monthly_used + int(charged),
            "daily_used": daily_used + int(charged),
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def finish_request(request_id: str, http_status: int | None, response_status: str,
                   duration_ms: int, retry_count: int = 0, error_category: str | None = None,
                   timeout_seconds: float = 30.0) -> None:
    db = _connect(timeout_seconds)
    try:
        db.execute(
            """UPDATE provider_request_ledger
               SET http_status=?, response_status=?, duration_ms=?, retry_count=?, error_category=?
               WHERE request_id=?""",
            (http_status, response_status, max(0, int(duration_ms)), int(retry_count),
             error_category, request_id),
        )
    finally:
        db.close()



def record_cache_hit(url: str, match_id: str | None = None) -> None:
    """Record a provider response served from Dota2ty cache without charging a call."""
    endpoint, priority, inferred_match_id = _classify(url)
    db = _connect()
    try:
        db.execute(
            """INSERT INTO provider_request_ledger
            (request_id,provider,endpoint,timestamp_utc,http_method,http_status,request_priority,
             response_status,duration_ms,retry_count,cache_hit,charged,error_category,match_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (str(uuid.uuid4()), "opendota", endpoint, _iso(_now()), "GET", None,
             priority, "CACHE_HIT", 0, 0, 1, 0, None, match_id or inferred_match_id),
        )
    finally:
        db.close()

def quota_report(now: datetime | None = None) -> dict:
    """Return observed ledger usage; never represent absent history as zero."""
    now = now or _now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = now - timedelta(days=7)
    cfg = _config()
    db = _connect()
    try:
        total = db.execute("SELECT COUNT(*) FROM provider_request_ledger").fetchone()[0]
        if not total:
            return {
                "status": "UNKNOWN", "requests_hour": None, "requests_day": None,
                "requests_week": None, "requests_month": None, "blocked_requests": None,
                "errors": None, "retries": None, "cache_savings": None,
                "monthly_budget": cfg["monthly_budget"], "daily_budget": cfg["daily_budget"],
                "critical_reserve": cfg["critical_reserve"], "retry_budget": cfg["retry_budget"], "per_minute_budget": cfg["per_minute_budget"],
                "provider_official_limit": {
                    "free_tier_monthly_calls": 50000, "free_tier_requests_per_minute": 60,
                    "account_specific_tier": "UNKNOWN",
                    "source": "https://opendota.apidocumentation.com/",
                },
            }
        hour = _usage(db, now - timedelta(hours=1))
        day = _usage(db, day_start)
        week = _usage(db, week_start)
        month = _usage(db, month_start)
        blocked = db.execute("SELECT COUNT(*) FROM provider_request_ledger WHERE timestamp_utc>=? AND response_status='BUDGET_EXHAUSTED'", (_iso(month_start),)).fetchone()[0]
        errors = db.execute("SELECT COUNT(*) FROM provider_request_ledger WHERE timestamp_utc>=? AND response_status='ERROR'", (_iso(month_start),)).fetchone()[0]
        retries = db.execute("SELECT COUNT(*) FROM provider_request_ledger WHERE timestamp_utc>=? AND retry_count>0", (_iso(month_start),)).fetchone()[0]
        cache_hits = db.execute("SELECT COUNT(*) FROM provider_request_ledger WHERE timestamp_utc>=? AND cache_hit=1", (_iso(month_start),)).fetchone()[0]
        error_categories = db.execute(
            "SELECT error_category,COUNT(*) FROM provider_request_ledger "
            "WHERE timestamp_utc>=? AND error_category IS NOT NULL GROUP BY error_category ORDER BY error_category",
            (_iso(month_start),),
        ).fetchall()
        by_endpoint = db.execute(
            "SELECT endpoint,COUNT(*),SUM(charged),SUM(CASE WHEN response_status='ERROR' THEN 1 ELSE 0 END),SUM(cache_hit) "
            "FROM provider_request_ledger WHERE provider='opendota' AND timestamp_utc>=? GROUP BY endpoint ORDER BY endpoint",
            (_iso(month_start),),
        ).fetchall()
        remaining = max(0, cfg["monthly_budget"] - month) if cfg["monthly_budget"] else None
        days_in_month = (month_start.replace(month=12, year=month_start.year + 1) if month_start.month == 12 else month_start.replace(month=month_start.month + 1)) - month_start
        elapsed_days = max(1, (now - month_start).total_seconds() / 86400)
        projected = round(month / elapsed_days * (days_in_month.total_seconds() / 86400)) if month else 0
        return {
            "status": "OK", "requests_hour": hour, "requests_day": day,
            "requests_week": week, "requests_month": month, "blocked_requests": blocked,
            "errors": errors, "retries": retries, "cache_savings": cache_hits,
            "monthly_budget": cfg["monthly_budget"], "monthly_remaining": remaining,
            "daily_budget": cfg["daily_budget"], "critical_reserve": cfg["critical_reserve"],
            "retry_budget": cfg["retry_budget"], "per_minute_budget": cfg["per_minute_budget"],
            "requests_minute": _usage(db, now - timedelta(minutes=1)),
            "projected_month_end": projected,
            "provider_usage": [{"provider": "opendota", "requests_month": month}],
            "endpoint_usage": [
                {"endpoint": row[0], "ledger_events": row[1], "requests": row[2] or 0, "errors": row[3] or 0, "cache_hits": row[4] or 0}
                for row in by_endpoint
            ],
            "error_categories": [{"category": row[0], "count": row[1]} for row in error_categories],
            "provider_official_limit": {
                "free_tier_monthly_calls": 50000, "free_tier_requests_per_minute": 60,
                "account_specific_tier": "UNKNOWN",
                "source": "https://opendota.apidocumentation.com/",
            },
        }
    finally:
        db.close()
