from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite

from .identity import canonical_team, set_dynamic_teams
from .quality import age_seconds, parse_time
from .providers.opendota import fetch_teams
from .providers.quota import record_cache_hit


CACHE_KEY = "opendota_active_top_teams_v2"
CACHE_TTL_SECONDS = 12 * 60 * 60
INACTIVE_AFTER_DAYS = 180
DEFAULT_LIMIT = 150


def normalize_top_teams(payload, limit: int = DEFAULT_LIMIT, now=None, active_only: bool = False) -> list[dict]:
    """Normalize OpenDota's team directory into a stable, deduplicated rating list."""
    if not isinstance(payload, list):
        return []
    now_dt = parse_time(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)

    rows = []
    seen_ids = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        team_id = item.get("team_id", item.get("id"))
        name = str(item.get("name") or item.get("tag") or "").strip()
        rating = item.get("rating")
        if isinstance(team_id, bool) or isinstance(rating, bool):
            continue
        try:
            rating = float(rating)
        except (TypeError, ValueError):
            continue
        if team_id is None or not name or not isfinite(rating):
            continue
        team_id = str(team_id).strip()
        if not team_id or team_id in seen_ids:
            continue
        seen_ids.add(team_id)

        last_match = item.get("last_match_time")
        last_match_dt = parse_time(last_match)
        if last_match_dt is None:
            activity = "UNKNOWN"
        else:
            age_days = max(0.0, (now_dt - last_match_dt).total_seconds() / 86400)
            activity = "ACTIVE" if age_days <= INACTIVE_AFTER_DAYS else "INACTIVE"

        def _count(value):
            if isinstance(value, bool):
                return 0
            try:
                return max(0, int(value or 0))
            except (TypeError, ValueError, OverflowError):
                return 0

        rows.append({
            "team_id": team_id,
            "name": name,
            "tag": str(item.get("tag") or "").strip() or None,
            "rating": round(rating, 2),
            "wins": _count(item.get("wins")),
            "losses": _count(item.get("losses")),
            "last_match_time": last_match,
            "activity_status": activity,
            "source": "OpenDotaTeams",
        })

    if active_only:
        # The raw /teams directory also contains long-inactive historical teams.
        # Build the operational Top-150 from teams active in the last 180 days.
        rows = [row for row in rows if row["activity_status"] == "ACTIVE"]
        # Multiple OpenDota team IDs can share the same current display name.
        # Keep the most recently active identity before ranking by rating.
        rows.sort(
            key=lambda row: (
                -(parse_time(row.get("last_match_time")).timestamp()
                  if parse_time(row.get("last_match_time")) is not None else 0),
                -row["rating"],
                row["name"].casefold(),
                row["team_id"],
            )
        )
        unique_rows = []
        seen_names = set()
        for row in rows:
            identity = (canonical_team(row["name"]) or row["name"]).casefold()
            if identity in seen_names:
                continue
            seen_names.add(identity)
            unique_rows.append(row)
        rows = unique_rows

    rows.sort(key=lambda row: (-row["rating"], row["name"].casefold(), row["team_id"]))
    rows = rows[:max(1, int(limit))]
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def select_rotating_detail_teams(teams, cursor: int = 0, limit: int = 3) -> tuple[list[str], int]:
    """Select active Top-150 teams fairly for the rate-limited match-detail queue."""
    candidates = [
        str(row.get("name") or "").strip()
        for row in (teams if isinstance(teams, list) else [])
        if isinstance(row, dict)
        and row.get("activity_status") == "ACTIVE"
        and str(row.get("name") or "").strip()
    ]
    if not candidates or int(limit) <= 0:
        return [], 0
    start = int(cursor or 0) % len(candidates)
    count = min(int(limit), len(candidates))
    selected = [candidates[(start + offset) % len(candidates)] for offset in range(count)]
    next_cursor = (start + count) % len(candidates)
    return selected, next_cursor


def _validated_cached_teams(value) -> list[dict] | None:
    if not isinstance(value, list) or not value:
        return None
    clean = []
    for row in value:
        if not isinstance(row, dict):
            return None
        team_id = str(row.get("team_id") or "").strip()
        name = str(row.get("name") or "").strip()
        activity = row.get("activity_status")
        try:
            rating = float(row.get("rating"))
        except (TypeError, ValueError, OverflowError):
            return None
        if not team_id or not name or not isfinite(rating):
            return None
        if activity not in {"ACTIVE", "INACTIVE", "UNKNOWN"}:
            return None
        clean.append(dict(row, team_id=team_id, name=name, rating=round(rating, 2)))
    return clean or None


def refresh_top_teams(store, now=None, fetcher=None, limit: int = DEFAULT_LIMIT) -> dict:
    """Refresh the Top 150 at most twice daily; fall back to last good cache on failure."""
    now_dt = parse_time(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    fetcher = fetcher or fetch_teams

    cached = store.get_state(CACHE_KEY, {})
    cached_teams = _validated_cached_teams(
        cached.get("teams") if isinstance(cached, dict) else None
    )
    cached_time = parse_time(cached.get("fetched_at_utc")) if isinstance(cached, dict) else None
    cache_age = age_seconds(cached_time, now_dt) if cached_time is not None else None

    if isinstance(cached_teams, list) and cached_teams and cache_age is not None and cache_age < CACHE_TTL_SECONDS:
        try:
            record_cache_hit("https://api.opendota.com/api/teams")
        except Exception as cache_ledger_exc:
            print("OPENDOTA CACHE HIT LEDGER ERROR:", type(cache_ledger_exc).__name__)
        set_dynamic_teams(cached_teams)
        return {
            "status": "OK",
            "source": "OpenDotaTeams",
            "cache": "HIT",
            "fetched_at_utc": cached.get("fetched_at_utc"),
            "cache_age_seconds": cache_age,
            "requested_top_n": limit,
            "returned_count": len(cached_teams),
            "active_count": sum(x.get("activity_status") == "ACTIVE" for x in cached_teams),
            "inactive_count": sum(x.get("activity_status") == "INACTIVE" for x in cached_teams),
            "teams": cached_teams,
        }

    try:
        response = fetcher()
    except Exception as exc:
        response = {"status": "ERROR", "meta": {"error": type(exc).__name__}}

    source_rows = response.get("teams") if isinstance(response, dict) else None
    if not isinstance(source_rows, list) and isinstance(response, dict):
        source_rows = response.get("matches")
    normalized = normalize_top_teams(source_rows, limit=limit, now=now_dt, active_only=True)
    if isinstance(response, dict) and response.get("status") == "OK" and normalized:
        fetched_at = (
            (response.get("meta") or {}).get("fetched_at_utc")
            or now_dt.isoformat()
        )
        stored = {
            "fetched_at_utc": fetched_at,
            "teams": normalized,
            "source": "OpenDotaTeams",
        }
        store.set_state(CACHE_KEY, stored)
        set_dynamic_teams(normalized)
        return {
            "status": "OK" if len(normalized) >= limit else "PARTIAL",
            "source": "OpenDotaTeams",
            "cache": "REFRESHED",
            "fetched_at_utc": fetched_at,
            "cache_age_seconds": 0,
            "requested_top_n": limit,
            "returned_count": len(normalized),
            "active_count": sum(x.get("activity_status") == "ACTIVE" for x in normalized),
            "inactive_count": sum(x.get("activity_status") == "INACTIVE" for x in normalized),
            "teams": normalized,
            "meta": response.get("meta") or {},
        }

    if isinstance(cached_teams, list) and cached_teams:
        set_dynamic_teams(cached_teams)
        return {
            "status": "STALE_CACHE",
            "source": "OpenDotaTeams",
            "cache": "STALE_FALLBACK",
            "fetched_at_utc": cached.get("fetched_at_utc"),
            "cache_age_seconds": cache_age,
            "requested_top_n": limit,
            "returned_count": len(cached_teams),
            "active_count": sum(x.get("activity_status") == "ACTIVE" for x in cached_teams),
            "inactive_count": sum(x.get("activity_status") == "INACTIVE" for x in cached_teams),
            "teams": cached_teams,
            "meta": (response or {}).get("meta") if isinstance(response, dict) else {},
        }

    set_dynamic_teams([])
    return {
        "status": "ERROR",
        "source": "OpenDotaTeams",
        "cache": "EMPTY",
        "fetched_at_utc": None,
        "cache_age_seconds": None,
        "requested_top_n": limit,
        "returned_count": 0,
        "active_count": 0,
        "inactive_count": 0,
        "teams": [],
        "meta": (response or {}).get("meta") if isinstance(response, dict) else {},
    }
