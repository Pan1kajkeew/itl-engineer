from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .identity import canonical_team, set_dynamic_teams
from .providers.opendota import fetch_pro_matches_page, fetch_team_matches, fetch_teams
from .quality import parse_time
from .team_universe import normalize_top_teams


LOOKBACK_DAYS = 7300  # 20 years: effectively all OpenDota pro-match history available for Dota 2.
WARMUP_DAYS = 180
DEFAULT_TEAM_LIMIT = 10
MAX_PRO_MATCH_PAGES = 5000
REFIT_EVERY_NEW_MAPS = 10
MIN_TOTAL_SAMPLES = 800
MIN_CALIBRATION_SAMPLES = 100
MIN_TEST_SAMPLES = 100
FEATURE_NAMES = ("elo_diff_400", "form_diff_20", "activity_diff_90_log")
HISTORY_FILENAME = "historical/top10_map_history.json.gz"
MODEL_FILENAME = "calibration/model.json"
REPORT_FILENAME = "calibration/report.json"
OWNER_TOP10_IDENTITY_MAP_PATH = Path(__file__).with_name("config") / "owner_top10_identity_map.json"


def _utc_now():
    return datetime.now(timezone.utc)


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().casefold()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no"}:
            return False
    return None


def _team_name(value):
    value = str(value or "").strip()
    if not value:
        return None
    return canonical_team(value) or value


def normalize_team_match(row, tracked_team):
    """Convert one OpenDota team-match row to a canonical map result."""
    if not isinstance(row, dict):
        return None
    match_id = row.get("match_id")
    start_time = row.get("start_time")
    radiant = _as_bool(row.get("radiant"))
    radiant_win = _as_bool(row.get("radiant_win"))
    opponent = _team_name(row.get("opposing_team_name"))
    tracked = _team_name(tracked_team)
    if (
        isinstance(match_id, bool) or isinstance(start_time, bool)
        or match_id is None or start_time is None
        or radiant is None or radiant_win is None
    ):
        return None
    parsed_start = parse_time(start_time)
    if parsed_start is not None:
        start_time = int(parsed_start.timestamp())
    else:
        try:
            start_time = int(start_time)
        except (TypeError, ValueError, OverflowError):
            return None
    if not tracked or not opponent or tracked.casefold() == opponent.casefold():
        return None
    radiant_name, dire_name = (tracked, opponent) if radiant else (opponent, tracked)
    return {
        "match_id": str(match_id),
        "start_time": start_time,
        "radiant_name": radiant_name,
        "dire_name": dire_name,
        "radiant_team_id": str(row.get("team_id") or "") if radiant else str(row.get("opposing_team_id") or ""),
        "dire_team_id": str(row.get("opposing_team_id") or "") if radiant else str(row.get("team_id") or ""),
        "radiant_win": radiant_win,
        "source": "OpenDotaTeamMatches",
    }


def normalize_pro_match(row):
    """Normalize a recent OpenDota pro-match row for incremental history updates."""
    if not isinstance(row, dict):
        return None
    match_id = row.get("match_id")
    start_time = row.get("start_time")
    radiant_win = _as_bool(row.get("radiant_win"))
    radiant = _team_name(row.get("radiant_name") or row.get("radiant_team"))
    dire = _team_name(row.get("dire_name") or row.get("dire_team"))
    if (
        isinstance(match_id, bool) or isinstance(start_time, bool)
        or match_id is None or start_time is None
        or radiant_win is None or not radiant or not dire
    ):
        return None
    try:
        start_time = int(start_time)
    except (TypeError, ValueError, OverflowError):
        return None
    if radiant.casefold() == dire.casefold():
        return None
    return {
        "match_id": str(match_id),
        "start_time": start_time,
        "radiant_name": radiant,
        "dire_name": dire,
        "radiant_team_id": str(row.get("radiant_team_id") or ""),
        "dire_team_id": str(row.get("dire_team_id") or ""),
        "radiant_win": radiant_win,
        "series_id": (
            str(row.get("series_id"))
            if row.get("series_id") not in (None, 0, "0")
            and not isinstance(row.get("series_id"), bool)
            else None
        ),
        "series_type": row.get("series_type"),
        "leagueid": row.get("leagueid"),
        "league_name": row.get("league_name"),
        "source": "OpenDotaProMatches",
    }


def deduplicate_matches(rows):
    """Deduplicate by match ID and reject contradictory records."""
    selected = {}
    conflicts = set()
    for row in rows:
        if (
            not isinstance(row, dict) or not row.get("match_id")
            or isinstance(row.get("match_id"), bool)
            or isinstance(row.get("start_time"), bool)
        ):
            continue
        key = str(row["match_id"])
        try:
            start_time = int(row.get("start_time"))
        except (TypeError, ValueError, OverflowError):
            continue
        normalized = {
            "match_id": key,
            "start_time": start_time,
            "radiant_name": _team_name(row.get("radiant_name")),
            "dire_name": _team_name(row.get("dire_name")),
            "radiant_team_id": str(row.get("radiant_team_id") or ""),
            "dire_team_id": str(row.get("dire_team_id") or ""),
            "radiant_win": _as_bool(row.get("radiant_win")),
            "series_id": str(row.get("series_id")) if row.get("series_id") not in (None, 0, "0") else None,
            "series_type": row.get("series_type"),
            "leagueid": row.get("leagueid"),
            "league_name": row.get("league_name"),
            "source": str(row.get("source") or "unknown"),
        }
        if (
            normalized["radiant_name"] is None
            or normalized["dire_name"] is None
            or normalized["radiant_win"] is None
            or normalized["radiant_name"].casefold() == normalized["dire_name"].casefold()
        ):
            continue
        current = selected.get(key)
        if current is None:
            selected[key] = normalized
            continue
        identity_fields = (
            "start_time", "radiant_name", "dire_name", "radiant_win"
        )
        team_id_conflict = any(
            current.get(field) and normalized.get(field)
            and current.get(field) != normalized.get(field)
            for field in ("radiant_team_id", "dire_team_id")
        )
        if (
            any(current.get(field) != normalized.get(field) for field in identity_fields)
            or team_id_conflict
        ):
            conflicts.add(key)
        else:
            # Merge optional identity and competition metadata when one source
            # has richer fields, but never overwrite two conflicting IDs.
            for field in (
                "radiant_team_id", "dire_team_id",
                "series_id", "series_type", "leagueid", "league_name",
            ):
                if current.get(field) in (None, "") and normalized.get(field) not in (None, ""):
                    current[field] = normalized[field]
    for key in conflicts:
        selected.pop(key, None)
    result = list(selected.values())
    result.sort(key=lambda row: (row["start_time"], row["match_id"]))
    return result, len(conflicts)


def collect_top150_history(
    teams,
    start_timestamp,
    end_timestamp,
    fetcher=None,
    pause_seconds=2.0,
    sleep_fn=time.sleep,
):
    """Fetch one team's match list per Top-150 entry and keep the warm-up window."""
    fetcher = fetcher or fetch_team_matches
    normalized_rows = []
    errors = []
    successful = 0
    raw_count = 0
    teams = teams if isinstance(teams, list) else []
    for index, team in enumerate(teams):
        team_id = team.get("team_id")
        team_name = team.get("name")
        if not team_id or not team_name:
            errors.append({"team": team_name, "error": "MISSING_TEAM_ID_OR_NAME"})
            continue
        try:
            response = fetcher(team_id)
        except Exception as exc:
            response = {"status": "ERROR", "meta": {"error": type(exc).__name__}}
        if isinstance(response, list):
            source_rows, status = response, "OK"
        elif isinstance(response, dict):
            source_rows = response.get("matches") or []
            status = response.get("status", "UNKNOWN")
        else:
            source_rows, status = [], "INVALID_RESPONSE"
        if status != "OK":
            errors.append({
                "team_id": str(team_id),
                "team": team_name,
                "status": status,
                "meta": response.get("meta", {}) if isinstance(response, dict) else {},
            })
        else:
            successful += 1
        raw_count += len(source_rows) if isinstance(source_rows, list) else 0
        for source_row in source_rows if isinstance(source_rows, list) else []:
            item = normalize_team_match(source_row, team_name)
            if item and start_timestamp <= item["start_time"] <= end_timestamp:
                normalized_rows.append(item)
        if index + 1 < len(teams) and pause_seconds > 0:
            sleep_fn(pause_seconds)

    unique, conflict_count = deduplicate_matches(normalized_rows)
    return {
        "matches": unique,
        "team_count_requested": len(teams),
        "team_count_successful": successful,
        "team_count_failed": len(errors),
        "raw_team_match_rows": raw_count,
        "unique_map_count": len(unique),
        "conflicting_match_ids_dropped": conflict_count,
        "errors": errors[:30],
    }



def collect_paginated_pro_history(
    start_timestamp,
    end_timestamp,
    page_fetcher=None,
    max_pages=MAX_PRO_MATCH_PAGES,
    pause_seconds=1.2,
    sleep_fn=time.sleep,
    page_size=100,
):
    """Walk the official OpenDota /proMatches cursor to collect a complete date window."""
    page_fetcher = page_fetcher or fetch_pro_matches_page
    normalized_rows = []
    errors = []
    raw_count = 0
    page_count = 0
    cursor = None
    seen_cursors = set()
    reached_time_boundary = False
    full_history_mode = int(start_timestamp) <= 0
    stop_reason = "MAX_PAGES_REACHED"

    for page_index in range(max(1, int(max_pages))):
        try:
            response = page_fetcher(cursor)
        except Exception as exc:
            response = {"status": "ERROR", "matches": [], "meta": {"error": type(exc).__name__}}

        if isinstance(response, list):
            source_rows, status = response, "OK"
            meta = {}
        elif isinstance(response, dict):
            source_rows = response.get("matches") or []
            status = response.get("status", "UNKNOWN")
            meta = response.get("meta") or {}
        else:
            source_rows, status, meta = [], "INVALID_RESPONSE", {}

        page_count += 1
        if status != "OK" or not isinstance(source_rows, list):
            errors.append({
                "page": page_index + 1,
                "cursor": cursor,
                "status": status,
                "meta": meta,
            })
            stop_reason = "UPSTREAM_ERROR"
            break

        raw_count += len(source_rows)
        page_timestamps = []
        numeric_ids = []
        for raw in source_rows:
            if not isinstance(raw, dict):
                continue
            raw_start_time = raw.get("start_time")
            if isinstance(raw_start_time, bool):
                stamp = None
            else:
                try:
                    stamp = int(raw_start_time)
                except (TypeError, ValueError, OverflowError):
                    stamp = None
            if stamp is not None:
                page_timestamps.append(stamp)
            raw_match_id = raw.get("match_id")
            if not isinstance(raw_match_id, bool):
                try:
                    numeric_ids.append(int(raw_match_id))
                except (TypeError, ValueError, OverflowError):
                    pass

            normalized = normalize_pro_match(raw)
            if normalized and start_timestamp <= normalized["start_time"] <= end_timestamp:
                normalized_rows.append(normalized)

        if not source_rows:
            # In full-history mode an empty, successful page means the upstream
            # cursor has been exhausted. For bounded windows it only proves
            # completeness when the requested date boundary was reached.
            reached_time_boundary = bool(full_history_mode)
            stop_reason = (
                "SOURCE_EXHAUSTED"
                if full_history_mode
                else "EMPTY_PAGE_BEFORE_DATE_BOUNDARY"
            )
            break

        # The API orders rows by descending match_id. Continue until the entire
        # fetched page is older than the warm-up boundary; do not stop at the
        # first row that happens to cross the date boundary.
        if page_timestamps and max(page_timestamps) < int(start_timestamp):
            reached_time_boundary = True
            stop_reason = "DATE_WINDOW_COMPLETE"
            break

        if len(source_rows) < int(page_size):
            # A short successful page exhausts the cursor. In full-history mode
            # that is the deepest history the provider exposes; for bounded
            # windows we still require proof that the date boundary was crossed.
            reached_time_boundary = bool(
                full_history_mode
                or (page_timestamps and min(page_timestamps) <= int(start_timestamp))
            )
            stop_reason = (
                "SOURCE_EXHAUSTED"
                if full_history_mode
                else (
                    "SHORT_FINAL_PAGE_AFTER_DATE_BOUNDARY"
                    if reached_time_boundary
                    else "SOURCE_EXHAUSTED_BEFORE_DATE_BOUNDARY"
                )
            )
            break

        if not numeric_ids:
            errors.append({
                "page": page_index + 1,
                "cursor": cursor,
                "status": "INVALID_MATCH_ID",
                "meta": {},
            })
            stop_reason = "INVALID_CURSOR"
            break

        next_cursor = min(numeric_ids)
        if next_cursor in seen_cursors or (cursor is not None and next_cursor >= int(cursor)):
            errors.append({
                "page": page_index + 1,
                "cursor": cursor,
                "status": "NON_DECREASING_CURSOR",
                "next_cursor": next_cursor,
            })
            stop_reason = "INVALID_CURSOR"
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

        if page_index + 1 < max(1, int(max_pages)) and pause_seconds > 0:
            sleep_fn(max(0.0, float(pause_seconds)))

    unique, conflict_count = deduplicate_matches(normalized_rows)
    return {
        "matches": unique,
        "pages_requested": page_count,
        "raw_pro_match_rows": raw_count,
        "unique_map_count": len(unique),
        "conflicting_match_ids_dropped": conflict_count,
        "errors": errors[:30],
        "history_complete": reached_time_boundary,
        "stop_reason": stop_reason,
        "last_cursor": cursor,
    }


def build_history_team_universe(
    matches,
    latest_team_state,
    now,
    lookback_start_timestamp,
    limit=150,
    recent_days=365,
    active_days=180,
):
    """Rank unique teams discovered in pro-match history, not only /teams directory rows."""
    now_dt = parse_time(now) if now is not None else _utc_now()
    if now_dt is None:
        now_dt = _utc_now()
    now_ts = int(now_dt.timestamp())
    recent_cutoff = now_ts - int(recent_days) * 86400
    active_cutoff = now_ts - int(active_days) * 86400
    aggregates = {}

    for match in matches if isinstance(matches, list) else []:
        try:
            stamp = int(match.get("start_time") or 0)
        except (TypeError, ValueError):
            continue
        if stamp < recent_cutoff or stamp > now_ts:
            continue
        radiant = _team_name(match.get("radiant_name"))
        dire = _team_name(match.get("dire_name"))
        radiant_win = _as_bool(match.get("radiant_win"))
        if not radiant or not dire or radiant.casefold() == dire.casefold() or radiant_win is None:
            continue

        for side, name in (("radiant", radiant), ("dire", dire)):
            key = name.casefold()
            item = aggregates.setdefault(key, {
                "name": name,
                "team_id": None,
                "last_match_time": 0,
                "history_maps_lookback": 0,
                "maps_in_recent_window": 0,
                "wins_in_recent_window": 0,
                "losses_in_recent_window": 0,
            })
            if stamp >= item["last_match_time"]:
                item["last_match_time"] = stamp
                team_id = match.get(f"{side}_team_id")
                if team_id not in (None, "", 0, "0"):
                    item["team_id"] = str(team_id)
                item["name"] = name
            item["maps_in_recent_window"] += 1
            if stamp >= int(lookback_start_timestamp):
                item["history_maps_lookback"] += 1
            won = radiant_win if side == "radiant" else not radiant_win
            if won:
                item["wins_in_recent_window"] += 1
            else:
                item["losses_in_recent_window"] += 1

    latest_team_state = latest_team_state if isinstance(latest_team_state, dict) else {}
    rows = []
    for key, item in aggregates.items():
        name = _team_name(item["name"])
        state = latest_team_state.get(name) or latest_team_state.get(item["name"]) or {}
        last_match = int(item["last_match_time"])
        age_days = max(0.0, (now_ts - last_match) / 86400)
        rows.append({
            "team_id": item["team_id"],
            "name": name,
            "tag": None,
            "rating": float(state.get("rating") or 1500.0),
            "wins": int(item["wins_in_recent_window"]),
            "losses": int(item["losses_in_recent_window"]),
            "last_match_time": last_match,
            "activity_age_days": round(age_days, 2),
            "activity_status": "ACTIVE" if last_match >= active_cutoff else "RECENT_365D",
            "history_maps_lookback": int(item["history_maps_lookback"]),
            "maps_in_recent_window": int(item["maps_in_recent_window"]),
            "recent_form": state.get("recent_form"),
            "maps_last_90d": int(state.get("maps_last_90d") or 0),
            "rating_source": "walk_forward_elo_from_opendota_pro_matches",
            "source": "OpenDotaProMatchesHistory",
        })

    rows.sort(
        key=lambda row: (
            -row["rating"],
            -row["history_maps_lookback"],
            -row["last_match_time"],
            row["name"].casefold(),
        )
    )
    selected = rows[:max(1, int(limit))]
    for rank, row in enumerate(selected, start=1):
        row["rank"] = rank
    return selected

def merge_history_and_official_teams(
    history_teams, official_teams=None, limit=150, include_official_only=True
):
    """Enrich history-ranked teams; optionally append directory-only teams."""
    by_name = {
        str(_team_name(row.get("name")) or "").casefold(): dict(row)
        for row in (history_teams if isinstance(history_teams, list) else [])
        if isinstance(row, dict) and row.get("name")
    }
    for official in official_teams if isinstance(official_teams, list) else []:
        if not isinstance(official, dict):
            continue
        name = _team_name(official.get("name"))
        if not name:
            continue
        key = name.casefold()
        if key in by_name:
            by_name[key]["opendota_rating"] = official.get("rating")
            by_name[key]["opendota_team_id"] = str(official.get("team_id") or "")
            if not by_name[key].get("team_id"):
                by_name[key]["team_id"] = str(official.get("team_id") or "") or None
            continue
        if not include_official_only:
            continue
        row = dict(official)
        row.update({
            "name": name,
            "rating_source": "OpenDotaTeams",
            "history_maps_lookback": 0,
            "maps_in_recent_window": 0,
            "recent_form": None,
            "maps_last_90d": 0,
            "activity_age_days": None,
            "activity_status": "ACTIVE",
        })
        by_name[key] = row

    rows = list(by_name.values())
    rows.sort(
        key=lambda row: (
            -float(row.get("rating") or 0.0),
            -int(row.get("history_maps_lookback") or 0),
            -int(row.get("last_match_time") or 0),
            str(row.get("name") or "").casefold(),
        )
    )
    selected = rows[:max(1, int(limit))]
    for rank, row in enumerate(selected, start=1):
        row["rank"] = rank
    return selected


def _feature_state():
    return {
        "rating": 1500.0,
        "results": deque(maxlen=20),
        "recent_timestamps": deque(),
        "total_maps": 0,
    }


def build_walk_forward_features(matches, training_start, training_end):
    """Build pre-match-only features; maps sharing a timestamp see the same prior state."""
    state = defaultdict(_feature_state)
    rows = []
    ordered, conflicts = deduplicate_matches(matches)
    groups = defaultdict(list)
    for match in ordered:
        if match["start_time"] > training_end:
            continue
        groups[int(match["start_time"])].append(match)

    for stamp in sorted(groups):
        time_group = groups[stamp]
        deltas = defaultdict(float)
        # All maps with this timestamp are predicted from exactly the same state.
        for match in time_group:
            radiant = match["radiant_name"]
            dire = match["dire_name"]
            if not radiant or not dire or radiant.casefold() == dire.casefold():
                continue
            r_state, d_state = state[radiant], state[dire]
            horizon = stamp - 90 * 86400
            while r_state["recent_timestamps"] and r_state["recent_timestamps"][0] < horizon:
                r_state["recent_timestamps"].popleft()
            while d_state["recent_timestamps"] and d_state["recent_timestamps"][0] < horizon:
                d_state["recent_timestamps"].popleft()

            if (
                training_start <= stamp <= training_end
                and min(len(r_state["results"]), len(d_state["results"])) >= 3
            ):
                r_form = sum(r_state["results"]) / len(r_state["results"])
                d_form = sum(d_state["results"]) / len(d_state["results"])
                feature = [
                    1.0,
                    (r_state["rating"] - d_state["rating"]) / 400.0,
                    r_form - d_form,
                    (math.log1p(len(r_state["recent_timestamps"])) -
                     math.log1p(len(d_state["recent_timestamps"]))) / 3.0,
                ]
                rows.append({
                    "match_id": match["match_id"],
                    "start_time": stamp,
                    "features": feature,
                    "label": 1 if match["radiant_win"] else 0,
                    "radiant_name": radiant,
                    "dire_name": dire,
                    "radiant_team_id": str(match.get("radiant_team_id") or ""),
                    "dire_team_id": str(match.get("dire_team_id") or ""),
                })

            expected_radiant = 1.0 / (
                1.0 + 10.0 ** (
                    (d_state["rating"] - r_state["rating"]) / 400.0
                )
            )
            result_radiant = 1.0 if match["radiant_win"] else 0.0
            change = 24.0 * (result_radiant - expected_radiant)
            deltas[radiant] += change
            deltas[dire] -= change

        # Apply simultaneous Elo changes and record results only after every
        # same-timestamp map has been scored, preventing within-timestamp leakage.
        for team, delta in deltas.items():
            state[team]["rating"] += delta
        for match in sorted(time_group, key=lambda row: row["match_id"]):
            radiant, dire = match["radiant_name"], match["dire_name"]
            result_radiant = 1.0 if match["radiant_win"] else 0.0
            state[radiant]["results"].append(result_radiant)
            state[dire]["results"].append(1.0 - result_radiant)
            state[radiant]["recent_timestamps"].append(stamp)
            state[dire]["recent_timestamps"].append(stamp)
            state[radiant]["total_maps"] += 1
            state[dire]["total_maps"] += 1

    latest_state = {}
    for team, item in state.items():
        results = list(item["results"])
        latest_state[team] = {
            "rating": round(item["rating"], 3),
            "recent_form": round(sum(results) / len(results), 5) if results else None,
            "recent_maps": len(results),
            "maps_seen": item["total_maps"],
            "maps_last_90d": len(item["recent_timestamps"]),
        }
    rows.sort(key=lambda row: (row["start_time"], row["match_id"]))
    return rows, latest_state, conflicts

def _sigmoid(value):
    value = max(-35.0, min(35.0, float(value)))
    return 1.0 / (1.0 + math.exp(-value))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _solve_linear_system(matrix, vector):
    size = len(vector)
    augmented = [list(matrix[i]) + [float(vector[i])] for i in range(size)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(augmented[row][col]))
        if abs(augmented[pivot][col]) < 1e-12:
            raise ArithmeticError("Singular logistic-regression Hessian")
        augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        divisor = augmented[col][col]
        for j in range(col, size + 1):
            augmented[col][j] /= divisor
        for row in range(size):
            if row == col:
                continue
            factor = augmented[row][col]
            for j in range(col, size + 1):
                augmented[row][j] -= factor * augmented[col][j]
    return [augmented[i][size] for i in range(size)]


def fit_logistic(features, labels, l2=0.1, max_iterations=80):
    """Small deterministic Newton solver; avoids a heavy ML runtime dependency."""
    if not features or len(features) != len(labels):
        raise ValueError("Non-empty aligned features and labels are required")
    width = len(features[0])
    if width == 0 or any(len(row) != width for row in features):
        raise ValueError("Feature matrix has inconsistent dimensions")
    weights = [0.0] * width
    count = float(len(labels))

    for _ in range(max_iterations):
        gradient = [0.0] * width
        hessian = [[0.0] * width for _ in range(width)]
        for row, label in zip(features, labels):
            probability = _sigmoid(_dot(weights, row))
            error = probability - float(label)
            curvature = max(1e-8, probability * (1.0 - probability))
            for i in range(width):
                gradient[i] += error * row[i]
                for j in range(width):
                    hessian[i][j] += curvature * row[i] * row[j]
        for i in range(width):
            gradient[i] = gradient[i] / count + (l2 * weights[i] if i else 0.0)
            for j in range(width):
                hessian[i][j] /= count
            hessian[i][i] += (l2 if i else 1e-6)

        try:
            step = _solve_linear_system(hessian, gradient)
        except ArithmeticError:
            break
        weights = [weight - delta for weight, delta in zip(weights, step)]
        if max(abs(x) for x in step) < 1e-7:
            break
    return weights


def _validated_metric_inputs(labels, probabilities):
    try:
        labels = list(labels)
        probabilities = list(probabilities)
    except TypeError as exc:
        raise ValueError("Labels and probabilities must be iterable") from exc
    if len(labels) != len(probabilities):
        raise ValueError("Labels and probabilities must be aligned")

    clean_labels = []
    for label in labels:
        if isinstance(label, bool):
            clean_labels.append(int(label))
            continue
        try:
            numeric_label = float(label)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Labels must be binary 0/1 values") from exc
        if not math.isfinite(numeric_label) or numeric_label not in (0.0, 1.0):
            raise ValueError("Labels must be binary 0/1 values")
        clean_labels.append(int(numeric_label))

    clean_probabilities = []
    for probability in probabilities:
        if isinstance(probability, bool):
            raise ValueError("Probabilities must be finite numbers in [0, 1]")
        try:
            numeric_probability = float(probability)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Probabilities must be finite numbers in [0, 1]") from exc
        if (
            not math.isfinite(numeric_probability)
            or not 0.0 <= numeric_probability <= 1.0
        ):
            raise ValueError("Probabilities must be finite numbers in [0, 1]")
        clean_probabilities.append(numeric_probability)
    return clean_labels, clean_probabilities


def _log_loss(labels, probabilities):
    labels, probabilities = _validated_metric_inputs(labels, probabilities)
    if not labels:
        return 0.0
    eps = 1e-12
    return -sum(
        y * math.log(max(eps, min(1.0 - eps, p))) +
        (1 - y) * math.log(max(eps, min(1.0 - eps, 1.0 - p)))
        for y, p in zip(labels, probabilities)
    ) / len(labels)


def _metrics(labels, probabilities, bins=10):
    if isinstance(bins, bool) or not isinstance(bins, int) or bins <= 0:
        raise ValueError("bins must be a positive integer")
    labels, probabilities = _validated_metric_inputs(labels, probabilities)
    if not labels:
        return {"count": 0}
    count = len(labels)
    brier = sum((p - y) ** 2 for y, p in zip(labels, probabilities)) / count
    logloss = _log_loss(labels, probabilities)
    ece = 0.0
    reliability = []
    for index in range(bins):
        low, high = index / bins, (index + 1) / bins
        members = [
            (y, p) for y, p in zip(labels, probabilities)
            if low <= p < high or (index == bins - 1 and p == 1.0)
        ]
        if not members:
            continue
        avg_p = sum(p for _, p in members) / len(members)
        observed = sum(y for y, _ in members) / len(members)
        ece += len(members) / count * abs(avg_p - observed)
        reliability.append({
            "bin": index,
            "count": len(members),
            "mean_probability": round(avg_p, 6),
            "observed_frequency": round(observed, 6),
        })
    accuracy = sum(
        (p >= 0.5) == bool(y) for y, p in zip(labels, probabilities)
    ) / count
    predicted = [probability >= 0.5 for probability in probabilities]
    true_positive = sum(y == 1 and prediction for y, prediction in zip(labels, predicted))
    false_positive = sum(y == 0 and prediction for y, prediction in zip(labels, predicted))
    true_negative = sum(y == 0 and not prediction for y, prediction in zip(labels, predicted))
    false_negative = sum(y == 1 and not prediction for y, prediction in zip(labels, predicted))
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
    f1 = (
        2.0 * precision * recall / (precision + recall)
        if precision + recall else 0.0
    )
    positive_count = sum(labels)
    negative_count = count - positive_count
    roc_auc = None
    if positive_count and negative_count:
        ranked = sorted(zip(probabilities, labels), key=lambda row: row[0])
        positive_rank_sum = 0.0
        index = 0
        next_rank = 1
        while index < count:
            end = index + 1
            while end < count and ranked[end][0] == ranked[index][0]:
                end += 1
            average_rank = (next_rank + next_rank + end - index - 1) / 2.0
            positive_rank_sum += average_rank * sum(
                label for _, label in ranked[index:end]
            )
            next_rank += end - index
            index = end
        roc_auc = (
            positive_rank_sum - positive_count * (positive_count + 1) / 2.0
        ) / (positive_count * negative_count)
    return {
        "count": count,
        "brier_score": round(brier, 6),
        "log_loss": round(logloss, 6),
        f"ece_{bins}_bins": round(ece, 6),
        "accuracy_at_50pct": round(accuracy, 6),
        "classification_threshold": 0.5,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "roc_auc": round(roc_auc, 6) if roc_auc is not None else None,
        "confusion_matrix": {
            "true_positive": true_positive,
            "false_positive": false_positive,
            "true_negative": true_negative,
            "false_negative": false_negative,
        },
        "mean_probability": round(sum(probabilities) / count, 6),
        "observed_frequency": round(sum(labels) / count, 6),
        "reliability_bins": reliability,
    }


def _fit_platt(raw_logits, labels):
    features = [[1.0, float(value)] for value in raw_logits]
    return fit_logistic(features, labels, l2=0.01)



def split_by_timestamp(rows):
    """Split chronologically without dividing matches that share a timestamp."""
    ordered = sorted(rows, key=lambda row: (row["start_time"], row["match_id"]))
    timestamps = sorted({int(row["start_time"]) for row in ordered})
    if not timestamps:
        return [], [], []
    train_index = max(0, int(len(timestamps) * 0.70) - 1)
    calibration_index = max(train_index, int(len(timestamps) * 0.85) - 1)
    train_end = timestamps[train_index]
    calibration_end = timestamps[calibration_index]
    train = [row for row in ordered if row["start_time"] <= train_end]
    calibration = [
        row for row in ordered if train_end < row["start_time"] <= calibration_end
    ]
    test = [row for row in ordered if row["start_time"] > calibration_end]
    return train, calibration, test



PLATT_L2_GRID = (0.03, 0.01, 0.003, 0.001, 0.0003, 0.0001, 0.00003, 0.00001, 0.000003, 0.000001, 0.0000003, 0.0000001, 0.0)
PLATT_CV_START_FRACTION = 0.50
PLATT_CV_END_FRACTIONS = (0.65, 0.75, 0.85, 1.0)
PLATT_CV_MIN_TRAIN = 100
PLATT_CV_MIN_VALIDATION = 20
PLATT_SELECTION_TOLERANCE = 0.000001
MIN_TEAM_HOLDOUT_DIAGNOSTIC = 30


def _select_platt_regularization(raw_logits, labels, timestamps):
    """Select Platt L2 only from expanding, chronological folds inside the calibration window."""
    ordered = sorted(
        zip(timestamps, raw_logits, labels),
        key=lambda item: int(item[0]),
    )
    unique_timestamps = sorted({int(item[0]) for item in ordered})
    start_index = int(len(unique_timestamps) * PLATT_CV_START_FRACTION)
    if start_index < 1 or len(unique_timestamps) - start_index < 3:
        return 0.001, {
            "method": "expanding_time_series_cv",
            "status": "FALLBACK_INSUFFICIENT_CALIBRATION_WINDOW",
            "selected_l2": 0.001,
            "fold_count": 0,
            "cv_observations": 0,
            "selection_metric": "pooled_oof_log_loss",
            "candidates": {},
        }

    candidates = {}
    for penalty in PLATT_L2_GRID:
        validation_labels = []
        validation_probabilities = []
        folds = []
        previous_index = start_index
        for fraction in PLATT_CV_END_FRACTIONS:
            end_index = min(
                len(unique_timestamps),
                max(previous_index + 1, int(len(unique_timestamps) * fraction)),
            )
            if end_index <= previous_index:
                continue
            train_end = unique_timestamps[previous_index - 1]
            validation_end = unique_timestamps[end_index - 1]
            train_rows = [item for item in ordered if int(item[0]) <= train_end]
            validation_rows = [
                item for item in ordered
                if train_end < int(item[0]) <= validation_end
            ]
            if (
                len(train_rows) < PLATT_CV_MIN_TRAIN
                or len(validation_rows) < PLATT_CV_MIN_VALIDATION
            ):
                previous_index = end_index
                continue

            weights = fit_logistic(
                [[1.0, float(item[1])] for item in train_rows],
                [int(item[2]) for item in train_rows],
                l2=penalty,
            )
            fold_labels = [int(item[2]) for item in validation_rows]
            fold_probabilities = [
                _sigmoid(_dot(weights, [1.0, float(item[1])]))
                for item in validation_rows
            ]
            validation_labels.extend(fold_labels)
            validation_probabilities.extend(fold_probabilities)
            folds.append({
                "train_count": len(train_rows),
                "validation_count": len(validation_rows),
                "log_loss": round(_log_loss(fold_labels, fold_probabilities), 6),
                "brier_score": round(
                    sum((p - y) ** 2 for p, y in zip(fold_probabilities, fold_labels))
                    / max(1, len(fold_labels)),
                    6,
                ),
            })
            previous_index = end_index

        if validation_labels:
            candidates[str(penalty)] = {
                "fold_count": len(folds),
                "cv_observations": len(validation_labels),
                "pooled_log_loss": round(
                    _log_loss(validation_labels, validation_probabilities), 6
                ),
                "pooled_brier_score": round(
                    sum((p - y) ** 2 for p, y in zip(validation_probabilities, validation_labels))
                    / len(validation_labels),
                    6,
                ),
                "folds": folds,
            }

    if not candidates:
        return 0.001, {
            "method": "expanding_time_series_cv",
            "status": "FALLBACK_NO_VALID_FOLDS",
            "selected_l2": 0.001,
            "fold_count": 0,
            "cv_observations": 0,
            "selection_metric": "pooled_oof_log_loss",
            "candidates": {},
        }

    best_score = min(row["pooled_log_loss"] for row in candidates.values())
    eligible = [
        float(penalty)
        for penalty, row in candidates.items()
        if row["pooled_log_loss"] <= best_score + PLATT_SELECTION_TOLERANCE
    ]
    selected = max(eligible)  # Prefer stronger regularization only within a 1e-6 OOF LogLoss tie.
    selected_row = candidates[str(selected)]
    return selected, {
        "method": "expanding_time_series_cv",
        "status": "SELECTED",
        "selected_l2": selected,
        "selection_metric": "pooled_oof_log_loss",
        "selection_tolerance": PLATT_SELECTION_TOLERANCE,
        "best_cv_log_loss": round(best_score, 6),
        "selected_cv_log_loss": selected_row["pooled_log_loss"],
        "fold_count": selected_row["fold_count"],
        "cv_observations": selected_row["cv_observations"],
        "candidates": candidates,
    }


def _team_holdout_coverage(matches, test_rows, probabilities, top_teams, start_ts, end_ts):
    """Report coverage for each selected Top-N team using one shared pooled model."""
    history_counts = defaultdict(int)
    for match in matches:
        stamp = int(match.get("start_time") or 0)
        if start_ts <= stamp <= end_ts:
            history_counts[_team_name(match.get("radiant_name"))] += 1
            history_counts[_team_name(match.get("dire_name"))] += 1

    team_results = defaultdict(lambda: {"labels": [], "probabilities": []})
    for row, radiant_probability in zip(test_rows, probabilities):
        radiant = _team_name(row.get("radiant_name"))
        dire = _team_name(row.get("dire_name"))
        if radiant:
            team_results[radiant]["labels"].append(int(row["label"]))
            team_results[radiant]["probabilities"].append(float(radiant_probability))
        if dire:
            team_results[dire]["labels"].append(1 - int(row["label"]))
            team_results[dire]["probabilities"].append(1.0 - float(radiant_probability))

    team_rows = []
    top_teams = top_teams if isinstance(top_teams, list) else []
    for team in top_teams:
        if not isinstance(team, dict):
            continue
        name = _team_name(team.get("name"))
        if not name:
            continue
        labels = team_results[name]["labels"]
        team_probabilities = team_results[name]["probabilities"]
        total_history = history_counts.get(name, 0)
        holdout_count = len(labels)
        if holdout_count == 0:
            status = "NO_HOLDOUT_OBSERVATIONS"
        elif holdout_count < MIN_TEAM_HOLDOUT_DIAGNOSTIC:
            status = "INSUFFICIENT_TEAM_HOLDOUT"
        else:
            status = "SHARED_MODEL_DIAGNOSTIC_ONLY"
        team_rows.append({
            "team_id": str(team.get("team_id") or ""),
            "name": name,
            "rank": team.get("rank"),
            "activity_status": team.get("activity_status", "UNKNOWN"),
            "history_maps_lookback": total_history,
            "holdout_maps": holdout_count,
            "status": status,
            "individual_calibrator_trained": False,
            "holdout_metrics": (
                _metrics(labels, team_probabilities, bins=5)
                if holdout_count >= MIN_TEAM_HOLDOUT_DIAGNOSTIC
                else None
            ),
        })

    active = [row for row in team_rows if row["activity_status"] == "ACTIVE"]
    return {
        "scope": "ONE_SHARED_GLOBAL_MAP_MODEL_WITH_TOP_N_TEAM_HOLDOUT_DIAGNOSTICS",
        "individual_team_models": 0,
        "individual_calibrators": 0,
        "minimum_team_holdout_maps_for_diagnostic": MIN_TEAM_HOLDOUT_DIAGNOSTIC,
        "top_n_requested": len(team_rows),
        "top_n_active": len(active),
        "top_n_recent_365d": sum(
            row["activity_status"] in {"ACTIVE", "RECENT_365D"}
            for row in team_rows
        ),
        "top_n_with_lookback_history": sum(row["history_maps_lookback"] > 0 for row in team_rows),
        "top_n_with_minimum_holdout_sample": sum(
            row["holdout_maps"] >= MIN_TEAM_HOLDOUT_DIAGNOSTIC for row in team_rows
        ),
        "teams": team_rows,
    }



def _load_owner_top10_teams():
    """Load the owner-selected Top-10 identity map without changing the model cohort."""
    try:
        payload = json.loads(OWNER_TOP10_IDENTITY_MAP_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    teams = payload.get("teams") if isinstance(payload, dict) else None
    return [row for row in teams if isinstance(row, dict)] if isinstance(teams, list) else []


def _owner_top10_holdout_coverage(
    matches,
    train_rows,
    calibration_rows,
    test_rows,
    probabilities,
    start_ts,
    end_ts,
    owner_teams=None,
):
    """Diagnose the shared global map model on the owner's exact OpenDota Top-10 IDs."""
    owner_teams = owner_teams if isinstance(owner_teams, list) else _load_owner_top10_teams()
    history_counts = defaultdict(int)
    for match in matches if isinstance(matches, list) else []:
        try:
            stamp = int(match.get("start_time") or 0)
        except (TypeError, ValueError):
            continue
        if not (start_ts <= stamp <= end_ts):
            continue
        for field in ("radiant_team_id", "dire_team_id"):
            team_id = str(match.get(field) or "").strip()
            if team_id:
                history_counts[team_id] += 1

    def split_counts(rows):
        counts = defaultdict(int)
        for row in rows if isinstance(rows, list) else []:
            for field in ("radiant_team_id", "dire_team_id"):
                team_id = str(row.get(field) or "").strip()
                if team_id:
                    counts[team_id] += 1
        return counts

    train_counts = split_counts(train_rows)
    calibration_counts = split_counts(calibration_rows)
    test_counts = split_counts(test_rows)
    results = defaultdict(lambda: {"labels": [], "probabilities": []})
    for row, radiant_probability in zip(test_rows, probabilities):
        radiant_id = str(row.get("radiant_team_id") or "").strip()
        dire_id = str(row.get("dire_team_id") or "").strip()
        if radiant_id:
            results[radiant_id]["labels"].append(int(row["label"]))
            results[radiant_id]["probabilities"].append(float(radiant_probability))
        if dire_id:
            results[dire_id]["labels"].append(1 - int(row["label"]))
            results[dire_id]["probabilities"].append(1.0 - float(radiant_probability))

    team_rows = []
    seen_ids = set()
    for team in owner_teams:
        team_id = str(team.get("opendota_team_id") or "").strip()
        if not team_id or team_id in seen_ids:
            continue
        seen_ids.add(team_id)
        labels = results[team_id]["labels"]
        team_probabilities = results[team_id]["probabilities"]
        holdout_count = test_counts.get(team_id, 0)
        probabilities_complete = len(labels) == holdout_count
        if holdout_count == 0:
            status = "NO_HOLDOUT_OBSERVATIONS"
        elif not probabilities_complete:
            status = "MODEL_NOT_FIT_OR_INCOMPLETE_HOLDOUT_OUTPUT"
        elif holdout_count < MIN_TEAM_HOLDOUT_DIAGNOSTIC:
            status = "INSUFFICIENT_TEAM_HOLDOUT"
        else:
            status = "SHARED_MODEL_DIAGNOSTIC_ONLY"
        team_rows.append({
            "dota2ty_team_key": team.get("dota2ty_team_key"),
            "canonical_name": team.get("canonical_name"),
            "source_rank": team.get("source_rank"),
            "cito_team_id": str(team.get("cito_team_id") or ""),
            "opendota_team_id": team_id,
            "mapping_status": team.get("mapping_status", "UNKNOWN"),
            "identity_scope": "EXACT_OPENDOTA_ID_CURRENT_CROSSWALK_HISTORICAL_VALIDITY_UNPROVEN",
            "history_maps_lookback": history_counts.get(team_id, 0),
            "train_maps": train_counts.get(team_id, 0),
            "calibration_maps": calibration_counts.get(team_id, 0),
            "holdout_maps": holdout_count,
            "status": status,
            "individual_calibrator_trained": False,
            "holdout_metrics": (
                _metrics(labels, team_probabilities, bins=5)
                if probabilities_complete and holdout_count >= MIN_TEAM_HOLDOUT_DIAGNOSTIC
                else None
            ),
        })

    return {
        "scope": "ONE_SHARED_GLOBAL_MAP_MODEL_WITH_OWNER_SELECTED_TOP10_HOLDOUT_DIAGNOSTICS",
        "identity_key": "exact_opendota_team_id",
        "individual_team_models": 0,
        "individual_calibrators": 0,
        "minimum_team_holdout_maps_for_diagnostic": MIN_TEAM_HOLDOUT_DIAGNOSTIC,
        "top_n_requested": len(team_rows),
        "top_n_with_lookback_history": sum(row["history_maps_lookback"] > 0 for row in team_rows),
        "top_n_with_minimum_holdout_sample": sum(
            row["holdout_maps"] >= MIN_TEAM_HOLDOUT_DIAGNOSTIC for row in team_rows
        ),
        "teams": team_rows,
    }


def fit_temporal_calibration(matches, now=None, lookback_days=LOOKBACK_DAYS, top_teams=None, history_complete=True):
    """Train on older data, calibrate on the next block, and test on the newest block."""
    now_dt = parse_time(now) if now is not None else _utc_now()
    if now_dt is None:
        now_dt = _utc_now()
    end_ts = int(now_dt.timestamp())
    start_ts = int((now_dt - timedelta(days=lookback_days)).timestamp())
    rows, latest_state, conflicts = build_walk_forward_features(
        matches, start_ts, end_ts
    )
    count = len(rows)
    train_rows, calibration_rows, test_rows = split_by_timestamp(rows)

    report = {
        "schema_version": 1,
        "trained_at_utc": now_dt.isoformat(),
        "training_period": {
            "start_utc": datetime.fromtimestamp(start_ts, timezone.utc).isoformat(),
            "end_utc": now_dt.isoformat(),
            "lookback_days": lookback_days,
        },
        "method": "chronological_70_15_15_logistic_then_platt",
        "target": "radiant_map_win",
        "features": list(FEATURE_NAMES),
        "sample_counts": {
            "total": count,
            "train": len(train_rows),
            "calibration": len(calibration_rows),
            "test": len(test_rows),
        },
        "conflicting_match_ids_dropped": conflicts,
        "model_status": "INSUFFICIENT_SAMPLE",
        "numeric_probabilities_allowed": False,
        "quality_gates": {
            "history_complete_required": True,
            "minimum_total_samples": MIN_TOTAL_SAMPLES,
            "minimum_calibration_samples": MIN_CALIBRATION_SAMPLES,
            "minimum_test_samples": MIN_TEST_SAMPLES,
            "maximum_test_ece": 0.10,
            "maximum_test_brier": 0.245,
            "maximum_test_log_loss": 0.69,
            "calibration_slope_range": [0.5, 1.5],
            "calibration_intercept_absolute_max": 0.35,
        },
        "metrics": {},
        "calibration_selection": None,
        "team_coverage": None,
        "owner_team_coverage": None,
        "latest_team_state": latest_state,
        "model": None,
        "blockers": [],
    }

    if (
        count < MIN_TOTAL_SAMPLES
        or len(calibration_rows) < MIN_CALIBRATION_SAMPLES
        or len(test_rows) < MIN_TEST_SAMPLES
    ):
        report["blockers"].append(
            "Недостаточно исторических карт для временного train/calibration/test-разбиения."
        )
        report["owner_team_coverage"] = _owner_top10_holdout_coverage(
            matches, train_rows, calibration_rows, test_rows, [],
            start_ts, end_ts,
        )
        return report

    model_weights = fit_logistic(
        [row["features"] for row in train_rows],
        [row["label"] for row in train_rows],
        l2=0.15,
    )
    calibration_logits = [
        _dot(model_weights, row["features"]) for row in calibration_rows
    ]
    calibration_labels = [row["label"] for row in calibration_rows]
    platt_l2, calibration_selection = _select_platt_regularization(
        calibration_logits,
        calibration_labels,
        [row["start_time"] for row in calibration_rows],
    )
    platt_weights = fit_logistic(
        [[1.0, float(value)] for value in calibration_logits],
        calibration_labels,
        l2=platt_l2,
    )

    test_logits = [_dot(model_weights, row["features"]) for row in test_rows]
    test_labels = [row["label"] for row in test_rows]
    raw_probabilities = [_sigmoid(value) for value in test_logits]
    calibrated_probabilities = [
        _sigmoid(_dot(platt_weights, [1.0, value])) for value in test_logits
    ]
    raw_metrics = _metrics(test_labels, raw_probabilities)
    calibrated_metrics = _metrics(test_labels, calibrated_probabilities)
    # A holdout calibration diagnostic must be unregularized. L2 would shrink
    # the fitted logit slope toward zero, so it would no longer be the standard
    # calibration slope/intercept diagnostic (ideal slope=1, intercept=0).
    calibration_diagnostic = fit_logistic(
        [[1.0, math.log(max(1e-12, p) / max(1e-12, 1.0 - p))]
         for p in calibrated_probabilities],
        test_labels,
        l2=0.0,
        max_iterations=200,
    )
    slope = calibration_diagnostic[1]
    intercept = calibration_diagnostic[0]

    gates = report["quality_gates"]
    quality_checks = {
        "test_ece": {
            "value": calibrated_metrics["ece_10_bins"],
            "limit": gates["maximum_test_ece"],
            "passed": calibrated_metrics["ece_10_bins"] <= gates["maximum_test_ece"],
        },
        "test_brier": {
            "value": calibrated_metrics["brier_score"],
            "limit": gates["maximum_test_brier"],
            "passed": calibrated_metrics["brier_score"] <= gates["maximum_test_brier"],
        },
        "test_log_loss": {
            "value": calibrated_metrics["log_loss"],
            "limit": gates["maximum_test_log_loss"],
            "passed": calibrated_metrics["log_loss"] <= gates["maximum_test_log_loss"],
        },
        "holdout_calibration_slope": {
            "value": round(slope, 6),
            "allowed_range": gates["calibration_slope_range"],
            "passed": gates["calibration_slope_range"][0] <= slope <= gates["calibration_slope_range"][1],
        },
        "holdout_calibration_intercept": {
            "value": round(intercept, 6),
            "absolute_limit": gates["calibration_intercept_absolute_max"],
            "passed": abs(intercept) <= gates["calibration_intercept_absolute_max"],
        },
        "history_completeness": {
            "value": bool(history_complete),
            "limit": True,
            "passed": bool(history_complete),
        },
    }
    failed_quality_gates = [
        name for name, check in quality_checks.items() if not check["passed"]
    ]
    passed = not failed_quality_gates
    report["metrics"] = {
        "uncalibrated_holdout": raw_metrics,
        "calibrated_holdout": calibrated_metrics,
        "holdout_calibration_diagnostic": {
            "intercept": round(intercept, 6),
            "slope": round(slope, 6),
            "method": "unregularized_logistic_diagnostic",
        },
        "chance_baseline": _metrics(test_labels, [0.5] * len(test_labels)),
    }
    report["calibration_selection"] = calibration_selection
    report["team_coverage"] = _team_holdout_coverage(
        matches,
        test_rows,
        calibrated_probabilities,
        top_teams,
        start_ts,
        end_ts,
    )
    report["owner_team_coverage"] = _owner_top10_holdout_coverage(
        matches,
        train_rows,
        calibration_rows,
        test_rows,
        calibrated_probabilities,
        start_ts,
        end_ts,
    )
    report["quality_check_results"] = quality_checks
    report["failed_quality_gates"] = failed_quality_gates
    report["model_status"] = "CALIBRATED" if passed else "CALIBRATION_FAILED"
    report["numeric_probabilities_allowed"] = bool(passed)
    report["blockers"] = (
        []
        if passed
        else [
            f"Порог не пройден: {name} = {quality_checks[name]['value']}; "
            f"условие: {quality_checks[name].get('limit', quality_checks[name].get('allowed_range', quality_checks[name].get('absolute_limit')))}."
            for name in failed_quality_gates
        ]
    )
    report["history_complete"] = bool(history_complete)
    report["model"] = {
        "base_weights": [round(x, 12) for x in model_weights],
        "platt_weights": [round(x, 12) for x in platt_weights],
        "platt_l2": platt_l2,
        "feature_names": list(FEATURE_NAMES),
        "train_end_utc": datetime.fromtimestamp(
            train_rows[-1]["start_time"], timezone.utc
        ).isoformat(),
        "calibration_end_utc": datetime.fromtimestamp(
            calibration_rows[-1]["start_time"], timezone.utc
        ).isoformat(),
        "test_start_utc": datetime.fromtimestamp(
            test_rows[0]["start_time"], timezone.utc
        ).isoformat(),
        "train_match_ids": len(train_rows),
        "calibration_match_ids": len(calibration_rows),
        "test_match_ids": len(test_rows),
    }
    return report


def predict_map_probability(model_report, team_radiant, team_dire):
    """Return a calibrated Radiant win estimate only for finite model/state inputs."""
    if (
        not isinstance(model_report, dict)
        or model_report.get("model_status") != "CALIBRATED"
        or model_report.get("numeric_probabilities_allowed") is not True
    ):
        return {"status": "WAIT_MODEL_NOT_CALIBRATED", "probability": None}

    def finite_number(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    model = model_report.get("model")
    states = model_report.get("latest_team_state")
    if not isinstance(model, dict) or not isinstance(states, dict):
        return {"status": "WAIT_INVALID_MODEL", "probability": None}
    weights_raw = model.get("base_weights")
    platt_raw = model.get("platt_weights")
    if not isinstance(weights_raw, (list, tuple)) or not isinstance(platt_raw, (list, tuple)):
        return {"status": "WAIT_INVALID_MODEL", "probability": None}
    if len(weights_raw) != 4 or len(platt_raw) != 2:
        return {"status": "WAIT_INVALID_MODEL", "probability": None}
    weights = [finite_number(value) for value in weights_raw]
    platt = [finite_number(value) for value in platt_raw]
    if any(value is None for value in weights + platt):
        return {"status": "WAIT_INVALID_MODEL", "probability": None}

    r_name, d_name = _team_name(team_radiant), _team_name(team_dire)
    if not r_name or not d_name or r_name.casefold() == d_name.casefold():
        return {"status": "WAIT_INVALID_TEAM_IDENTITY", "probability": None}
    r_state, d_state = states.get(r_name), states.get(d_name)
    if not isinstance(r_state, dict) or not isinstance(d_state, dict):
        return {"status": "WAIT_INSUFFICIENT_TEAM_HISTORY", "probability": None}

    r_maps_seen = finite_number(r_state.get("maps_seen"))
    d_maps_seen = finite_number(d_state.get("maps_seen"))
    r_rating = finite_number(r_state.get("rating"))
    d_rating = finite_number(d_state.get("rating"))
    r_form = finite_number(r_state.get("recent_form"))
    d_form = finite_number(d_state.get("recent_form"))
    r_recent = finite_number(r_state.get("maps_last_90d", 0))
    d_recent = finite_number(d_state.get("maps_last_90d", 0))
    if any(value is None for value in (
        r_maps_seen, d_maps_seen, r_rating, d_rating, r_form, d_form,
        r_recent, d_recent,
    )):
        return {"status": "WAIT_INVALID_TEAM_STATE", "probability": None}
    if min(r_maps_seen, d_maps_seen) < 3:
        return {"status": "WAIT_INSUFFICIENT_TEAM_HISTORY", "probability": None}
    if (
        not r_maps_seen.is_integer()
        or not d_maps_seen.is_integer()
        or not r_recent.is_integer()
        or not d_recent.is_integer()
        or min(r_recent, d_recent) < 0
        or not 0.0 <= r_form <= 1.0
        or not 0.0 <= d_form <= 1.0
    ):
        return {"status": "WAIT_INVALID_TEAM_STATE", "probability": None}

    features = [
        1.0,
        (r_rating - d_rating) / 400.0,
        r_form - d_form,
        (math.log1p(r_recent) - math.log1p(d_recent)) / 3.0,
    ]
    if any(not math.isfinite(value) for value in features):
        return {"status": "WAIT_INVALID_TEAM_STATE", "probability": None}
    raw_logit = _dot(weights, features)
    calibrated_logit = _dot(platt, [1.0, raw_logit])
    if not math.isfinite(raw_logit) or not math.isfinite(calibrated_logit):
        return {"status": "WAIT_INVALID_MODEL", "probability": None}
    probability = _sigmoid(calibrated_logit)
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        return {"status": "WAIT_INVALID_MODEL", "probability": None}
    return {
        "status": "CALIBRATED",
        "market": "map_winner",
        "radiant_team": r_name,
        "dire_team": d_name,
        "radiant_win_probability": round(probability, 6),
        "dire_win_probability": round(1.0 - probability, 6),
        "feature_values": {
            "elo_diff_400": round(features[1], 6),
            "form_diff_20": round(features[2], 6),
            "activity_diff_90_log": round(features[3], 6),
        },
        "model_role": "independent_pre_match_baseline",
        "bookmaker_data_used": False,
    }


def _paths(data_dir=None):
    root = Path(data_dir or os.getenv("DATA_DIR", "data/runtime"))
    return (
        root / HISTORY_FILENAME,
        root / MODEL_FILENAME,
        root / REPORT_FILENAME,
    )


def _write_gzip_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(temporary, "wt", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
    temporary.replace(path)


def _read_gzip_json(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def run_initial_backfill(
    data_dir=None,
    lookback_days=LOOKBACK_DAYS,
    warmup_days=WARMUP_DAYS,
    team_limit=DEFAULT_TEAM_LIMIT,
    pause_seconds=1.2,
    now=None,
    team_fetcher=None,
    match_fetcher=None,
    sleep_fn=time.sleep,
    history_page_fetcher=None,
    max_pages=MAX_PRO_MATCH_PAGES,
):
    """Build the historical model from the deepest available pro-match feed."""
    now_dt = parse_time(now) if now is not None else _utc_now()
    if now_dt is None:
        now_dt = _utc_now()
    end_ts = int(now_dt.timestamp())
    training_start = now_dt - timedelta(days=lookback_days)
    warmup_start = training_start - timedelta(days=warmup_days)
    # Start cursor pagination at the Unix epoch so the provider's entire
    # available pro-match history can be exhausted, not merely a recent window.
    warmup_start_ts = 0

    # Keep /teams as a secondary current-rating/identity source, but never let
    # its short directory response limit the historical match universe.
    team_fetcher = team_fetcher or fetch_teams
    try:
        team_response = team_fetcher()
    except Exception as exc:
        team_response = {"status": "ERROR", "teams": [], "meta": {"error": type(exc).__name__}}
    raw_teams = team_response.get("teams") if isinstance(team_response, dict) else None
    official_teams = normalize_top_teams(
        raw_teams,
        limit=team_limit,
        now=now_dt,
        active_only=True,
    ) if isinstance(raw_teams, list) else []

    collected = collect_paginated_pro_history(
        warmup_start_ts,
        end_ts,
        page_fetcher=history_page_fetcher,
        max_pages=max_pages,
        pause_seconds=pause_seconds,
        sleep_fn=sleep_fn,
    )
    if not collected["matches"]:
        raise RuntimeError(
            "OpenDota paginated /proMatches history returned no usable maps "
            f"(pages={collected['pages_requested']}, errors={collected['errors'][:2]})"
        )

    _, latest_state, _ = build_walk_forward_features(
        collected["matches"],
        warmup_start_ts,
        end_ts,
    )
    history_teams = build_history_team_universe(
        collected["matches"],
        latest_state,
        now=now_dt,
        lookback_start_timestamp=int(training_start.timestamp()),
        limit=team_limit,
    )

    # The operational Top-10 must be selected from historical match evidence.
    # The current directory may enrich matching IDs/metadata but must not inject
    # teams with no history into the ranking.
    teams = merge_history_and_official_teams(
        history_teams,
        official_teams=official_teams,
        limit=team_limit,
        include_official_only=False,
    )

    if not teams:
        raise RuntimeError("No identifiable teams were found in the paginated pro-match history.")
    set_dynamic_teams(teams)

    collection = {
        **{key: value for key, value in collected.items() if key != "matches"},
        "team_count_requested": int(team_limit),
        "team_count_successful": len(teams),
        "team_count_failed": 0,
        "top_team_count_from_pro_matches": len(history_teams),
        "official_directory_active_count": len(official_teams),
        "official_directory_status": (
            team_response.get("status", "UNKNOWN")
            if isinstance(team_response, dict) else "INVALID_RESPONSE"
        ),
        "ranking_method": "walk_forward_elo_from_paginated_professional_match_history",
        "lookback_days": int(lookback_days),
        "warmup_days": int(warmup_days),
        "team_limit": int(team_limit),
        "history_complete": bool(collected.get("history_complete")),
        "history_stop_reason": collected.get("stop_reason"),
        "history_mode": "PROVIDER_EXHAUSTION" if warmup_start_ts == 0 else "BOUNDED_DATE_WINDOW",
        "provider_history_start_utc": datetime.fromtimestamp(warmup_start_ts, timezone.utc).isoformat(),
        "earliest_match_utc": (
            datetime.fromtimestamp(collected["matches"][0]["start_time"], timezone.utc).isoformat()
            if collected.get("matches") else None
        ),
        "latest_match_utc": (
            datetime.fromtimestamp(collected["matches"][-1]["start_time"], timezone.utc).isoformat()
            if collected.get("matches") else None
        ),
        "history_span_days": round(
            (collected["matches"][-1]["start_time"] - collected["matches"][0]["start_time"]) / 86400,
            2,
        ) if len(collected.get("matches") or []) >= 2 else 0.0,
        "training_start_utc": training_start.isoformat(),
        "warmup_start_utc": datetime.fromtimestamp(warmup_start_ts, timezone.utc).isoformat(),
    }
    dataset = {
        "schema_version": 2,
        "source": "OpenDota /proMatches with less_than_match_id pagination",
        "created_at_utc": now_dt.isoformat(),
        "training_start_utc": training_start.isoformat(),
        "warmup_start_utc": datetime.fromtimestamp(warmup_start_ts, timezone.utc).isoformat(),
        "training_end_utc": now_dt.isoformat(),
        "lookback_days": lookback_days,
        "warmup_days": warmup_days,
        "top_team_count": len(teams),
        "top_teams": teams,
        "official_opendota_teams": official_teams,
        "history_complete": bool(collected.get("history_complete")),
        "collection": collection,
        "matches": collected["matches"],
    }
    rows_path, model_path, report_path = _paths(data_dir)
    _write_gzip_json(rows_path, dataset)
    report = fit_temporal_calibration(
        dataset["matches"],
        now=now_dt,
        lookback_days=lookback_days,
        top_teams=teams,
        history_complete=bool(collected.get("history_complete")),
    )
    report["dataset"] = {
        **collection,
        "top_team_count": len(teams),
        "maps_including_warmup": len(dataset["matches"]),
    }
    report["team_universe"] = {
        "ranking_method": collection["ranking_method"],
        "top_n_requested": int(team_limit),
        "team_count_returned": len(teams),
        "active_180d_count": sum(row.get("activity_status") == "ACTIVE" for row in teams),
        "recent_365d_count": sum(
            row.get("activity_status") in {"ACTIVE", "RECENT_365D"} for row in teams
        ),
        "official_directory_active_count": len(official_teams),
    }
    _write_json(model_path, report.get("model") or {})
    _write_json(report_path, report)
    return report


def _owner_top10_diagnostics_from_saved_model(matches, report):
    """Refresh owner Top-10 diagnostics from saved weights without fitting a new model."""
    period = report.get("training_period") if isinstance(report, dict) else {}
    period = period if isinstance(period, dict) else {}
    start_dt = parse_time(period.get("start_utc"))
    end_dt = parse_time(period.get("end_utc"))
    if start_dt is None or end_dt is None:
        return _owner_top10_holdout_coverage(
            matches, [], [], [], [], 0, int(_utc_now().timestamp())
        )

    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    rows, _, _ = build_walk_forward_features(matches, start_ts, end_ts)
    train_rows, calibration_rows, test_rows = split_by_timestamp(rows)

    probabilities = []
    model = report.get("model") if isinstance(report, dict) else None
    model = model if isinstance(model, dict) else {}
    base_weights = model.get("base_weights")
    platt_weights = model.get("platt_weights")
    model_is_usable = (
        report.get("model_status") == "CALIBRATED"
        and report.get("numeric_probabilities_allowed") is True
        and isinstance(base_weights, list)
        and len(base_weights) == len(FEATURE_NAMES) + 1
        and isinstance(platt_weights, list)
        and len(platt_weights) == 2
    )
    if model_is_usable:
        for row in test_rows:
            raw_logit = _dot(base_weights, row["features"])
            probabilities.append(
                _sigmoid(_dot(platt_weights, [1.0, raw_logit]))
            )

    return _owner_top10_holdout_coverage(
        matches,
        train_rows,
        calibration_rows,
        test_rows,
        probabilities,
        start_ts,
        end_ts,
    )


def update_from_recent_pro_matches(
    data_dir,
    pro_matches,
    store=None,
    now=None,
    refit_interval=REFIT_EVERY_NEW_MAPS,
):
    """Merge newly completed pro maps and refit only after each 10 new outcomes."""
    history_path, model_path, report_path = _paths(data_dir)
    if not history_path.exists():
        return {
            "model_status": "NOT_INITIALIZED",
            "numeric_probabilities_allowed": False,
            "new_maps_since_last_fit": 0,
            "blockers": ["Сначала требуется первичная историческая загрузка Top-150."],
        }
    dataset = _read_gzip_json(history_path)
    now_dt = parse_time(now) if now is not None else _utc_now()
    if now_dt is None:
        now_dt = _utc_now()
    warmup_start = parse_time(dataset.get("warmup_start_utc"))
    training_end = int(now_dt.timestamp())
    warmup_start_ts = int(warmup_start.timestamp()) if warmup_start else training_end - (LOOKBACK_DAYS + WARMUP_DAYS) * 86400

    existing = dataset.get("matches") or []
    existing_ids = {str(row.get("match_id")) for row in existing}
    additions = []
    for raw in pro_matches if isinstance(pro_matches, list) else []:
        row = normalize_pro_match(raw)
        if not row or row["match_id"] in existing_ids:
            continue
        if warmup_start_ts <= row["start_time"] <= training_end:
            additions.append(row)
            existing_ids.add(row["match_id"])
    if additions:
        merged, conflicts = deduplicate_matches([*existing, *additions])
        dataset["matches"] = merged
        dataset["collection"]["incremental_conflicts_dropped"] = (
            dataset["collection"].get("incremental_conflicts_dropped", 0) + conflicts
        )
        dataset["collection"]["incremental_maps_added"] = (
            dataset["collection"].get("incremental_maps_added", 0) + len(additions)
        )
        dataset["updated_at_utc"] = now_dt.isoformat()
        _write_gzip_json(history_path, dataset)

    new_since_fit = int(store.get_state("calibration_new_maps_since_fit", 0) or 0) if store else 0
    new_since_fit += len(additions)
    previous_report = {}
    if report_path.exists():
        try:
            previous_report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous_report = {}
    did_refit = new_since_fit >= max(1, int(refit_interval))
    report = previous_report
    if did_refit:
        history_complete = dataset.get("history_complete")
        if history_complete is None:
            history_complete = True  # Preserve legacy artifacts created before cursor pagination.

        # Refresh the operational team ranking from the accumulated, point-in-time
        # pro history whenever a model refit is due; new challengers can enter Top 150.
        history_start_ts = training_end - int(dataset.get("lookback_days", LOOKBACK_DAYS)) * 86400
        _, latest_state, _ = build_walk_forward_features(
            dataset["matches"],
            warmup_start_ts,
            training_end,
        )
        history_teams = build_history_team_universe(
            dataset["matches"],
            latest_state,
            now=now_dt,
            lookback_start_timestamp=history_start_ts,
            limit=int(dataset.get("team_limit", DEFAULT_TEAM_LIMIT)),
        )
        refreshed_teams = merge_history_and_official_teams(
            history_teams,
            official_teams=dataset.get("official_opendota_teams") or [],
            limit=int(dataset.get("team_limit", DEFAULT_TEAM_LIMIT)),
            include_official_only=False,
        )
        if refreshed_teams:
            dataset["top_teams"] = refreshed_teams
            dataset["top_team_count"] = len(refreshed_teams)
            dataset["updated_team_universe_at_utc"] = now_dt.isoformat()
            set_dynamic_teams(refreshed_teams)
            dataset["collection"]["top_team_count"] = len(refreshed_teams)
            dataset["collection"]["active_180d_count"] = sum(
                row.get("activity_status") == "ACTIVE" for row in refreshed_teams
            )
            dataset["collection"]["recent_365d_count"] = sum(
                row.get("activity_status") in {"ACTIVE", "RECENT_365D"}
                for row in refreshed_teams
            )

        _write_gzip_json(history_path, dataset)
        report = fit_temporal_calibration(
            dataset["matches"],
            now=now_dt,
            lookback_days=int(dataset.get("lookback_days", LOOKBACK_DAYS)),
            top_teams=dataset.get("top_teams") or [],
            history_complete=bool(history_complete),
        )
        report["dataset"] = {
            **(dataset.get("collection") or {}),
            "top_team_count": dataset.get("top_team_count"),
            "maps_including_warmup": len(dataset.get("matches") or []),
            "incremental_maps_added_total": (dataset.get("collection") or {}).get("incremental_maps_added", 0),
        }
        report["team_universe"] = {
            "ranking_method": (dataset.get("collection") or {}).get("ranking_method"),
            "top_n_requested": int(dataset.get("team_limit", DEFAULT_TEAM_LIMIT)),
            "team_count_returned": len(dataset.get("top_teams") or []),
            "active_180d_count": sum(
                row.get("activity_status") == "ACTIVE"
                for row in (dataset.get("top_teams") or [])
            ),
            "recent_365d_count": sum(
                row.get("activity_status") in {"ACTIVE", "RECENT_365D"}
                for row in (dataset.get("top_teams") or [])
            ),
            "official_directory_active_count": len(dataset.get("official_opendota_teams") or []),
        }
        _write_json(model_path, report.get("model") or {})
        _write_json(report_path, report)
        new_since_fit = 0
        if store:
            store.set_state("calibration_last_fit_at_utc", now_dt.isoformat())
            store.set_state("calibration_last_fit_match_count", len(dataset["matches"]))
    if report:
        owner_coverage = report.get("owner_team_coverage")
        if (
            not isinstance(owner_coverage, dict)
            or owner_coverage.get("top_n_requested") != 10
        ):
            report["owner_team_coverage"] = _owner_top10_diagnostics_from_saved_model(
                dataset.get("matches") or [], report
            )
            _write_json(report_path, report)

    if store:
        store.set_state("calibration_new_maps_since_fit", new_since_fit)

    if not report:
        report = {
            "model_status": "NOT_INITIALIZED",
            "numeric_probabilities_allowed": False,
            "blockers": ["Отчёт калибровки ещё не создан."],
        }
    return {
        "model_status": report.get("model_status", "NOT_CALIBRATED"),
        "numeric_probabilities_allowed": report.get("numeric_probabilities_allowed", False),
        "sample_counts": report.get("sample_counts", {}),
        "metrics": report.get("metrics", {}),
        "failed_quality_gates": report.get("failed_quality_gates", []),
        "quality_check_results": report.get("quality_check_results", {}),
        "calibration_selection": report.get("calibration_selection"),
        "team_coverage": report.get("team_coverage"),
        "owner_team_coverage": report.get("owner_team_coverage"),
        "team_universe": report.get("team_universe"),
        "dataset": report.get("dataset", {}),
        "history_complete": report.get("history_complete", True),
        # The collector needs the exact fitted artifacts to emit a separate,
        # pre-match map baseline for confirmed live match IDs.
        "model": report.get("model"),
        "latest_team_state": report.get("latest_team_state", {}),
        "new_maps_added_this_cycle": len(additions),
        "new_maps_since_last_fit": new_since_fit,
        "refit_triggered": did_refit,
        "blockers": report.get("blockers", []),
        "trained_at_utc": report.get("trained_at_utc"),
    }


def main():
    parser = argparse.ArgumentParser(description="Top-10 full-history Dota 2 calibration")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS)
    parser.add_argument("--warmup-days", type=int, default=WARMUP_DAYS)
    parser.add_argument("--team-limit", type=int, default=DEFAULT_TEAM_LIMIT)
    parser.add_argument("--pause-seconds", type=float, default=1.2)
    parser.add_argument("--max-pages", type=int, default=MAX_PRO_MATCH_PAGES)
    args = parser.parse_args()
    report = run_initial_backfill(
        data_dir=args.data_dir,
        lookback_days=args.lookback_days,
        warmup_days=args.warmup_days,
        team_limit=args.team_limit,
        pause_seconds=args.pause_seconds,
        max_pages=args.max_pages,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
