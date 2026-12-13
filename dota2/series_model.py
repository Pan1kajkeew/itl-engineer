from __future__ import annotations

import gzip
import json
import math
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .historical_calibration import (
    _dot, _metrics, _select_platt_regularization, _sigmoid,
    fit_logistic, split_by_timestamp,
)
from .quality import parse_time
from .roster_quality import build_roster_quality_report
from .collector_deadline import current_deadline, emit_collector_event


HISTORY_FILENAME = "historical/player_series_observations.json.gz"
MODEL_FILENAME = "calibration/series_model.json"
REPORT_FILENAME = "calibration/series_report.json"
SERIES_LOOKBACK_DAYS = 1095
SERIES_DETAIL_BUDGET_PER_CYCLE = 4
MIN_SERIES_SAMPLES = 1500
MIN_CALIBRATION_SAMPLES = 225
MIN_TEST_SAMPLES = 225
MIN_PLATT_CV_FOLDS = 3
MIN_RECENT_TEST_SERIES_365D = 50
FEATURE_NAMES = (
    "history_coverage_diff",
    "player_history_depth_diff",
    "gpm_diff_1000",
    "xpm_diff_1000",
    "kda_diff_10",
    "player_win_rate_diff",
    "rank_tier_diff_80",
    "exact_mmr_diff_10000",
    "exact_mmr_coverage_diff",
    "roster_continuity_diff",
    "team_tenure_years_diff",
    "observed_team_changes_diff",
    "role_switches_90d_diff",
    "role_coverage_diff",
    "role_fit_diff",
    "teammate_synergy_diff",
    "new_players_diff",
    "direct_role_coverage_diff",
    "inferred_role_coverage_diff",
    "primary_role_gpm_diff",
    "primary_role_xpm_diff",
    "primary_role_kda_diff",
    "primary_role_winrate_diff",
    "post_transfer_gpm_delta_diff",
    "post_transfer_xpm_delta_diff",
    "post_transfer_kda_delta_diff",
    "post_transfer_win_rate_delta_diff",
    "post_transfer_games_diff",
)

OWNER_TOP10_IDENTITY_MAP_PATH = Path(__file__).with_name("config") / "owner_top10_identity_map.json"


def _owner_top10_identity_rows():
    try:
        payload = json.loads(OWNER_TOP10_IDENTITY_MAP_PATH.read_text(encoding="utf-8"))
        teams = payload.get("teams") if isinstance(payload, dict) else None
    except (OSError, ValueError, TypeError):
        teams = None
    return [row for row in teams if isinstance(row, dict)] if isinstance(teams, list) else []


def owner_top10_opendota_ids():
    """Load the owner-selected Top-10 OpenDota IDs without aliasing historical team names."""
    return frozenset(
        str(row.get("opendota_team_id")).strip()
        for row in _owner_top10_identity_rows()
        if str(row.get("opendota_team_id") or "").strip()
    )


def focus_team_opendota_ids():
    """Resolve the primary Team Yandex / Team Liquid priority from the versioned identity map."""
    focus_names = {"team yandex", "team liquid"}
    return frozenset(
        str(row.get("opendota_team_id")).strip()
        for row in _owner_top10_identity_rows()
        if str(row.get("canonical_name") or "").strip().casefold() in focus_names
        and str(row.get("opendota_team_id") or "").strip()
    )


def prioritize_owner_top10_series(series_rows, owner_team_ids=None, focus_team_ids=None):
    """Prioritize exact Team Yandex/Liquid IDs, then other owner Top-10 IDs, then all series.

    This only changes detail-fetch queue order. It does not merge identities,
    rewrite historical names/IDs, remove non-Top-10 examples, or alter chronological
    feature construction in build_series_examples().
    """
    owner_ids = set(owner_team_ids if owner_team_ids is not None else owner_top10_opendota_ids())
    focus_ids = set(focus_team_ids if focus_team_ids is not None else focus_team_opendota_ids())
    focus_ids.intersection_update(owner_ids)
    prioritized = []
    for row in series_rows if isinstance(series_rows, list) else []:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        matched_ids = set()
        for map_row in item.get("map_rows") or []:
            if not isinstance(map_row, dict):
                continue
            for field in ("radiant_team_id", "dire_team_id"):
                team_id = str(map_row.get(field) or "").strip()
                if team_id and team_id in owner_ids:
                    matched_ids.add(team_id)
        focus_matches = matched_ids.intersection(focus_ids)
        item["owner_top10_team_ids"] = sorted(matched_ids)
        item["focus_team_ids"] = sorted(focus_matches)
        item["detail_priority_group"] = (
            "FOCUS_TEAM" if focus_matches
            else "OWNER_TOP10" if matched_ids
            else "GENERAL"
        )
        prioritized.append(item)
    group_order = {"FOCUS_TEAM": 0, "OWNER_TOP10": 1, "GENERAL": 2}
    return sorted(
        prioritized,
        key=lambda item: (
            group_order.get(item.get("detail_priority_group"), 2),
            int(item.get("start_time") or 0),
            str(item.get("series_key") or ""),
        ),
    )


def build_series_detail_queue(series_rows, observed_match_ids, fetch_attempts, now_dt):
    """Build a deterministic, restart-safe queue: all first-map lineups before extra maps."""
    observed = {str(value) for value in (observed_match_ids or set())}
    attempts = fetch_attempts if isinstance(fetch_attempts, dict) else {}
    first_map_due = []
    additional_map_due = []
    metrics = {
        "first_map_candidates": 0,
        "first_map_due": 0,
        "first_map_backoff": 0,
        "additional_map_candidates": 0,
        "additional_map_due": 0,
        "additional_map_backoff": 0,
        "first_map_unresolved": 0,
        "focus_team_first_map_due": 0,
        "owner_top10_first_map_due": 0,
        "general_first_map_due": 0,
    }
    queued_ids = set()

    def consider(series_row, map_row, stage):
        match_id = str(map_row.get("match_id") or "").strip()
        if not match_id or match_id in observed or match_id in queued_ids:
            return
        queued_ids.add(match_id)
        group = series_row.get("detail_priority_group") or (
            "OWNER_TOP10" if series_row.get("owner_top10_team_ids") else "GENERAL"
        )
        prefix = "first_map" if stage == "FIRST_MAP" else "additional_map"
        metrics[f"{prefix}_candidates"] += 1
        attempt = attempts.get(match_id)
        retry_at = (
            parse_time(attempt.get("retry_after_utc"))
            if isinstance(attempt, dict) else None
        )
        if retry_at is not None and retry_at > now_dt:
            metrics[f"{prefix}_backoff"] += 1
            return
        metrics[f"{prefix}_due"] += 1
        if stage == "FIRST_MAP":
            metrics[f"{group.lower()}_first_map_due"] += 1
        entry = {
            "series_row": series_row,
            "map_row": map_row,
            "stage": stage,
            "priority_group": group,
        }
        (first_map_due if stage == "FIRST_MAP" else additional_map_due).append(entry)

    for series_row in series_rows if isinstance(series_rows, list) else []:
        map_rows = [
            row for row in (series_row.get("map_rows") or [])
            if isinstance(row, dict) and row.get("match_id") is not None
        ]
        first_match_id = str(series_row.get("first_match_id") or "").strip()
        first_row = next(
            (row for row in map_rows if str(row.get("match_id")) == first_match_id),
            None,
        )
        if first_match_id and first_row is not None:
            consider(series_row, first_row, "FIRST_MAP")
        elif first_match_id:
            metrics["first_map_unresolved"] += 1
        for map_row in map_rows:
            if str(map_row.get("match_id")) == first_match_id:
                continue
            consider(series_row, map_row, "ADDITIONAL_MAP")

    return first_map_due + additional_map_due, metrics


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _positive_id(value):
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
        return str(result) if result > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _team(value):
    value = " ".join(str(value or "").strip().split())
    return value or None


def _series_key(row):
    series_id = row.get("series_id")
    if isinstance(series_id, bool) or series_id in (None, "", 0, "0"):
        return None
    radiant = _team(row.get("radiant_name"))
    dire = _team(row.get("dire_name"))
    if not radiant or not dire or radiant.casefold() == dire.casefold():
        return None
    teams = sorted((radiant.casefold(), dire.casefold()))
    league = str(row.get("leagueid") or "unknown")
    return f"{league}:{series_id}:{teams[0]}:{teams[1]}"


def _best_of(value):
    if isinstance(value, bool):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return {1: 3, 2: 5}.get(value)


def select_completed_series(matches, now=None, lookback_days=SERIES_LOOKBACK_DAYS):
    """Select completed, explicitly linked BO3/BO5 series; never infer a series ID."""
    now_dt = parse_time(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    try:
        lookback = int(lookback_days)
        if isinstance(lookback_days, bool) or lookback <= 0:
            raise ValueError("lookback_days must be a positive integer")
    except (TypeError, ValueError, OverflowError):
        return []
    cutoff = int((now_dt - timedelta(days=lookback)).timestamp())
    upper_bound = int(now_dt.timestamp())
    grouped = defaultdict(list)
    for row in matches if isinstance(matches, list) else []:
        if not isinstance(row, dict):
            continue
        key = _series_key(row)
        raw_start_time = row.get("start_time")
        if isinstance(raw_start_time, bool):
            continue
        try:
            stamp = int(raw_start_time)
        except (TypeError, ValueError, OverflowError):
            continue
        if (
            key
            and row.get("match_id") is not None
            and cutoff <= stamp <= upper_bound
        ):
            grouped[key].append(row)

    selected = []
    for key, games in grouped.items():
        games.sort(key=lambda item: (int(item.get("start_time") or 0), str(item.get("match_id") or "")))
        if len(games) < 2:
            continue
        first = games[0]
        best_of = _best_of(first.get("series_type"))
        if not best_of:
            continue
        if any(
            _best_of(game.get("series_type")) != best_of
            or not isinstance(game.get("radiant_win"), bool)
            or game.get("match_id") is None
            for game in games
        ):
            continue
        match_ids = [str(game.get("match_id")) for game in games]
        if len(set(match_ids)) != len(match_ids):
            continue
        if best_of and len(games) > best_of:
            continue
        if best_of and len(games) < (best_of // 2 + 1):
            continue
        if not best_of and len(games) > 5:
            continue

        wins = Counter()
        for game in games:
            radiant = _team(game.get("radiant_name"))
            dire = _team(game.get("dire_name"))
            result = game.get("radiant_win")
            if radiant and dire and isinstance(result, bool):
                wins[radiant if result else dire] += 1
        if not wins:
            continue
        winner, winner_maps = wins.most_common(1)[0]
        loser_maps = sum(value for team_name, value in wins.items() if team_name != winner)
        required = (best_of // 2 + 1) if best_of else (len(games) // 2 + 1)
        if winner_maps != required or winner_maps <= loser_maps:
            # A BO3 cannot continue after either side reaches two map wins;
            # a BO5 cannot continue after either side reaches three.
            continue

        try:
            start_time = int(first["start_time"])
        except (KeyError, TypeError, ValueError):
            continue
        selected.append({
            "series_key": key,
            "series_id": str(first.get("series_id")),
            "leagueid": str(first.get("leagueid") or ""),
            "start_time": start_time,
            "radiant_name": _team(first.get("radiant_name")),
            "dire_name": _team(first.get("dire_name")),
            "first_match_id": str(first.get("match_id") or ""),
            "map_count": len(games),
            "map_rows": [
                {
                    "match_id": str(game.get("match_id") or ""),
                    "start_time": int(game.get("start_time") or 0),
                    "radiant_name": _team(game.get("radiant_name")),
                    "dire_name": _team(game.get("dire_name")),
                    "radiant_team_id": str(game.get("radiant_team_id") or ""),
                    "dire_team_id": str(game.get("dire_team_id") or ""),
                    "radiant_win": game.get("radiant_win"),
                }
                for game in games
                if game.get("match_id") is not None
            ],
            "series_type": first.get("series_type"),
            "best_of": best_of,
            "winner_team": winner,
            "winner_maps": winner_maps,
            "loser_maps": loser_maps,
        })
    selected.sort(key=lambda item: (item["start_time"], item["series_key"]))
    return selected


def _direct_position(player):
    for key in ("position", "position_id", "positionId", "stratz_position"):
        value = player.get(key)
        if isinstance(value, bool):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if number in (1, 2, 3, 4, 5):
            return number
    return None

def _direct_position_field(player):
    for key in ("position", "position_id", "positionId", "stratz_position"):
        value = player.get(key)
        if isinstance(value, bool):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if number in (1, 2, 3, 4, 5):
            return key
    return None


def _lane_role(player):
    raw_value = player.get("lane_role")
    if isinstance(raw_value, bool):
        return None
    try:
        value = int(raw_value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value in (1, 2, 3, 4) else None


def _normalize_players(match, map_row):
    players = match.get("players")
    if not isinstance(players, list):
        return []

    output = []
    for player in players:
        if not isinstance(player, dict):
            continue
        account_key = next(
            (key for key in ("account_id", "steamAccountId") if player.get(key) not in (None, "", 0, "0")),
            None,
        )
        account_id = _positive_id(player.get(account_key)) if account_key else None
        if not account_id:
            continue
        raw_slot = player.get("player_slot")
        if isinstance(raw_slot, bool):
            continue
        try:
            slot = int(raw_slot)
        except (TypeError, ValueError, OverflowError):
            continue
        team_name = _team(map_row.get("radiant_name") if slot < 128 else map_row.get("dire_name"))
        if not team_name:
            continue

        mmr = None
        mmr_key = None
        for key in ("computed_mmr", "estimated_mmr", "mmr"):
            candidate = _number(player.get(key))
            if candidate is not None and candidate > 0:
                mmr = candidate
                mmr_key = key
                break
        rank_tier = _number(player.get("rank_tier"))
        if rank_tier is not None and not 0 <= rank_tier <= 80:
            rank_tier = None
        direct_position = _direct_position(player)
        direct_position_key = _direct_position_field(player)
        lane_role = _lane_role(player)
        name_key = "name" if player.get("name") else "personaname" if player.get("personaname") else None
        field_provenance = {
            "account_id": f"OpenDotaMatchDetails.players.{account_key}",
            "player_name": f"OpenDotaMatchDetails.players.{name_key}" if name_key else None,
            "position": (
                f"OpenDotaMatchDetails.players.{direct_position_key}"
                if direct_position_key else None
            ),
            "rank_tier": "OpenDotaMatchDetails.players.rank_tier" if rank_tier is not None else None,
            "mmr": f"OpenDotaMatchDetails.players.{mmr_key}" if mmr_key else None,
        }
        player_row = {
            "account_id": account_id,
            "player_name": str(player.get("name") or player.get("personaname") or "")[:80],
            "team_name": team_name,
            "player_slot": slot,
            "position": direct_position,
            "position_source": "DIRECT" if direct_position else "UNKNOWN",
            "lane_role": lane_role,
            "is_roaming": player.get("is_roaming") if isinstance(player.get("is_roaming"), bool) else None,
            "rank_tier": rank_tier,
            # MMR is only stored when the source explicitly returns numeric MMR.
            # rank_tier is a medal proxy and is never converted into MMR.
            "mmr": mmr,
            "gold_per_min": _number(player.get("gold_per_min")),
            "xp_per_min": _number(player.get("xp_per_min")),
            "kills": _number(player.get("kills")),
            "deaths": _number(player.get("deaths")),
            "assists": _number(player.get("assists")),
            "last_hits": _number(player.get("last_hits")),
            "net_worth": _number(player.get("net_worth")),
            "hero_id": player.get("hero_id"),
            "field_provenance": field_provenance,
        }
        for field in (
            "gold_per_min", "xp_per_min", "kills", "deaths", "assists",
            "last_hits", "net_worth", "hero_id",
        ):
            if player_row.get(field) is not None:
                field_provenance[field] = f"OpenDotaMatchDetails.players.{field}"
        output.append(player_row)

    # OpenDota's lane_role is a lane classification, not the official 1-5
    # position. For records without explicit position, infer cautiously from
    # lane + farm order and retain the evidence grade.
    by_team = defaultdict(list)
    for player in output:
        by_team[player["team_name"]].append(player)
    for team_players in by_team.values():
        assigned = {p["position"] for p in team_players if p["position"] is not None}
        lane_targets = {1: 1, 2: 2, 3: 3}
        for lane, position in lane_targets.items():
            candidates = [
                p for p in team_players
                if p["position"] is None and p["lane_role"] == lane
            ]
            candidates.sort(key=lambda p: p.get("gold_per_min") or 0, reverse=True)
            if position not in assigned and candidates:
                candidates[0]["position"] = position
                candidates[0]["position_source"] = "INFERRED_LANE_GPM"
                candidates[0]["field_provenance"]["position"] = "INFERRED_LANE_GPM"
                assigned.add(position)
        remaining = [p for p in team_players if p["position"] is None]
        remaining.sort(key=lambda p: p.get("gold_per_min") or 0, reverse=True)
        missing_support_positions = [position for position in (4, 5) if position not in assigned]
        if len(remaining) == 2 and len(missing_support_positions) == 2:
            # Farm order separates pos 4/5 only as a low-confidence inference.
            for chosen, position in zip(remaining, missing_support_positions):
                chosen["position"] = position
                chosen["position_source"] = "INFERRED_TEAM_FARM_ORDER"
                chosen["field_provenance"]["position"] = "INFERRED_TEAM_FARM_ORDER"
        elif len(remaining) == 1 and len(missing_support_positions) == 2:
            roaming = remaining[0].get("is_roaming")
            if roaming is True:
                remaining[0]["position"] = 4
                remaining[0]["position_source"] = "INFERRED_ROAMING_FLAG"
                remaining[0]["field_provenance"]["position"] = "INFERRED_ROAMING_FLAG"
            elif roaming is False:
                remaining[0]["position"] = 5
                remaining[0]["position_source"] = "INFERRED_ROAMING_FLAG"

    # De-duplicate account IDs inside the same map.
    unique = {}
    for player in output:
        unique[player["account_id"]] = player
    return list(unique.values())


def normalize_series_match_detail(match, series_row):
    """Extract the ten-player lineup and match-time evidence for one historical map."""
    if not isinstance(match, dict) or not isinstance(series_row, dict):
        return None
    match_id = str(match.get("match_id") or series_row.get("first_match_id") or "")
    if not match_id:
        return None
    try:
        start_time = int(series_row["start_time"])
    except (KeyError, TypeError, ValueError):
        return None
    players = _normalize_players(match, series_row)
    teams = {p["team_name"] for p in players}
    if len(players) < 8 or not {
        series_row.get("radiant_name"), series_row.get("dire_name")
    }.issubset(teams):
        return None
    radiant_win = match.get("radiant_win")
    if not isinstance(radiant_win, bool):
        radiant_win = None
    for player in players:
        if radiant_win is not None:
            player["won_map"] = (
                radiant_win if player["team_name"] == series_row["radiant_name"]
                else not radiant_win
            )
        else:
            player["won_map"] = None
    return {
        "match_id": match_id,
        "series_key": series_row["series_key"],
        "series_id": series_row["series_id"],
        "start_time": start_time,
        "radiant_name": series_row["radiant_name"],
        "dire_name": series_row["dire_name"],
        "players": players,
        "source": "OpenDotaMatchDetails",
        "source_endpoint": "OpenDota /matches/{match_id}",
        "source_capture_semantics": "captured_at_utc is the collector fetch time; no provider update timestamp is exposed",
        "provider_updated_at_utc": None,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def _mean(values, default=0.0):
    clean = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return statistics.fmean(clean) if clean else default


def _player_summary(history, current_team, cutoff):
    prior = [row for row in history if int(row.get("start_time") or 0) < cutoff]
    prior.sort(key=lambda item: int(item.get("start_time") or 0))
    recent = prior[-20:]
    if not recent:
        return {
            "history_count": 0, "gpm": None, "xpm": None, "kda": None,
            "win_rate": None, "rank_tier": None, "mmr": None,
            "primary_position": None, "primary_position_source": "UNKNOWN",
            "role_gpm": None, "role_xpm": None, "role_kda": None,
            "role_win_rate": None, "post_transfer_games": 0,
            "post_transfer_gpm_delta": None, "post_transfer_xpm_delta": None,
            "post_transfer_kda_delta": None, "post_transfer_win_rate_delta": None,
            "role_switches_90d": 0,
            "team_changes_180d": 0, "tenure_days": None, "history_rows": 0,
        }
    recent_90d = [
        row for row in prior
        if int(row.get("start_time") or 0) >= cutoff - 90 * 86400
    ]
    recent_180d = [
        row for row in prior
        if int(row.get("start_time") or 0) >= cutoff - 180 * 86400
    ]
    positions = [row.get("position") for row in recent if row.get("position") in (1, 2, 3, 4, 5)]
    position_counts = Counter(positions)
    # Break frequency ties in favor of the most recently played position.
    last_position_index = {
        position: max(index for index, value in enumerate(positions) if value == position)
        for position in position_counts
    }
    primary_position = (
        max(position_counts, key=lambda position: (position_counts[position], last_position_index[position]))
        if positions else None
    )
    primary_sources = [
        row.get("position_source") for row in recent
        if row.get("position") == primary_position and row.get("position_source")
    ] if primary_position is not None else []
    primary_position_source = (
        "DIRECT" if primary_sources and primary_sources.count("DIRECT") >= len(primary_sources) / 2
        else "INFERRED" if primary_sources else "UNKNOWN"
    )
    ordered_positions = [
        row.get("position") for row in recent_90d
        if row.get("position") in (1, 2, 3, 4, 5)
    ]
    role_switches = sum(
        1 for left, right in zip(ordered_positions, ordered_positions[1:])
        if left != right
    )
    recent_teams = [row.get("team_name") for row in recent_180d if row.get("team_name")]
    team_changes = sum(
        1 for left, right in zip(recent_teams, recent_teams[1:])
        if str(left).casefold() != str(right).casefold()
    )
    last_team = recent[-1].get("team_name")
    same_team_rows = []
    for row in reversed(prior):
        if str(row.get("team_name") or "").casefold() != str(current_team).casefold():
            break
        same_team_rows.append(row)
    current_team_rows = same_team_rows[-20:]
    previous_team_rows = prior[:-len(same_team_rows)] if same_team_rows else prior
    previous_team_rows = [
        row for row in previous_team_rows
        if row.get("team_name") and str(row.get("team_name")).casefold() != str(current_team).casefold()
    ][-20:]
    tenure_days = (
        max(0.0, (cutoff - min(int(row["start_time"]) for row in same_team_rows)) / 86400)
        if same_team_rows else 0.0
    )
    role_rows = [
        row for row in recent
        if primary_position is not None and row.get("position") == primary_position
    ]
    role_kdas = [
        (float(row["kills"]) + float(row["assists"])) / max(1.0, float(row["deaths"]))
        for row in role_rows
        if row.get("kills") is not None and row.get("assists") is not None and row.get("deaths") is not None
    ]
    role_wins = [
        int(row["won_map"]) for row in role_rows
        if isinstance(row.get("won_map"), bool)
    ]
    current_team_gpm = _mean([row.get("gold_per_min") for row in current_team_rows], None)
    previous_team_gpm = _mean([row.get("gold_per_min") for row in previous_team_rows], None)
    current_team_xpm = _mean([row.get("xp_per_min") for row in current_team_rows], None)
    previous_team_xpm = _mean([row.get("xp_per_min") for row in previous_team_rows], None)

    def transfer_kda(rows):
        values = [
            (float(row["kills"]) + float(row["assists"])) / max(1.0, float(row["deaths"]))
            for row in rows
            if row.get("kills") is not None and row.get("assists") is not None and row.get("deaths") is not None
        ]
        return _mean(values, None)

    def transfer_win_rate(rows):
        values = [int(row["won_map"]) for row in rows if isinstance(row.get("won_map"), bool)]
        return _mean(values, None)

    def delta(current, previous):
        return current - previous if current is not None and previous is not None else None

    transfer_gpm_delta = delta(current_team_gpm, previous_team_gpm)
    transfer_xpm_delta = delta(current_team_xpm, previous_team_xpm)
    transfer_kda_delta = delta(transfer_kda(current_team_rows), transfer_kda(previous_team_rows))
    transfer_win_rate_delta = delta(
        transfer_win_rate(current_team_rows), transfer_win_rate(previous_team_rows)
    )
    wins = [row.get("won_map") for row in recent if isinstance(row.get("won_map"), bool)]
    rank_values = [row.get("rank_tier") for row in recent if row.get("rank_tier") is not None]
    mmr_values = [row.get("mmr") for row in recent if row.get("mmr") is not None]
    kdas = []
    for row in recent:
        kills, assists, deaths = row.get("kills"), row.get("assists"), row.get("deaths")
        if kills is not None and assists is not None and deaths is not None:
            kdas.append((float(kills) + float(assists)) / max(1.0, float(deaths)))
    return {
        "history_count": len(prior),
        "gpm": _mean([row.get("gold_per_min") for row in recent], None),
        "xpm": _mean([row.get("xp_per_min") for row in recent], None),
        "kda": _mean(kdas, None),
        "win_rate": _mean([int(value) for value in wins], None),
        "rank_tier": _mean(rank_values, None),
        "mmr": _mean(mmr_values, None),
        "primary_position": primary_position,
        "primary_position_source": primary_position_source,
        "role_gpm": _mean([row.get("gold_per_min") for row in role_rows], None),
        "role_xpm": _mean([row.get("xp_per_min") for row in role_rows], None),
        "role_kda": _mean(role_kdas, None),
        "role_win_rate": _mean(role_wins, None),
        "role_switches_90d": role_switches,
        "team_changes_180d": team_changes + int(bool(last_team and last_team.casefold() != current_team.casefold())),
        "tenure_days": tenure_days if same_team_rows else 0.0,
        "post_transfer_games": len(same_team_rows),
        "post_transfer_gpm_delta": transfer_gpm_delta,
        "post_transfer_xpm_delta": transfer_xpm_delta,
        "post_transfer_kda_delta": transfer_kda_delta,
        "post_transfer_win_rate_delta": transfer_win_rate_delta,
        "history_rows": len(recent),
    }


def _team_summary(team_name, roster, player_history, roster_history, cutoff):
    summaries = []
    for player in roster:
        account_id = player["account_id"]
        summaries.append(_player_summary(
            player_history.get(account_id, []), team_name, cutoff
        ))
    role_values = [
        item["primary_position"] for item in summaries
        if item.get("primary_position") in (1, 2, 3, 4, 5)
    ]
    roles = set(role_values)
    direct_role_players = sum(
        item.get("primary_position_source") == "DIRECT" for item in summaries
    )
    inferred_role_players = sum(
        item.get("primary_position_source") == "INFERRED" for item in summaries
    )
    known_role_players = sum(
        item.get("primary_position") in (1, 2, 3, 4, 5) for item in summaries
    )
    ids = {player["account_id"] for player in roster}
    prior_lineups = [
        row for row in roster_history.get(team_name.casefold(), [])
        if int(row.get("start_time") or 0) < cutoff
    ]
    prior_lineups.sort(key=lambda item: int(item.get("start_time") or 0))
    previous_lineup = set(prior_lineups[-1].get("account_ids") or []) if prior_lineups else set()
    continuity = len(ids.intersection(previous_lineup)) / max(1, len(ids)) if previous_lineup else 0.0

    pair_counts = []
    prior_set_by_series = [
        set(row.get("account_ids") or []) for row in prior_lineups[-30:]
    ]
    for left_index, left in enumerate(sorted(ids)):
        for right in sorted(ids)[left_index + 1:]:
            pair_counts.append(sum(left in row and right in row for row in prior_set_by_series))

    history_values = [item["history_count"] for item in summaries]
    rank_values = [item["rank_tier"] for item in summaries if item["rank_tier"] is not None]
    mmr_values = [item["mmr"] for item in summaries if item["mmr"] is not None]
    return {
        "history_coverage": sum(value >= 2 for value in history_values) / 5.0,
        "history_depth": _mean(history_values),
        "gpm": _mean([item["gpm"] for item in summaries], None),
        "xpm": _mean([item["xpm"] for item in summaries], None),
        "kda": _mean([item["kda"] for item in summaries], None),
        "win_rate": _mean([item["win_rate"] for item in summaries], None),
        "rank_tier": _mean(rank_values, None),
        "mmr": _mean(mmr_values, None),
        "mmr_coverage": len(mmr_values) / 5.0,
        "continuity": continuity,
        "tenure_days": _mean([item["tenure_days"] for item in summaries]),
        "team_changes": _mean([item["team_changes_180d"] for item in summaries]),
        "role_switches": _mean([item["role_switches_90d"] for item in summaries]),
        "role_coverage": known_role_players / 5.0,
        "direct_role_coverage": direct_role_players / 5.0,
        "inferred_role_coverage": inferred_role_players / 5.0,
        "role_fit": len(roles) / 5.0,
        "role_gpm": _mean([item["role_gpm"] for item in summaries], None),
        "role_xpm": _mean([item["role_xpm"] for item in summaries], None),
        "role_kda": _mean([item["role_kda"] for item in summaries], None),
        "role_win_rate": _mean([item["role_win_rate"] for item in summaries], None),
        "post_transfer_gpm_delta": _mean([item["post_transfer_gpm_delta"] for item in summaries], None),
        "post_transfer_xpm_delta": _mean([item["post_transfer_xpm_delta"] for item in summaries], None),
        "post_transfer_kda_delta": _mean([item["post_transfer_kda_delta"] for item in summaries], None),
        "post_transfer_win_rate_delta": _mean([item["post_transfer_win_rate_delta"] for item in summaries], None),
        "post_transfer_games": _mean([item["post_transfer_games"] for item in summaries]),
        "synergy": _mean(pair_counts),
        "new_players": sum(value == 0 for value in history_values),
        "summary_count": len(summaries),
    }


def _build_features_for_series(series, observation, player_history, roster_history):
    cutoff = int(series["start_time"])
    teams = [series["radiant_name"], series["dire_name"]]
    players_by_team = defaultdict(list)
    for player in observation.get("players") or []:
        if player.get("team_name") in teams and player.get("account_id"):
            players_by_team[player["team_name"]].append(player)
    if min(len(players_by_team[team]) for team in teams) < 4:
        return None, "LINEUP_IDENTITY_COVERAGE_BELOW_8_OF_10"

    a_name, b_name = sorted(teams, key=lambda value: value.casefold())
    a = _team_summary(a_name, players_by_team[a_name], player_history, roster_history, cutoff)
    b = _team_summary(b_name, players_by_team[b_name], player_history, roster_history, cutoff)
    if min(a["history_coverage"], b["history_coverage"]) < 0.50:
        # The earliest archive series naturally has no earlier player maps.
        # Keep that warm-up period separate from a later series that is missing
        # the minimum pre-match player history needed for a usable sample.
        if max(a["history_depth"], b["history_depth"]) <= 0:
            return None, "NO_PRIOR_PLAYER_HISTORY_WARMUP"
        return None, "INSUFFICIENT_PRE_SERIES_PLAYER_HISTORY"

    pairs = (
        ("history_coverage", 1.0),
        ("history_depth", 20.0),
        ("gpm", 1000.0),
        ("xpm", 1000.0),
        ("kda", 10.0),
        ("win_rate", 1.0),
        ("rank_tier", 80.0),
        ("mmr", 10000.0),
        ("mmr_coverage", 1.0),
        ("continuity", 1.0),
        ("tenure_days", 365.0),
        ("team_changes", 5.0),
        ("role_switches", 10.0),
        ("role_coverage", 1.0),
        ("role_fit", 1.0),
        ("synergy", 30.0),
        ("new_players", 5.0),
        ("direct_role_coverage", 1.0),
        ("inferred_role_coverage", 1.0),
        ("role_gpm", 1000.0),
        ("role_xpm", 1000.0),
        ("role_kda", 10.0),
        ("role_win_rate", 1.0),
        ("post_transfer_gpm_delta", 1000.0),
        ("post_transfer_xpm_delta", 1000.0),
        ("post_transfer_kda_delta", 10.0),
        ("post_transfer_win_rate_delta", 1.0),
        ("post_transfer_games", 20.0),
    )
    features = [
        round((float(a.get(name) or 0.0) - float(b.get(name) or 0.0)) / divisor, 8)
        for name, divisor in pairs
    ]
    label = int(series["winner_team"].casefold() == a_name.casefold())
    return {
        "series_key": series["series_key"],
        "series_id": series["series_id"],
        # The first map is the stable record ID for the one-row-per-series sample.
        # The shared chronological splitter uses (start_time, match_id) as its tie-break.
        "match_id": str(series.get("first_match_id") or ""),
        "start_time": cutoff,
        "team_a": a_name,
        "team_b": b_name,
        "team_a_won": label,
        "features": features,
        "player_coverage": {
            a_name: len(players_by_team[a_name]),
            b_name: len(players_by_team[b_name]),
        },
        "known_mmr_players": {
            a_name: round(a["mmr_coverage"] * 5),
            b_name: round(b["mmr_coverage"] * 5),
        },
    }, None


def _clean_series_model_observation(row):
    """Validate persisted observation identity, timestamps and numeric player features."""
    if not isinstance(row, dict):
        return None
    match_id = _positive_id(row.get("match_id"))
    series_key = str(row.get("series_key") or "").strip()
    start_time = _number(row.get("start_time"))
    if not match_id or not series_key or start_time is None or start_time <= 0 or not start_time.is_integer():
        return None
    raw_players = row.get("players")
    players_by_id = {}
    duplicate_account_ids = set()
    conflicting_account_ids = set()
    numeric_fields = (
        "rank_tier", "mmr", "gold_per_min", "xp_per_min", "kills",
        "deaths", "assists", "last_hits", "net_worth",
    )
    for player in raw_players if isinstance(raw_players, list) else []:
        if not isinstance(player, dict):
            continue
        account_id = _positive_id(player.get("account_id"))
        team_name = _team(player.get("team_name"))
        if not account_id or not team_name:
            continue
        normalized = dict(player)
        normalized["account_id"] = account_id
        normalized["team_name"] = team_name
        normalized["start_time"] = int(start_time)
        for field in numeric_fields:
            normalized[field] = _number(player.get(field))
        position = player.get("position")
        position_number = _number(position)
        normalized["position"] = (
            int(position_number)
            if position_number is not None and position_number.is_integer()
            and int(position_number) in (1, 2, 3, 4, 5)
            else None
        )
        normalized["won_map"] = (
            player.get("won_map") if isinstance(player.get("won_map"), bool) else None
        )
        raw_position_source = player.get("position_source")
        normalized["position_source"] = (
            raw_position_source
            if isinstance(raw_position_source, str) and raw_position_source in {
                "DIRECT", "INFERRED", "INFERRED_LANE_GPM",
                "INFERRED_TEAM_FARM_ORDER", "INFERRED_ROAMING_FLAG",
            }
            else "UNKNOWN"
        )
        existing = players_by_id.get(account_id)
        if existing is not None:
            duplicate_account_ids.add(account_id)
            if existing["team_name"].casefold() != team_name.casefold():
                conflicting_account_ids.add(account_id)
            continue
        players_by_id[account_id] = normalized
    players = [
        player for account_id, player in players_by_id.items()
        if account_id not in conflicting_account_ids
    ]
    return {
        **row,
        "match_id": match_id,
        "series_key": series_key,
        "start_time": int(start_time),
        "players": players,
        "duplicate_account_ids_removed": len(duplicate_account_ids),
    }


def _clean_series_training_row(row):
    if not isinstance(row, dict):
        return None
    start_time = _number(row.get("start_time"))
    label = row.get("team_a_won")
    features = row.get("features")
    if (
        start_time is None
        or start_time <= 0
        or not start_time.is_integer()
        or not isinstance(features, (list, tuple))
        or len(features) != len(FEATURE_NAMES)
        or isinstance(label, bool)
        or label not in (0, 1)
    ):
        return None
    normalized_features = [_number(value) for value in features]
    if any(value is None for value in normalized_features):
        return None
    return {
        **row,
        "start_time": int(start_time),
        "team_a_won": int(label),
        "features": normalized_features,
    }


def build_series_examples(series_rows, observations):
    """Construct one no-leakage sample per completed series using only earlier player maps."""
    skipped = Counter()
    observations_by_match = {}
    signatures_by_match = {}
    conflicting_match_ids = set()
    signature_fields = (
        "account_id", "team_name", "rank_tier", "mmr", "gold_per_min",
        "xp_per_min", "kills", "deaths", "assists", "last_hits",
        "net_worth", "position", "position_source", "won_map",
    )
    for row in observations if isinstance(observations, list) else []:
        normalized = _clean_series_model_observation(row)
        if normalized is None:
            continue
        match_id = normalized["match_id"]
        players = tuple(
            tuple(player.get(field) for field in signature_fields)
            for player in sorted(
                normalized["players"], key=lambda item: item["account_id"]
            )
        )
        signature = (normalized["series_key"], normalized["start_time"], players)
        previous_signature = signatures_by_match.get(match_id)
        if previous_signature is not None:
            if previous_signature != signature:
                conflicting_match_ids.add(match_id)
            continue
        signatures_by_match[match_id] = signature
        observations_by_match[match_id] = normalized
    for match_id in conflicting_match_ids:
        observations_by_match.pop(match_id, None)
    if conflicting_match_ids:
        skipped["CONFLICTING_DUPLICATE_OBSERVATION_MATCH_ID"] = len(conflicting_match_ids)
    clean_observations = list(observations_by_match.values())
    observation_by_match = {row["match_id"]: row for row in clean_observations}
    by_series = defaultdict(list)
    for observation in clean_observations:
        by_series[observation["series_key"]].append(observation)
    for rows in by_series.values():
        rows.sort(key=lambda row: (row["start_time"], row["match_id"]))

    clean_series_rows = []

    for item in series_rows if isinstance(series_rows, list) else []:
        if not isinstance(item, dict):
            skipped["INVALID_SERIES_ROW"] += 1
            continue
        start_time = _number(item.get("start_time"))
        series_key = str(item.get("series_key") or "").strip()
        first_match_id = _positive_id(item.get("first_match_id"))
        radiant = _team(item.get("radiant_name"))
        dire = _team(item.get("dire_name"))
        winner = _team(item.get("winner_team"))
        if (
            start_time is None or start_time <= 0 or not start_time.is_integer()
            or not series_key or not first_match_id or not radiant or not dire
            or radiant.casefold() == dire.casefold()
            or winner not in {radiant, dire}
        ):
            skipped["INVALID_SERIES_ROW"] += 1
            continue
        clean_series_rows.append({
            **item,
            "start_time": int(start_time),
            "series_key": series_key,
            "first_match_id": first_match_id,
            "radiant_name": radiant,
            "dire_name": dire,
            "winner_team": winner,
        })

    player_history = defaultdict(list)
    roster_history = defaultdict(list)
    examples = []
    for series in sorted(clean_series_rows, key=lambda item: (item["start_time"], item["series_key"])):
        observation = observation_by_match.get(str(series.get("first_match_id")))
        if not observation:
            skipped["FIRST_MAP_DETAILS_NOT_COLLECTED"] += 1
        else:
            features, reason = _build_features_for_series(
                series, observation, player_history, roster_history
            )
            if reason:
                skipped[reason] += 1
            elif features:
                examples.append(features)

        # Any observed map in this series can improve future player history.
        # It is added only after the current series' feature row has been built.
        series_observations = by_series.get(series["series_key"], [])
        for map_observation in series_observations:
            if int(map_observation.get("start_time") or 0) >= int(series["start_time"]):
                for player in map_observation.get("players") or []:
                    account_id = player.get("account_id")
                    if account_id:
                        player_history[account_id].append({
                            **player,
                            "start_time": int(map_observation["start_time"]),
                        })
        if observation:
            current_players = observation.get("players") or []
            by_team = defaultdict(list)
            for player in current_players:
                by_team[player.get("team_name")].append(player.get("account_id"))
            for team_name, account_ids in by_team.items():
                if team_name:
                    roster_history[team_name.casefold()].append({
                        "start_time": int(series["start_time"]),
                        "account_ids": sorted(set(str(value) for value in account_ids if value)),
                    })

    return examples, dict(skipped)


def _fit_series_model(examples, now=None, history_complete=True):
    now_dt = parse_time(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    raw_examples = examples if isinstance(examples, list) else []
    maximum_training_timestamp = int(now_dt.timestamp())
    rows = [
        (
            clean
            if clean is not None and clean["start_time"] <= maximum_training_timestamp
            else None
        )
        for clean in (
            _clean_series_training_row(row) for row in raw_examples
        )
    ]
    invalid_examples = sum(row is None for row in rows)
    if not isinstance(examples, list) or invalid_examples:
        return {
            "schema_version": 1,
            "model_type": "HISTORICAL_PLAYER_ROSTER_SERIES_WINNER",
            "trained_at_utc": now_dt.isoformat(),
            "target": "series_winner_team_a",
            "features": list(FEATURE_NAMES),
            "method": "chronological_70_15_15_logistic_then_platt",
            "sample_counts": {
                "total": len(raw_examples), "train": 0,
                "calibration": 0, "test": 0,
            },
            "history_complete": bool(history_complete),
            "model_status": "INVALID_TRAINING_DATA",
            "numeric_probabilities_allowed": False,
            "metrics": {},
            "quality_checks": {},
            "model": None,
            "blockers": [
                f"Отклонены некорректные обучающие примеры: {invalid_examples or 'invalid_container'}."
            ],
            "bookmaker_data_used": False,
        }
    rows = sorted(rows, key=lambda row: (row["start_time"], str(row.get("match_id") or "")))
    train, calibration, test = split_by_timestamp(rows)
    report = {
        "schema_version": 1,
        "model_type": "HISTORICAL_PLAYER_ROSTER_SERIES_WINNER",
        "trained_at_utc": now_dt.isoformat(),
        "target": "series_winner_team_a",
        "features": list(FEATURE_NAMES),
        "method": "chronological_70_15_15_logistic_then_platt",
        "sample_counts": {
            "total": len(rows), "train": len(train),
            "calibration": len(calibration), "test": len(test),
        },
        "minimum_requirements": {
            "total_series": MIN_SERIES_SAMPLES,
            "calibration_series": MIN_CALIBRATION_SAMPLES,
            "test_series": MIN_TEST_SAMPLES,
            "minimum_platt_temporal_cv_folds": MIN_PLATT_CV_FOLDS,
            "minimum_test_series_in_last_365d": MIN_RECENT_TEST_SERIES_365D,
        },
        "history_complete": bool(history_complete),
        "model_status": "COLLECTING_PLAYER_HISTORY",
        "numeric_probabilities_allowed": False,
        "metrics": {},
        "quality_checks": {},
        "model": None,
        "blockers": [],
        "bookmaker_data_used": False,
        "mmr_policy": "Use exact source-reported MMR only; rank_tier is a separate medal proxy and is never converted to MMR.",
    }
    if (
        len(rows) < MIN_SERIES_SAMPLES
        or len(calibration) < MIN_CALIBRATION_SAMPLES
        or len(test) < MIN_TEST_SAMPLES
    ):
        report["blockers"].append(
            "Недостаточно завершённых серий с подтверждёнными составами и предматчевой историей игроков."
        )
        if not history_complete:
            report["blockers"].append("История OpenDota /proMatches ещё не подтверждена как полная.")
        return report

    weights = fit_logistic(
        [row["features"] for row in train],
        [row["team_a_won"] for row in train],
        l2=0.20,
    )
    calibration_logits = [_dot(weights, row["features"]) for row in calibration]
    calibration_labels = [row["team_a_won"] for row in calibration]
    l2, calibration_selection = _select_platt_regularization(
        calibration_logits,
        calibration_labels,
        [row["start_time"] for row in calibration],
    )
    platt = fit_logistic(
        [[1.0, value] for value in calibration_logits],
        calibration_labels,
        l2=l2,
    )
    test_logits = [_dot(weights, row["features"]) for row in test]
    test_labels = [row["team_a_won"] for row in test]
    probabilities = [_sigmoid(_dot(platt, [1.0, value])) for value in test_logits]
    metrics = _metrics(test_labels, probabilities)
    diagnostic = fit_logistic(
        [[1.0, math.log(max(1e-12, p) / max(1e-12, 1.0 - p))]
         for p in probabilities],
        test_labels,
        l2=0.0,
        max_iterations=200,
    )
    slope, intercept = diagnostic[1], diagnostic[0]
    recent_test_cutoff = int(now_dt.timestamp()) - 365 * 86400
    recent_test_count = sum(
        1 for row in test if int(row.get("start_time") or 0) >= recent_test_cutoff
    )
    checks = {
        "recent_holdout_coverage": {
            "value": recent_test_count,
            "passed": recent_test_count >= MIN_RECENT_TEST_SERIES_365D,
            "minimum_series": MIN_RECENT_TEST_SERIES_365D,
            "window_days": 365,
        },
        "platt_temporal_cv": {
            "value": calibration_selection.get("fold_count", 0),
            "passed": (
                calibration_selection.get("status") == "SELECTED"
                and calibration_selection.get("fold_count", 0) >= MIN_PLATT_CV_FOLDS
            ),
            "minimum_folds": MIN_PLATT_CV_FOLDS,
        },
        "history_completeness": {"value": bool(history_complete), "passed": bool(history_complete), "required": True},
        "test_ece": {"value": metrics.get("ece_10_bins"), "passed": metrics.get("ece_10_bins", 1.0) <= 0.12, "maximum": 0.12},
        "test_brier": {"value": metrics.get("brier_score"), "passed": metrics.get("brier_score", 1.0) <= 0.25, "maximum": 0.25},
        "test_log_loss": {"value": metrics.get("log_loss"), "passed": metrics.get("log_loss", 1.0) <= 0.70, "maximum": 0.70},
        "calibration_slope": {"value": round(slope, 6), "passed": 0.5 <= slope <= 1.5, "range": [0.5, 1.5]},
        "calibration_intercept": {"value": round(intercept, 6), "passed": abs(intercept) <= 0.35, "absolute_maximum": 0.35},
    }
    failed = [name for name, value in checks.items() if not value["passed"]]
    passed = not failed
    report["metrics"] = {
        "calibrated_holdout": metrics,
        "chance_baseline": _metrics(test_labels, [0.5] * len(test_labels)),
        "calibration_diagnostic": {
            "slope": round(slope, 6), "intercept": round(intercept, 6),
        },
    }
    report["calibration_selection"] = calibration_selection
    report["quality_checks"] = checks
    report["failed_quality_gates"] = failed
    report["model_status"] = "CALIBRATED" if passed else "CALIBRATION_FAILED"
    report["numeric_probabilities_allowed"] = bool(passed)
    report["blockers"] = [] if passed else [
        f"Не пройден контроль {name}: {checks[name]['value']}" for name in failed
    ]
    report["model"] = {
        "base_weights": [round(value, 12) for value in weights],
        "platt_weights": [round(value, 12) for value in platt],
        "platt_l2": l2,
        "feature_names": list(FEATURE_NAMES),
        "train_end_utc": datetime.fromtimestamp(train[-1]["start_time"], timezone.utc).isoformat(),
        "calibration_end_utc": datetime.fromtimestamp(calibration[-1]["start_time"], timezone.utc).isoformat(),
        "test_start_utc": datetime.fromtimestamp(test[0]["start_time"], timezone.utc).isoformat(),
    }
    return report


MAP_HISTORY_FILENAME = "historical/top10_map_history.json.gz"


def update_series_model_from_history(
    data_dir,
    existing_detail_payloads=None,
    detail_budget=SERIES_DETAIL_BUDGET_PER_CYCLE,
    now=None,
    request_interval_seconds=1.1,
):
    """Load the archived pro-match history and run one bounded series-model cycle."""
    root = Path(data_dir)
    map_history_path = root / MAP_HISTORY_FILENAME
    if not map_history_path.is_file():
        return {
            "model_status": "NOT_INITIALIZED",
            "numeric_probabilities_allowed": False,
            "sample_counts": {"total": 0, "train": 0, "calibration": 0, "test": 0},
            "collection": {"detail_fetches_this_cycle": 0, "series_waiting_for_details": 0},
            "blockers": ["Сначала требуется полная или частичная историческая база proMatches."],
            "bookmaker_data_used": False,
        }
    try:
        with gzip.open(map_history_path, "rt", encoding="utf-8") as stream:
            dataset = json.load(stream)
    except (OSError, EOFError, ValueError, TypeError):
        return {
            "model_status": "HISTORY_READ_ERROR",
            "numeric_probabilities_allowed": False,
            "sample_counts": {"total": 0, "train": 0, "calibration": 0, "test": 0},
            "blockers": ["Не удалось прочитать историческую базу карт."],
            "bookmaker_data_used": False,
        }
    matches = dataset.get("matches") if isinstance(dataset, dict) else None
    if not isinstance(matches, list):
        matches = []
    return update_series_model(
        data_dir,
        matches,
        existing_detail_payloads=existing_detail_payloads,
        detail_budget=detail_budget,
        now=now,
        history_complete=bool(dataset.get("history_complete")),
        request_interval_seconds=request_interval_seconds,
    )


def _read_observation_state(path):
    if not path.is_file():
        return [], {}
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            payload = json.load(stream)
        if not isinstance(payload, dict):
            return [], {}
        observations = payload.get("observations")
        attempts = payload.get("fetch_attempts")
        return (
            observations if isinstance(observations, list) else [],
            attempts if isinstance(attempts, dict) else {},
        )
    except (OSError, EOFError, ValueError, TypeError):
        return [], {}


def opendota_series_detail_excluded_ids(data_dir, now=None):
    """Expose series-model successes and active retry windows to the main detail selector."""
    path = Path(data_dir) / HISTORY_FILENAME
    observations, fetch_attempts = _read_observation_state(path)
    now_dt = parse_time(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    excluded = {
        str(row.get("match_id")).strip()
        for row in observations
        if isinstance(row, dict) and str(row.get("match_id") or "").strip()
    }
    for match_id, attempt in fetch_attempts.items():
        if not isinstance(attempt, dict):
            continue
        retry_at = parse_time(attempt.get("retry_after_utc"))
        if retry_at is not None and retry_at > now_dt:
            excluded.add(str(match_id))
    return excluded


def _write_observations(path, observations, fetch_attempts=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(temporary, "wt", encoding="utf-8") as stream:
        json.dump({
            "schema_version": 2,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "observations": observations,
            "fetch_attempts": fetch_attempts or {},
        }, stream, ensure_ascii=False, separators=(",", ":"))
    temporary.replace(path)


def _is_retryable_detail_meta(response_meta):
    meta = response_meta if isinstance(response_meta, dict) else {}
    try:
        status = int(meta.get("http_status") or 0)
    except (TypeError, ValueError):
        status = 0
    if status in {408, 425, 429, 500, 502, 503, 504, 521}:
        return True
    error = str(meta.get("error") or "")
    return any(
        marker in error
        for marker in (
            "URLError",
            "TimeoutError",
            "ConnectionError",
            "Temporary failure",
            "timed out",
        )
    )


def _retry_after_utc(attempt_count, now_dt, response_meta=None, retryable=False):
    """Use provider Retry-After for throttling, short backoff for transient errors, long for permanent gaps."""
    attempts = max(1, int(attempt_count))
    meta = response_meta if isinstance(response_meta, dict) else {}
    try:
        http_status = int(meta.get("http_status") or 0)
    except (TypeError, ValueError):
        http_status = 0

    if http_status in {429, 521}:
        try:
            provider_delay = float(meta.get("retry_after_seconds"))
        except (TypeError, ValueError):
            provider_delay = 0
        delay_seconds = provider_delay if provider_delay > 0 else min(3600, 30 * (2 ** min(attempts - 1, 7)))
        delay_seconds = min(3600, max(1, delay_seconds))
        return (now_dt + timedelta(seconds=delay_seconds)).isoformat()

    if retryable or http_status in {500, 502, 503, 504}:
        delay_seconds = min(3600, 30 * (2 ** min(attempts - 1, 7)))
        return (now_dt + timedelta(seconds=delay_seconds)).isoformat()

    # Missing/unusable post-match player records are unlikely to become useful
    # within the next collector cycle; retain a bounded long retry for these IDs.
    delay_days = min(30, 2 ** min(attempts, 5))
    return (now_dt + timedelta(days=delay_days)).isoformat()


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def update_series_model(
    data_dir,
    historical_matches,
    existing_detail_payloads=None,
    match_fetcher=None,
    detail_budget=SERIES_DETAIL_BUDGET_PER_CYCLE,
    now=None,
    history_complete=True,
    request_interval_seconds=1.1,
):
    """Incrementally backfill first-map lineups and refit the independent series model."""
    from .providers.opendota import fetch_match_details

    root = Path(data_dir)
    history_path = root / HISTORY_FILENAME
    model_path = root / MODEL_FILENAME
    report_path = root / REPORT_FILENAME
    observation_path = root / HISTORY_FILENAME
    observations, fetch_attempts = _read_observation_state(observation_path)
    by_match_id = {str(row.get("match_id")): row for row in observations if row.get("match_id")}
    now_dt = parse_time(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)

    def mark_detail_failure(match_id, reason, response_meta=None, retryable=False):
        old = fetch_attempts.get(match_id) if isinstance(fetch_attempts.get(match_id), dict) else {}
        attempts = int(old.get("attempts") or 0) + 1
        fetch_attempts[match_id] = {
            "attempts": attempts,
            "last_attempted_at_utc": now_dt.isoformat(),
            "retry_after_utc": _retry_after_utc(
                attempts, now_dt, response_meta=response_meta, retryable=retryable
            ),
            "last_error": str(reason or "UNKNOWN")[:120],
            "last_http_status": (response_meta or {}).get("http_status"),
        }
    targets = select_completed_series(historical_matches, now=now)
    owner_team_ids = owner_top10_opendota_ids()
    focus_team_ids = focus_team_opendota_ids()
    targets = prioritize_owner_top10_series(
        targets, owner_team_ids, focus_team_ids=focus_team_ids
    )
    owner_targets = [row for row in targets if row.get("owner_top10_team_ids")]
    focus_targets = [row for row in targets if row.get("focus_team_ids")]
    target_by_map = {}
    for series_row in targets:
        for map_row in series_row.get("map_rows") or []:
            if map_row.get("match_id"):
                target_by_map[str(map_row["match_id"])] = (series_row, map_row)
    fetched = 0
    errors = 0

    existing_detail_payloads = list(existing_detail_payloads or [])
    existing_detail_attempts_for_series = 0
    existing_details_reused = 0
    existing_detail_errors = 0
    detail_successes = 0
    first_map_details_added = 0
    additional_map_details_added = 0
    last_request_at = None

    def remember_request_time(meta):
        nonlocal last_request_at
        timestamp = parse_time((meta or {}).get("fetched_at_utc")) if isinstance(meta, dict) else None
        if timestamp is not None and (last_request_at is None or timestamp > last_request_at):
            last_request_at = timestamp

    # Reuse the main collector's detail responses. Keep the requested match ID
    # even for failed responses so a 429/5xx is not retried immediately below.
    for payload in existing_detail_payloads:
        if not isinstance(payload, dict):
            continue
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        remember_request_time(meta)
        match = payload.get("match") if isinstance(payload.get("match"), dict) else None
        match_id = str(
            (match or {}).get("match_id")
            or payload.get("requested_match_id")
            or ""
        ).strip()
        target = target_by_map.get(match_id)
        if not target or match_id in by_match_id:
            continue
        existing_detail_attempts_for_series += 1
        series_row, map_row = target
        first_map = match_id == str(series_row.get("first_match_id") or "")
        if payload.get("status") != "OK" or match is None:
            existing_detail_errors += 1
            response_error = meta.get("error") or payload.get("status") or "NO_RESPONSE"
            transient = _is_retryable_detail_meta(meta)
            mark_detail_failure(
                match_id, response_error, response_meta=meta, retryable=transient
            )
            continue
        reported_match_id = str(match.get("match_id") or "").strip()
        if reported_match_id != match_id:
            existing_detail_errors += 1
            mark_detail_failure(match_id, "MATCH_ID_MISMATCH", response_meta=meta)
            continue
        map_context = {
            **series_row,
            **map_row,
            "series_key": series_row["series_key"],
            "series_id": series_row["series_id"],
            "first_match_id": series_row["first_match_id"],
        }
        normalized = normalize_series_match_detail(match, map_context)
        if normalized:
            observations.append(normalized)
            by_match_id[match_id] = normalized
            fetch_attempts.pop(match_id, None)
            existing_details_reused += 1
            detail_successes += 1
            if first_map:
                first_map_details_added += 1
            else:
                additional_map_details_added += 1
        else:
            existing_detail_errors += 1
            mark_detail_failure(
                match_id, "EXISTING_DETAIL_WITH_INSUFFICIENT_PLAYER_IDENTITY",
                response_meta=meta,
            )

    queue, queue_metrics = build_series_detail_queue(
        targets, by_match_id, fetch_attempts, now_dt
    )
    fetcher = match_fetcher or fetch_match_details
    budget = max(0, min(int(detail_budget), 12))
    try:
        request_interval = max(0.0, min(10.0, float(request_interval_seconds)))
    except (TypeError, ValueError):
        request_interval = 1.1

    for queued in queue[:budget]:
        deadline = current_deadline()
        if deadline is not None and deadline.exhausted:
            emit_collector_event("deadline_exhausted", provider="series_detail_queue", completed=fetched)
            break
        series_row = queued["series_row"]
        map_row = queued["map_row"]
        match_id = str(map_row.get("match_id") or "")
        if last_request_at is not None and request_interval:
            elapsed = (datetime.now(timezone.utc) - last_request_at).total_seconds()
            delay = request_interval - elapsed
            if delay > 0:
                deadline = current_deadline()
                if deadline is not None:
                    delay = min(delay, deadline.remaining)
                if delay > 0:
                    time.sleep(delay)
                deadline = current_deadline()
                if deadline is not None and deadline.exhausted:
                    emit_collector_event("deadline_exhausted", provider="series_detail_queue", completed=fetched)
                    break
        try:
            response = fetcher(match_id)
        except Exception as exc:
            errors += 1
            fetched += 1
            retryable_exception = isinstance(exc, (TimeoutError, ConnectionError, OSError))
            mark_detail_failure(
                match_id, type(exc).__name__, retryable=retryable_exception
            )
            last_request_at = datetime.now(timezone.utc)
            continue

        fetched += 1
        response_meta = (
            response.get("meta") if isinstance(response, dict)
            and isinstance(response.get("meta"), dict) else {}
        )
        remember_request_time(response_meta)
        if response_meta.get("fetched_at_utc") is None:
            last_request_at = datetime.now(timezone.utc)
        else:
            last_request_at = parse_time(response_meta.get("fetched_at_utc")) or datetime.now(timezone.utc)

        if isinstance(response, dict) and response.get("status") == "OK":
            match = response.get("match")
        elif isinstance(response, dict) and response.get("match_id"):
            match = response
        else:
            match = None

        reported_match_id = str(match.get("match_id") or "").strip() if isinstance(match, dict) else ""
        if match is not None and reported_match_id != match_id:
            match = None
            response_error = "MATCH_ID_MISMATCH"
        else:
            response_error = (
                response_meta.get("error")
                or (response.get("status") if isinstance(response, dict) else "NO_RESPONSE")
                or "PLAYER_IDENTITY_NOT_AVAILABLE"
            )

        map_context = {
            **series_row,
            **map_row,
            "series_key": series_row["series_key"],
            "series_id": series_row["series_id"],
            "first_match_id": series_row["first_match_id"],
        }
        normalized = normalize_series_match_detail(match, map_context) if match else None
        if normalized:
            observations.append(normalized)
            by_match_id[match_id] = normalized
            fetch_attempts.pop(match_id, None)
            detail_successes += 1
            if queued["stage"] == "FIRST_MAP":
                first_map_details_added += 1
            else:
                additional_map_details_added += 1
        else:
            errors += 1
            transient = _is_retryable_detail_meta(response_meta)
            mark_detail_failure(
                match_id, response_error, response_meta=response_meta, retryable=transient
            )

    observations.sort(key=lambda row: (int(row.get("start_time") or 0), str(row.get("match_id") or "")))
    _write_observations(observation_path, observations, fetch_attempts)
    examples, skipped = build_series_examples(targets, observations)
    report = _fit_series_model(examples, now=now, history_complete=history_complete)
    observed_ids = set(by_match_id)
    first_map_count = sum(
        1 for row in targets if str(row.get("first_match_id") or "") in observed_ids
    )
    expected_maps = sum(len(row.get("map_rows") or []) for row in targets)
    observed_map_count = sum(
        1 for row in targets
        for map_row in (row.get("map_rows") or [])
        if str(map_row.get("match_id") or "") in observed_ids
    )
    owner_first_map_count = sum(
        1 for row in owner_targets if str(row.get("first_match_id") or "") in observed_ids
    )
    owner_expected_maps = sum(len(row.get("map_rows") or []) for row in owner_targets)
    owner_observed_map_count = sum(
        1 for row in owner_targets
        for map_row in (row.get("map_rows") or [])
        if str(map_row.get("match_id") or "") in observed_ids
    )
    report["collection"] = {
        "completed_series_in_window": len(targets),
        "first_map_details_collected": first_map_count,
        "all_map_details_collected": observed_map_count,
        "map_details_available_in_window": expected_maps,
        "maps_waiting_for_details": max(0, expected_maps - observed_map_count),
        "detail_fetches_this_cycle": fetched + existing_detail_attempts_for_series,
        "direct_detail_fetches_this_cycle": fetched,
        "existing_detail_attempts_for_series": existing_detail_attempts_for_series,
        "existing_details_reused_this_cycle": existing_details_reused,
        "existing_detail_errors_this_cycle": existing_detail_errors,
        "detail_fetch_successes_this_cycle": detail_successes,
        "detail_fetch_errors_this_cycle": errors + existing_detail_errors,
        "first_map_details_added_this_cycle": first_map_details_added,
        "additional_map_details_added_this_cycle": additional_map_details_added,
        "first_map_queue_due": queue_metrics.get("first_map_due", 0),
        "first_map_queue_backoff": queue_metrics.get("first_map_backoff", 0),
        "additional_map_queue_due": queue_metrics.get("additional_map_due", 0),
        "additional_map_queue_backoff": queue_metrics.get("additional_map_backoff", 0),
        "first_map_queue_unresolved": queue_metrics.get("first_map_unresolved", 0),
        "focus_first_map_queue_due": queue_metrics.get("focus_team_first_map_due", 0),
        "owner_top10_first_map_queue_due": queue_metrics.get("owner_top10_first_map_due", 0),
        "general_first_map_queue_due": queue_metrics.get("general_first_map_due", 0),
        "request_interval_seconds": request_interval,
        "next_queue_stage": (
            f"{queue[0]['priority_group']}_{queue[0]['stage']}"
            if queue else "EMPTY_OR_ALL_RETRY_BACKOFF"
        ),
        "detail_ids_in_retry_backoff": sum(
            1 for value in fetch_attempts.values()
            if isinstance(value, dict) and parse_time(value.get("retry_after_utc")) is not None
            and parse_time(value.get("retry_after_utc")) > now_dt
        ),
        "detail_ids_with_attempt_history": len(fetch_attempts),
        "series_waiting_for_details": max(0, len(targets) - first_map_count),
        "usable_series_examples": len(examples),
        "skipped_examples": skipped,
        "detail_budget_per_cycle": budget,
        "lookback_days": SERIES_LOOKBACK_DAYS,
        "owner_top10_priority_enabled": bool(owner_team_ids),
        "owner_top10_opendota_ids": sorted(owner_team_ids),
        "focus_team_priority_enabled": bool(focus_team_ids),
        "focus_team_opendota_ids": sorted(focus_team_ids),
        "owner_top10_series_in_window": len(owner_targets),
        "owner_top10_first_map_details_collected": owner_first_map_count,
        "owner_top10_series_waiting_for_details": max(0, len(owner_targets) - owner_first_map_count),
        "owner_top10_map_details_available": owner_expected_maps,
        "owner_top10_map_details_collected": owner_observed_map_count,
        "owner_top10_maps_waiting_for_details": max(0, owner_expected_maps - owner_observed_map_count),
        "focus_team_series_in_window": len(focus_targets),
        "focus_team_first_map_details_collected": sum(
            1 for row in focus_targets if str(row.get("first_match_id") or "") in observed_ids
        ),
        "focus_team_series_waiting_for_details": max(
            0,
            len(focus_targets) - sum(
                1 for row in focus_targets if str(row.get("first_match_id") or "") in observed_ids
            ),
        ),
        "detail_queue_policy": (
            "FOCUS_TEAM_YANDEX_LIQUID_FIRST_MAPS_THEN_OTHER_OWNER_TOP10_FIRST_MAPS_THEN_GENERAL_FIRST_MAPS;"
            "ADDITIONAL_MAPS_AFTER_ALL_FIRST_MAPS;FEATURES_STILL_BUILT_CHRONOLOGICALLY"
        ),
        "one_training_example_per_series": True,
        "first_map_lineup_identifies_the_series_roster": True,
        "all_collected_series_maps_update_future_player_history": True,
        "no_series_id_inference": True,
    }
    report["roster_data_quality"] = build_roster_quality_report(
        observations,
        expected_series=targets,
        generated_at_utc=now_dt.isoformat(),
    )
    report["data_sources"] = [
        "OpenDota /proMatches (series identity and results)",
        "OpenDota /matches/{match_id} (lineup, match-time player statistics and rank_tier snapshots)",
    ]
    report["role_policy"] = {
        "direct_position_fields": ["position", "position_id", "positionId", "stratz_position"],
        "fallback": "lane_role plus team gold-per-minute ordering; marked INFERRED",
        "unknown_roles_are_not_fabricated": True,
    }
    report["team_change_policy"] = (
        "Observed player-team changes are reconstructed from previously collected pro-map lineups; "
        "they are not presented as official transfer announcements."
    )
    report["mmr_policy"] = (
        "Exact MMR is used only if a source explicitly supplies a numeric MMR field. "
        "OpenDota rank_tier is retained as a separate medal proxy and is never converted to MMR."
    )
    report["bookmaker_data_used"] = False
    _write_json(model_path, report.get("model") or {})
    _write_json(report_path, report)
    return report


def predict_series_probability(report, team_a_roster, team_b_roster, player_observations, team_a, team_b, start_time):
    """Predict only for distinct, validated rosters using finite pre-series evidence."""
    if (
        not isinstance(report, dict)
        or report.get("model_status") != "CALIBRATED"
        or report.get("numeric_probabilities_allowed") is not True
    ):
        return {"status": "WAIT_SERIES_MODEL_NOT_CALIBRATED", "probability": None}

    def normalize_roster(value):
        if not isinstance(value, (list, tuple, set)):
            return None
        normalized = [_positive_id(item) for item in value]
        if len(normalized) != 5 or any(item is None for item in normalized):
            return None
        if len(set(normalized)) != 5:
            return None
        return normalized

    roster_a = normalize_roster(team_a_roster)
    roster_b = normalize_roster(team_b_roster)
    if roster_a is None or roster_b is None or set(roster_a).intersection(roster_b):
        return {"status": "WAIT_CONFIRMED_FIVE_PLAYER_ROSTERS", "probability": None}

    team_a = _team(team_a)
    team_b = _team(team_b)
    if not team_a or not team_b or team_a.casefold() == team_b.casefold():
        return {"status": "WAIT_INVALID_SERIES_INPUT", "probability": None}

    cutoff_value = _number(start_time)
    if cutoff_value is None or cutoff_value <= 0 or not cutoff_value.is_integer():
        return {"status": "WAIT_INVALID_SERIES_INPUT", "probability": None}
    cutoff = int(cutoff_value)

    model = report.get("model")
    if not isinstance(model, dict):
        return {"status": "WAIT_INVALID_SERIES_MODEL", "probability": None}
    base_raw = model.get("base_weights")
    platt_raw = model.get("platt_weights")
    if not isinstance(base_raw, (list, tuple)) or not isinstance(platt_raw, (list, tuple)):
        return {"status": "WAIT_INVALID_SERIES_MODEL", "probability": None}
    if len(base_raw) != len(FEATURE_NAMES) + 1 or len(platt_raw) != 2:
        return {"status": "WAIT_INVALID_SERIES_MODEL", "probability": None}
    base = [_number(value) for value in base_raw]
    platt = [_number(value) for value in platt_raw]
    if any(value is None for value in base + platt):
        return {"status": "WAIT_INVALID_SERIES_MODEL", "probability": None}

    observations = player_observations if isinstance(player_observations, list) else []
    # The forecast path deliberately requires current rosters to be represented
    # in an evidence observation; it does not guess player/team assignments.
    player_history = defaultdict(list)
    roster_history = defaultdict(list)
    numeric_history_fields = (
        "rank_tier", "mmr", "gold_per_min", "xp_per_min", "kills",
        "deaths", "assists", "last_hits", "net_worth",
    )
    for row in observations:
        if not isinstance(row, dict):
            continue
        row_time = _number(row.get("start_time"))
        if row_time is None or row_time <= 0 or not row_time.is_integer():
            continue
        row_time = int(row_time)
        if row_time >= cutoff:
            continue
        players = row.get("players")
        if not isinstance(players, list):
            continue
        by_team = defaultdict(list)
        for player in players:
            if not isinstance(player, dict):
                continue
            account_id = _positive_id(player.get("account_id"))
            team_name = _team(player.get("team_name"))
            if not account_id or not team_name:
                continue
            normalized_player = dict(player)
            normalized_player["account_id"] = account_id
            normalized_player["team_name"] = team_name
            normalized_player["start_time"] = row_time
            for field in numeric_history_fields:
                normalized_player[field] = _number(player.get(field))
            position = player.get("position")
            if isinstance(position, bool):
                position = None
            try:
                position = int(position) if position is not None else None
            except (TypeError, ValueError, OverflowError):
                position = None
            normalized_player["position"] = position if position in (1, 2, 3, 4, 5) else None
            normalized_player["won_map"] = (
                player.get("won_map") if isinstance(player.get("won_map"), bool) else None
            )
            player_history[account_id].append(normalized_player)
            by_team[team_name].append(account_id)
        for team_name, account_ids in by_team.items():
            roster_history[team_name.casefold()].append({
                "start_time": row_time,
                "account_ids": sorted(set(account_ids)),
            })

    dummy_series = {
        "start_time": cutoff, "radiant_name": team_a,
        "dire_name": team_b, "winner_team": team_a,
        "series_key": "live", "series_id": "live",
    }
    a_players = [{"account_id": account_id, "team_name": team_a} for account_id in roster_a]
    b_players = [{"account_id": account_id, "team_name": team_b} for account_id in roster_b]
    fake_observation = {"players": a_players + b_players}
    features, reason = _build_features_for_series(
        dummy_series, fake_observation, player_history, roster_history
    )
    if reason:
        return {"status": "WAIT_PLAYER_HISTORY", "probability": None, "reason": reason}

    raw_logit = _dot(base, [1.0, *features["features"]])
    calibrated_logit = _dot(platt, [1.0, raw_logit])
    if not math.isfinite(raw_logit) or not math.isfinite(calibrated_logit):
        return {"status": "WAIT_INVALID_SERIES_MODEL", "probability": None}
    probability = _sigmoid(calibrated_logit)
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        return {"status": "WAIT_INVALID_SERIES_MODEL", "probability": None}
    return {
        "status": "CALIBRATED",
        "team_a": features["team_a"],
        "team_b": features["team_b"],
        "team_a_win_probability": round(probability, 6),
        "team_b_win_probability": round(1.0 - probability, 6),
        "feature_values": dict(zip(FEATURE_NAMES, features["features"])),
        "bookmaker_data_used": False,
    }
