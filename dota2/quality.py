from __future__ import annotations
from datetime import datetime, timezone


def parse_time(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def normalize_name(value):
    return " ".join(str(value or "").casefold().replace("_", " ").split())


def age_seconds(source_updated_at, captured_at):
    source = parse_time(source_updated_at)
    captured = parse_time(captured_at)
    if source is None or captured is None:
        return None
    delta = (captured - source).total_seconds()
    if delta < -5:
        return None
    return max(0, int(delta))


def freshness_status(source_updated_at, captured_at, stale_after=60):
    source = parse_time(source_updated_at)
    captured = parse_time(captured_at)
    if source is None or captured is None:
        return "UNKNOWN"
    if (source - captured).total_seconds() > 5:
        return "FUTURE_TIMESTAMP"
    age = age_seconds(source_updated_at, captured_at)
    if age is None:
        return "UNKNOWN"
    return "FRESH" if age <= stale_after else "STALE"


def quality_grade(*, conflicts=None, exact_map_result_verified=False, source_count=1):
    if conflicts:
        return "D"
    if exact_map_result_verified and source_count >= 2:
        return "A"
    # A single source or an unverified cross-entity candidate cannot be B.
    return "C"
