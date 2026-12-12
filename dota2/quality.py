from datetime import datetime, timezone


def parse_time(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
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
    except (ValueError, TypeError):
        return None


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


def normalize_name(value):
    return " ".join(str(value or "").casefold().replace("_", " ").split())


def evaluate_grade(record):
    if record.get("conflicts"):
        return "D"
    if (
        record.get("source_count") == 2
        and record.get("identity_confirmed") is True
        and record.get("result_confirmed") is True
        and record.get("independent_source_families") == 2
    ):
        return "A"
    if record.get("source_count") == 1 and record.get("teams") and record.get("start_time"):
        return "B"
    return "C"
