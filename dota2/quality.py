from datetime import datetime, timezone


def parse_time(value):
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def normalize_name(value):
    return " ".join(str(value or "").casefold().replace("_", " ").split())


def evaluate_grade(record):
    if record.get("conflicts"):
        return "D"
    if record.get("matched_independent_sources") == 2:
        return "A"
    if record.get("source_count", 0) == 1 and record.get("teams") and record.get("start_time"):
        return "B"
    return "C"
