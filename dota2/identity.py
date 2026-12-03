from __future__ import annotations

ALIASES = {
    "team yandex": "Team Yandex",
    "yandex": "Team Yandex",
    "team liquid": "Team Liquid",
    "liquid": "Team Liquid",
}


def normalize_name(value: object) -> str:
    return " ".join(str(value or "").casefold().replace("_", " ").split())


def canonical_team(value: object) -> str | None:
    return ALIASES.get(normalize_name(value))


def is_tracked_match(names: list[str]) -> bool:
    return any(canonical_team(name) for name in names)
