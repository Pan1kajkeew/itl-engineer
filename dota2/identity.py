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


_dynamic_teams: tuple[dict, ...] = ()
_dynamic_aliases: dict[str, str] = {}

_model_top_teams: tuple[dict, ...] = ()
_model_top_aliases: dict[str, str] = {}


def set_dynamic_teams(rows) -> None:
    """Install the latest external team directory without overriding pinned aliases."""
    global _dynamic_teams, _dynamic_aliases
    clean = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        clean.append(dict(row, name=name))

    static = _aliases()
    tag_counts: dict[str, int] = {}
    for row in clean:
        tag = normalize_name(row.get("tag"))
        if tag:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    dynamic_aliases = {}
    for row in clean:
        name_key = normalize_name(row["name"])
        if name_key not in static:
            dynamic_aliases[name_key] = row["name"]
        tag_key = normalize_name(row.get("tag"))
        if tag_key and tag_counts.get(tag_key) == 1 and tag_key not in static:
            dynamic_aliases[tag_key] = row["name"]

    _dynamic_teams = tuple(clean)
    _dynamic_aliases = dynamic_aliases


def set_model_top_teams(rows) -> None:
    """Install the calibrated historical Top-10 without polluting the live Top-150 directory."""
    global _model_top_teams, _model_top_aliases
    clean = []
    aliases = {}
    seen = set()
    static = _aliases()
    dynamic = dict(_dynamic_aliases)

    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        name_key = normalize_name(name)
        canonical = static.get(name_key) or dynamic.get(name_key) or name
        canonical_key = normalize_name(canonical)
        if canonical_key in seen:
            continue
        seen.add(canonical_key)
        clean.append(dict(row, name=canonical))

        candidates = [name, row.get("tag")]
        extra_aliases = row.get("aliases") or []
        if isinstance(extra_aliases, list):
            candidates.extend(extra_aliases)
        for candidate in candidates:
            alias_key = normalize_name(candidate)
            if alias_key and alias_key not in static and alias_key not in dynamic:
                aliases[alias_key] = canonical

    _model_top_teams = tuple(clean)
    _model_top_aliases = aliases


def tracked_team_names(tier: str | None = None) -> list[str]:
    static_rows = list(_team_config())
    dynamic_rows = list(_dynamic_teams)
    model_rows = list(_model_top_teams)
    if tier == "top150":
        return list(dict.fromkeys(
            canonical_team(row["name"]) or row["name"]
            for row in dynamic_rows
        ))
    if tier in {"historical_top10", "model_top10"}:
        return [row["name"] for row in model_rows]
    if tier is not None:
        return [row["name"] for row in static_rows if row["tier"] == tier]

    names = []
    seen = set()
    for row in static_rows:
        key = normalize_name(row["name"])
        if key not in seen:
            names.append(row["name"])
            seen.add(key)
    for row in dynamic_rows:
        canonical = canonical_team(row["name"]) or row["name"]
        key = normalize_name(canonical)
        if key not in seen:
            names.append(canonical)
            seen.add(key)
    for row in model_rows:
        canonical = canonical_team(row["name"]) or row["name"]
        key = normalize_name(canonical)
        if key not in seen:
            names.append(canonical)
            seen.add(key)
    return names


def tracked_teams_by_tier() -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for row in _team_config():
        grouped.setdefault(row["tier"], []).append(row["name"])
    if _dynamic_teams:
        pinned_aliases = _aliases()
        top = []
        seen = set()
        for row in _dynamic_teams:
            canonical = pinned_aliases.get(normalize_name(row["name"]), row["name"])
            key = normalize_name(canonical)
            if key not in seen and key not in {
                normalize_name(name) for name in grouped.get("core", []) + grouped.get("extended", [])
            }:
                top.append(canonical)
                seen.add(key)
        grouped["top150"] = top
    else:
        grouped["top150"] = []
    grouped["historical_top10"] = [row["name"] for row in _model_top_teams]
    return grouped


def canonical_team(value: object) -> str | None:
    key = normalize_name(value)
    return _aliases().get(key) or _dynamic_aliases.get(key) or _model_top_aliases.get(key)


def is_tracked_match(names: list[str]) -> bool:
    return any(canonical_team(name) for name in names)
