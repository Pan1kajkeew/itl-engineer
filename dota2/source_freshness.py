from __future__ import annotations

from datetime import datetime, timezone

from .quality import age_seconds, freshness_status, parse_time


# Source thresholds reflect each feed's collection policy, not one global
# timeout. The Top-150 directory is intentionally cached for 12 hours;
# operational feeds are refreshed by the five-minute collector chain.
SOURCE_FRESHNESS_THRESHOLDS_SECONDS = {
    "OpenDotaTeams": 12 * 60 * 60,
    "OpenDotaProMatches": 15 * 60,
    "OpenDotaLive": 15 * 60,
    "PandaScoreSchedule": 15 * 60,
    "OpenDotaMatchDetails": 15 * 60,
}

_ACCEPTED_RESPONSE_STATUSES = {
    "OpenDotaTeams": {"OK", "PARTIAL"},
    "OpenDotaProMatches": {"OK"},
    "OpenDotaLive": {"OK"},
    "PandaScoreSchedule": {"OK"},
    "OpenDotaMatchDetails": {"OK", "PARTIAL"},
}


def classify_source_freshness(source_name, source_row, now=None):
    """Classify the last successful retrieval for one external data source.

    Provider response status and temporal freshness are separate facts:
    response_status preserves whether the latest request was OK/PARTIAL/ERROR,
    while status is always FRESH, STALE or UNKNOWN.
    """
    policy = SOURCE_FRESHNESS_THRESHOLDS_SECONDS.get(source_name)
    row = source_row if isinstance(source_row, dict) else {}
    response_status = str(
        row.get("response_status") or row.get("status") or "UNKNOWN"
    ).upper()
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    fetched_at = row.get("fetched_at_utc") or meta.get("fetched_at_utc")
    threshold = int(policy) if policy is not None else None
    now_value = now or datetime.now(timezone.utc)

    def result(status, reason, age=None):
        return {
            "status": status,
            "reason_code": reason,
            "fetched_at_utc": fetched_at,
            "age_seconds": age,
            "stale_after_seconds": threshold,
            "response_status": response_status,
        }

    if policy is None:
        return result("UNKNOWN", "SOURCE_POLICY_NOT_CONFIGURED")

    if source_name == "OpenDotaTeams" and response_status in {"STALE_CACHE", "STALE_FALLBACK"}:
        age = row.get("cache_age_seconds")
        return result("STALE", "STALE_CACHE_FALLBACK", age)

    accepted = _ACCEPTED_RESPONSE_STATUSES.get(source_name, {"OK"})
    if response_status not in accepted:
        return result("UNKNOWN", "UPSTREAM_RESPONSE_NOT_COMPLETE")

    if fetched_at is None:
        return result("UNKNOWN", "FETCH_TIMESTAMP_MISSING")

    freshness = freshness_status(fetched_at, now_value, threshold)
    age = age_seconds(fetched_at, now_value)
    if freshness == "FRESH":
        return result("FRESH", "WITHIN_SOURCE_THRESHOLD", age)
    if freshness == "STALE":
        return result("STALE", "SOURCE_FETCH_AGE_EXCEEDED", age)
    if freshness == "FUTURE_TIMESTAMP":
        return result("UNKNOWN", "FETCH_TIMESTAMP_IN_FUTURE")
    return result("UNKNOWN", "FETCH_TIMESTAMP_INVALID")


def build_source_freshness(source_health, now=None):
    """Return request-time FRESH/STALE/UNKNOWN values for known external feeds."""
    health = source_health if isinstance(source_health, dict) else {}
    return {
        name: classify_source_freshness(name, health.get(name), now=now)
        for name in SOURCE_FRESHNESS_THRESHOLDS_SECONDS
    }


def enrich_source_health(source_health, now=None):
    """Add normalized freshness while preserving provider response diagnostics."""
    health = source_health if isinstance(source_health, dict) else {}
    result = {
        key: dict(value) if isinstance(value, dict) else value
        for key, value in health.items()
    }
    freshness = build_source_freshness(health, now=now)
    for name, row_freshness in freshness.items():
        row = result.get(name)
        if not isinstance(row, dict):
            row = {}
        else:
            row = dict(row)
        response_status = str(
            row.get("response_status") or row.get("status") or "UNKNOWN"
        ).upper()
        row["response_status"] = response_status
        row["status"] = row_freshness["status"]
        row["freshness"] = row_freshness
        result[name] = row
    return result
