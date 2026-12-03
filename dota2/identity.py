from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


CONFIG_PATH = Path(__file__).with_name("config") / "teams.json"

_FALLBACK_TEAMS = [
    {"name": "Team Yandex", "aliases": ["Team Yandex", "Yandex"]},
    {"name": "Team Liquid", "aliases": ["Team Liquid", "Liquid"]},
]


def normalize_name(value: object) -> str:
    return " ".join(str(value or "").casefold().replace("_", " ").split())


@lru_cache(maxsize=1)
def _team_config() -> tuple[dict, ...]:
    try:
        payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        rows = payload.get("teams") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            rows = _FALLBACK_TEAMS
    except (OSError, ValueError, TypeError):
        rows = _FALLBACK_TEAMS

    clean = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        aliases = row.get("aliases") or []
        if not isinstance(aliases, list):
            aliases = []
        clean.append({
            "name": name,
            "tier": str(row.get("tier") or "extended"),
            "aliases": tuple(str(x).strip() for x in aliases if str(x).strip()),
        })
    return tuple(clean or _FALLBACK_TEAMS)


@lru_cache(maxsize=1)
def _aliases() -> dict[str, str]:
    result = {}
    for team in _team_config():
        result[normalize_name(team["name"])] = team["name"]
        for alias in team["aliases"]:
            result[normalize_name(alias)] = team["name"]
    return result


def tracked_team_names(tier: str | None = None) -> list[str]:
    rows = _team_config()
    return [
        row["name"] for row in rows
        if tier is None or row["tier"] == tier
    ]


def tracked_teams_by_tier() -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for row in _team_config():
        grouped.setdefault(row["tier"], []).append(row["name"])
    return grouped


def canonical_team(value: object) -> str | None:
    return _aliases().get(normalize_name(value))


def is_tracked_match(names: list[str]) -> bool:
    return any(canonical_team(name) for name in names)
