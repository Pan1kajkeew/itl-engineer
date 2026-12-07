from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from math import isfinite


_PLAYER_FIELDS = (
    "account_id",
    "player_name",
    "position",
    "rank_tier",
    "mmr",
    "gold_per_min",
    "xp_per_min",
    "kills",
    "deaths",
    "assists",
    "last_hits",
    "net_worth",
    "hero_id",
)


def _valid_number(value) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        return isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _valid_player_id(value) -> bool:
    if value in (None, "", 0, "0"):
        return False
    try:
        return int(value) > 0
    except (TypeError, ValueError, OverflowError):
        return False


def _lineup_profile(observation: dict) -> dict:
    players = observation.get("players")
    players = players if isinstance(players, list) else []
    by_team: dict[str, set[str]] = {}
    all_ids = []
    for player in players:
        if not isinstance(player, dict):
            continue
        account_id = player.get("account_id")
        team_name = str(player.get("team_name") or "").strip().casefold()
        if _valid_player_id(account_id):
            account_id = str(account_id).strip()
            all_ids.append(account_id)
            if team_name:
                by_team.setdefault(team_name, set()).add(account_id)

    team_counts = sorted(len(ids) for ids in by_team.values())
    identified = len(set(all_ids))
    duplicate_ids = max(0, len(all_ids) - identified)
    if len(team_counts) == 2:
        smaller, larger = team_counts
    else:
        smaller, larger = 0, identified

    return {
        "player_rows": len([item for item in players if isinstance(item, dict)]),
        "identified_player_count": identified,
        "identified_players_by_team": team_counts,
        "team_count_with_identified_players": len(team_counts),
        "is_full_10_player_lineup": len(team_counts) == 2 and smaller == 5 and larger == 5 and identified == 10,
        "is_at_least_8_player_lineup": len(team_counts) == 2 and smaller >= 4 and larger >= 4 and identified >= 8,
        "duplicate_account_id_rows": duplicate_ids,
    }


def build_roster_quality_report(
    observations,
    expected_series=None,
    generated_at_utc: str | None = None,
) -> dict:
    """Summarize roster identity and player-field evidence without changing training data."""
    rows = [
        row for row in (observations if isinstance(observations, list) else [])
        if isinstance(row, dict)
    ]
    expected = [
        row for row in (expected_series if isinstance(expected_series, list) else [])
        if isinstance(row, dict) and row.get("first_match_id") not in (None, "")
    ]

    map_ids = [str(row.get("match_id") or row.get("map_id") or "").strip() for row in rows]
    valid_map_ids = [value for value in map_ids if value]
    map_counts = Counter(valid_map_ids)
    duplicate_map_ids = sorted(value for value, count in map_counts.items() if count > 1)
    profiles = [_lineup_profile(row) for row in rows]

    total_player_rows = 0
    identified_player_rows = 0
    exact_mmr_rows = 0
    rank_tier_rows = 0
    role_direct_rows = 0
    role_inferred_rows = 0
    role_unknown_rows = 0
    duplicate_account_id_rows = 0
    field_source_counts = {field: Counter() for field in _PLAYER_FIELDS}
    stat_presence = Counter()
    source_counts = Counter()
    endpoint_counts = Counter()
    missing_capture_timestamp = 0
    invalid_capture_timestamp = 0
    missing_start_time = 0
    invalid_start_time = 0

    stat_fields = (
        "gold_per_min", "xp_per_min", "kills", "deaths", "assists",
        "last_hits", "net_worth", "hero_id",
    )

    for observation in rows:
        source_counts[str(observation.get("source") or "LEGACY_OR_UNSPECIFIED")] += 1
        endpoint_counts[str(observation.get("source_endpoint") or "NOT_RECORDED")] += 1

        captured = observation.get("captured_at_utc")
        if not captured:
            missing_capture_timestamp += 1
        elif not _valid_timestamp(captured):
            invalid_capture_timestamp += 1

        started = observation.get("start_time")
        if started in (None, ""):
            missing_start_time += 1
        elif not _valid_timestamp(started):
            invalid_start_time += 1

        players = observation.get("players")
        if not isinstance(players, list):
            continue
        for player in players:
            if not isinstance(player, dict):
                continue
            total_player_rows += 1
            account_id = player.get("account_id")
            if _valid_player_id(account_id):
                identified_player_rows += 1
            if _valid_number(player.get("mmr")) and float(player["mmr"]) > 0:
                exact_mmr_rows += 1
            if _valid_number(player.get("rank_tier")) and 0 <= float(player["rank_tier"]) <= 80:
                rank_tier_rows += 1

            position = player.get("position")
            role_source = str(player.get("position_source") or "UNKNOWN").upper()
            if position in (1, 2, 3, 4, 5) and role_source == "DIRECT":
                role_direct_rows += 1
            elif position in (1, 2, 3, 4, 5) and role_source.startswith("INFERRED"):
                role_inferred_rows += 1
            else:
                role_unknown_rows += 1

            provenance = player.get("field_provenance")
            provenance = provenance if isinstance(provenance, dict) else {}
            for field in _PLAYER_FIELDS:
                provider = provenance.get(field)
                if provider:
                    field_source_counts[field][str(provider)] += 1

            for field in stat_fields:
                if player.get(field) not in (None, ""):
                    stat_presence[field] += 1

        profile = _lineup_profile(observation)
        duplicate_account_id_rows += profile["duplicate_account_id_rows"]

    full_lineups = sum(1 for profile in profiles if profile["is_full_10_player_lineup"])
    partial_lineups = sum(1 for profile in profiles if profile["is_at_least_8_player_lineup"])
    first_map_ids = {str(row.get("match_id") or "") for row in rows if row.get("match_id")}
    first_maps_found = sum(1 for row in expected if str(row.get("first_match_id")) in first_map_ids)
    first_map_profiles = {
        str(row.get("match_id") or row.get("map_id") or ""): profile
        for row, profile in zip(rows, profiles)
    }
    full_first_lineups = sum(
        1 for row in expected
        if first_map_profiles.get(str(row.get("first_match_id")), {}).get("is_full_10_player_lineup")
    )
    player_denominator = max(1, total_player_rows)

    if not rows:
        quality_status = "NO_OBSERVATIONS"
    elif full_lineups == len(rows):
        quality_status = "ALL_OBSERVATIONS_HAVE_10_IDENTITIES"
    elif partial_lineups:
        quality_status = "MIXED_IDENTITY_COVERAGE"
    else:
        quality_status = "NO_OBSERVATION_MEETS_8_PLAYER_IDENTITY_THRESHOLD"

    return {
        "schema_version": 1,
        "generated_at_utc": generated_at_utc or datetime.now(timezone.utc).isoformat(),
        "quality_status": quality_status,
        "observation_count": len(rows),
        "distinct_map_id_count": len(map_counts),
        "missing_map_id_observations": sum(1 for value in map_ids if not value),
        "duplicate_map_observation_count": sum(count - 1 for count in map_counts.values() if count > 1),
        "duplicate_map_ids_sample": duplicate_map_ids[:50],
        "duplicate_map_ids_truncated": len(duplicate_map_ids) > 50,
        "lineup_identity": {
            "player_rows": total_player_rows,
            "identified_player_rows": identified_player_rows,
            "identity_coverage_pct": round(100.0 * identified_player_rows / player_denominator, 2)
            if total_player_rows else 0.0,
            "full_10_identity_lineups": full_lineups,
            "at_least_8_identity_lineups": partial_lineups,
            "duplicate_account_id_rows": duplicate_account_id_rows,
            "first_map_rosters_found": first_maps_found,
            "first_map_rosters_expected": len(expected),
            "first_map_full_10_identity_lineups": full_first_lineups,
        },
        "role_evidence": {
            "direct_position_rows": role_direct_rows,
            "inferred_position_rows": role_inferred_rows,
            "unknown_position_rows": role_unknown_rows,
            "direct_position_pct": round(100.0 * role_direct_rows / player_denominator, 2)
            if total_player_rows else 0.0,
            "inferred_position_pct": round(100.0 * role_inferred_rows / player_denominator, 2)
            if total_player_rows else 0.0,
            "unknown_position_pct": round(100.0 * role_unknown_rows / player_denominator, 2)
            if total_player_rows else 0.0,
        },
        "rating_evidence": {
            "exact_numeric_mmr_rows": exact_mmr_rows,
            "exact_numeric_mmr_coverage_pct": round(100.0 * exact_mmr_rows / player_denominator, 2)
            if total_player_rows else 0.0,
            "rank_tier_rows": rank_tier_rows,
            "rank_tier_coverage_pct": round(100.0 * rank_tier_rows / player_denominator, 2)
            if total_player_rows else 0.0,
            "mmr_and_rank_tier_are_separate_fields": True,
        },
        "player_stat_field_coverage": {
            field: {
                "present_rows": stat_presence[field],
                "coverage_pct": round(100.0 * stat_presence[field] / player_denominator, 2)
                if total_player_rows else 0.0,
            }
            for field in stat_fields
        },
        "field_provenance": {
            field: {
                "attributed_rows": sum(counts.values()),
                "source_counts": dict(sorted(counts.items())),
            }
            for field, counts in field_source_counts.items()
        },
        "source_counts": dict(sorted(source_counts.items())),
        "source_endpoint_counts": dict(sorted(endpoint_counts.items())),
        "timestamp_integrity": {
            "missing_capture_timestamp": missing_capture_timestamp,
            "invalid_capture_timestamp": invalid_capture_timestamp,
            "missing_start_time": missing_start_time,
            "invalid_start_time": invalid_start_time,
            "capture_timestamp_is_collection_time_not_provider_update_time": True,
            "provider_updated_at_available": False,
        },
        "interpretation": {
            "team_changes_are_observed_lineup_changes_not_official_transfer_records": True,
            "rank_tier_is_not_numeric_mmr": True,
            "inferred_roles_are_not_direct_source_positions": True,
            "legacy_observations_without_field_provenance_are_not_retroactively_attributed": True,
            "this_report_is_diagnostic_and_does_not_override_model_release_gates": True,
        },
    }


def _valid_timestamp(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        try:
            datetime.fromtimestamp(value, tz=timezone.utc)
            return True
        except (ValueError, OverflowError, OSError):
            return False
    if not isinstance(value, str) or not value.strip():
        return False
    candidate = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return False
    return parsed.tzinfo is not None
