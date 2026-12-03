from __future__ import annotations

import hashlib
import json
import os
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

FIXTURES_PATH = Path(os.getenv("FIXTURES_PATH", str(Path(os.getenv("DATA_DIR", "data/runtime")) / "fixtures.json")) )
TRACKED = {"team yandex", "yandex", "team liquid", "liquid"}


def _utc_datetime(value: str):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone.")
    return parsed.astimezone(timezone.utc)


def read_fixtures():
    if not FIXTURES_PATH.exists():
        return []
    try:
        payload = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
        fixtures = payload.get("fixtures", []) if isinstance(payload, dict) else []
        return fixtures if isinstance(fixtures, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def add_fixture(team1, team2, scheduled_start_utc, series_format, source_name, source_url):
    teams = [str(team1).strip(), str(team2).strip()]
    if len(teams) != 2 or not all(teams):
        raise ValueError("Укажи две команды.")
    normalized = [" ".join(x.casefold().replace("_", " ").split()) for x in teams]
    if not any(x in TRACKED for x in normalized):
        raise ValueError("В серии должна участвовать Team Yandex или Team Liquid.")
    try:
        scheduled = _utc_datetime(str(scheduled_start_utc).strip())
    except (ValueError, TypeError) as exc:
        raise ValueError("Время должно быть ISO-8601 с часовым поясом, например 2026-12-03T16:00:00Z.") from exc
    if scheduled <= datetime.now(timezone.utc):
        raise ValueError("Время серии должно быть в будущем.")
    fmt = str(series_format).upper().replace(" ", "")
    if fmt not in ("BO1", "BO3", "BO5"):
        raise ValueError("Формат должен быть BO1, BO3 или BO5.")
    source_name = str(source_name).strip()
    parsed = urlparse(str(source_url).strip())
    if not source_name or parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError("Укажи источник и ссылку http(s) для проверки расписания.")
    seed = "|".join([*sorted(normalized), scheduled.isoformat(), parsed.geturl()])
    fixture_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    fixture = {
        "id": fixture_id,
        "teams": teams,
        "scheduled_start_utc": scheduled.isoformat().replace("+00:00", "Z"),
        "series_format": fmt,
        "source_name": source_name,
        "source_url": parsed.geturl(),
        "added_at_utc": datetime.now(timezone.utc).isoformat(),
        "verification": "USER_PROVIDED_LINK_NOT_FETCHED_BY_BOT",
    }
    fixtures = read_fixtures()
    if any(x.get("id") == fixture_id for x in fixtures):
        return fixture, False
    fixtures.append(fixture)
    FIXTURES_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = FIXTURES_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps({"fixtures": fixtures}, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(FIXTURES_PATH)
    return fixture, True


def remove_fixture(fixture_id):
    fixtures = read_fixtures()
    filtered = [x for x in fixtures if x.get("id") != str(fixture_id).strip()]
    if len(filtered) == len(fixtures):
        return False
    FIXTURES_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURES_PATH.write_text(json.dumps({"fixtures": filtered}, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def upcoming_fixtures(hours=72):
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=hours)
    rows = []
    for fixture in read_fixtures():
        try:
            when = _utc_datetime(fixture["scheduled_start_utc"])
        except (KeyError, ValueError, TypeError):
            continue
        if now <= when <= end:
            rows.append(fixture)
    return sorted(rows, key=lambda x: x["scheduled_start_utc"])
