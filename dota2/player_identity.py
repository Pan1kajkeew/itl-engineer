from __future__ import annotations

import gzip
import json
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .quality import parse_time

IDENTITY_HISTORY_FILENAME = "historical/player_identity_history.json.gz"
OWNER_IDENTITY_MAP_PATH = Path(__file__).with_name("config") / "owner_top10_identity_map.json"


def _player_id(value):
    if value in (None, "", 0, "0"):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return str(parsed) if parsed > 0 else None


def _utc(value):
    parsed = parse_time(value)
    return parsed.isoformat().replace("+00:00", "Z") if parsed else None


def _team_key(value):
    return " ".join(str(value or "").casefold().replace("_", " ").split())


def _owner_top10_rows(path=None):
    target = Path(path) if path else OWNER_IDENTITY_MAP_PATH
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        rows = payload.get("teams") if isinstance(payload, dict) else None
    except (OSError, ValueError, TypeError):
        rows = None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _field_source(player, field, fallback):
    provenance = player.get("field_provenance")
    source = provenance.get(field) if isinstance(provenance, dict) else None
    return str(source or fallback)


def enrich_observations_with_match_team_ids(observations, historical_matches):
    """Attach provider team IDs only via exact match_id + player_slot side linkage."""
    candidates = defaultdict(lambda: {"radiant": set(), "dire": set()})
    for row in historical_matches if isinstance(historical_matches, list) else []:
        if not isinstance(row, dict) or row.get("match_id") in (None, ""):
            continue
        match_id = str(row.get("match_id"))
        for side, field in (
            ("radiant", "radiant_team_id"),
            ("dire", "dire_team_id"),
        ):
            team_id = str(row.get(field) or "").strip()
            if team_id:
                candidates[match_id][side].add(team_id)

    by_match_id = {}
    conflicting_match_ids = set()
    for match_id, sides in candidates.items():
        if len(sides["radiant"]) > 1 or len(sides["dire"]) > 1:
            conflicting_match_ids.add(match_id)
            continue
        by_match_id[match_id] = {
            "radiant_team_id": next(iter(sides["radiant"])) if sides["radiant"] else None,
            "dire_team_id": next(iter(sides["dire"])) if sides["dire"] else None,
        }

    enriched = 0
    unmatched_match_ids = 0
    unchanged = []
    for observation in observations if isinstance(observations, list) else []:
        if not isinstance(observation, dict):
            continue
        row = dict(observation)
        match_id = str(row.get("match_id") or row.get("map_id") or "").strip()
        match = by_match_id.get(match_id)
        if match is None:
            unmatched_match_ids += 1
            unchanged.append(row)
            continue
        players = []
        radiant_id = match.get("radiant_team_id")
        dire_id = match.get("dire_team_id")
        for player in row.get("players") or []:
            if not isinstance(player, dict):
                continue
            item = dict(player)
            if item.get("team_id") in (None, ""):
                try:
                    slot = int(item.get("player_slot"))
                except (TypeError, ValueError):
                    slot = None
                candidate = radiant_id if slot is not None and 0 <= slot < 128 else (
                    dire_id if slot is not None and 128 <= slot < 256 else None
                )
                if candidate not in (None, ""):
                    item["team_id"] = str(candidate)
                    item["team_id_provenance"] = (
                        "OpenDotaProMatches.exact_match_id+player_slot.radiant_team_id"
                        if slot < 128
                        else "OpenDotaProMatches.exact_match_id+player_slot.dire_team_id"
                    )
                    enriched += 1
            players.append(item)
        row["players"] = players
        unchanged.append(row)
    return unchanged, {
        "source": "OpenDotaProMatches",
        "join_key": "exact_match_id",
        "side_key": "player_slot",
        "player_team_ids_added": enriched,
        "observations_without_exact_match_link": unmatched_match_ids,
        "conflicting_match_ids_excluded": len(conflicting_match_ids),
        "nickname_or_approximate_time_join_used": False,
    }


def build_player_identity_history(
    observations,
    generated_at_utc=None,
    owner_team_rows=None,
):
    """Build an append-derived identity/roster evidence registry keyed only by stable account ID.

    Match lineup observations prove that a player appeared for a team in that match.
    They do not prove an official transfer date or uninterrupted membership interval.
    """
    rows = [
        row for row in (observations if isinstance(observations, list) else [])
        if isinstance(row, dict)
    ]
    rows.sort(key=lambda row: (
        parse_time(row.get("start_time")) or datetime.max.replace(tzinfo=timezone.utc),
        str(row.get("match_id") or ""),
    ))

    owners = owner_team_rows if isinstance(owner_team_rows, list) else _owner_top10_rows()
    owner_by_name = {}
    owner_catalog = {}
    for owner in owners:
        canonical = str(owner.get("canonical_name") or "").strip()
        display = str(owner.get("opendota_display_name") or "").strip()
        if not canonical:
            continue
        owner_catalog[canonical] = str(owner.get("mapping_status") or "UNKNOWN")
        if owner.get("mapping_status") != "MATCH_LINKED":
            continue
        owner_by_name[_team_key(canonical)] = canonical
        if display:
            owner_by_name[_team_key(display)] = canonical

    players = {}
    unresolved_rows = []
    seen_player_maps = set()
    duplicate_player_map_rows = 0
    roster_observations = {}
    role_observation_count = 0
    total_player_rows = 0

    for observation in rows:
        match_id = str(observation.get("match_id") or observation.get("map_id") or "").strip()
        if not match_id:
            continue
        start_at = _utc(observation.get("start_time"))
        captured_at = _utc(observation.get("captured_at_utc"))
        source = str(observation.get("source") or "LEGACY_OR_UNSPECIFIED")
        source_endpoint = str(observation.get("source_endpoint") or "NOT_RECORDED")
        series_id = str(observation.get("series_id") or "") or None
        series_key = str(observation.get("series_key") or "") or None

        per_match_rosters = defaultdict(set)
        per_match_team_ids = defaultdict(set)
        per_match_team_id_sources = defaultdict(set)
        for player in observation.get("players") or []:
            if not isinstance(player, dict):
                continue
            total_player_rows += 1
            account_id = _player_id(player.get("account_id"))
            name = str(player.get("player_name") or player.get("name") or "").strip()[:100]
            team_name = str(player.get("team_name") or "").strip()
            if not account_id:
                unresolved_rows.append({
                    "match_id": match_id,
                    "display_name": name or None,
                    "team_name": team_name or None,
                    "identity_status": "UNRESOLVED_NO_STABLE_ACCOUNT_ID",
                    "nickname_used_as_identity": False,
                })
                continue

            dedupe_key = (match_id, account_id)
            if dedupe_key in seen_player_maps:
                duplicate_player_map_rows += 1
                continue
            seen_player_maps.add(dedupe_key)

            record = players.setdefault(account_id, {
                "player_id": f"opendota-account:{account_id}",
                "identity_status": "ACCOUNT_ID_CONFIRMED",
                "provider_ids": {"opendota_account_id": account_id},
                "_aliases": {},
                "_team_observations": [],
                "_role_observations": [],
                "_rating_observations": [],
                "match_ids": set(),
            })
            record["match_ids"].add(match_id)

            if name:
                alias_key = name.casefold()
                alias = record["_aliases"].setdefault(alias_key, {
                    "normalized_key": alias_key,
                    "observed_values": set(),
                    "first_observed_at_utc": start_at,
                    "last_observed_at_utc": start_at,
                    "observation_count": 0,
                    "source_fields": set(),
                    "match_ids": set(),
                })
                alias["observed_values"].add(name)
                alias["observation_count"] += 1
                alias["match_ids"].add(match_id)
                alias["source_fields"].add(
                    _field_source(player, "player_name", "LEGACY_OR_UNSPECIFIED")
                )
                if start_at:
                    current_first = parse_time(alias.get("first_observed_at_utc"))
                    current_last = parse_time(alias.get("last_observed_at_utc"))
                    observed = parse_time(start_at)
                    if current_first is None or (observed and observed < current_first):
                        alias["first_observed_at_utc"] = start_at
                    if current_last is None or (observed and observed > current_last):
                        alias["last_observed_at_utc"] = start_at

            if team_name:
                team_id = str(player.get("team_id") or "").strip() or None
                team_obs = {
                    "team_name": team_name,
                    "team_id": team_id,
                    "team_id_provenance": player.get("team_id_provenance") or "NOT_RECORDED",
                    "match_id": match_id,
                    "series_id": series_id,
                    "series_key": series_key,
                    "observed_at_utc": start_at,
                    "captured_at_utc": captured_at,
                    "evidence_status": "OBSERVED_MATCH_LINEUP",
                    "confidence": "SOURCE_MATCH_LEVEL",
                    "source": source,
                    "source_endpoint": source_endpoint,
                    "provenance": (
                        "OpenDotaMatchDetails.players.player_slot + "
                        "match radiant/dire team identity"
                    ),
                }
                record["_team_observations"].append(team_obs)
                per_match_rosters[team_name].add(account_id)
                if team_id:
                    team_key = (match_id, _team_key(team_name))
                    per_match_team_ids[team_key].add(team_id)
                    per_match_team_id_sources[team_key].add(
                        str(player.get("team_id_provenance") or "NOT_RECORDED")
                    )

            position = player.get("position")
            if position not in (1, 2, 3, 4, 5):
                position = None
            position_source = str(player.get("position_source") or "UNKNOWN").upper()
            role_obs = {
                "match_id": match_id,
                "observed_at_utc": start_at,
                "position": position,
                "position_source": position_source,
                "lane_role": player.get("lane_role"),
                "is_roaming": player.get("is_roaming"),
                "evidence_status": (
                    "DIRECT_SOURCE_POSITION" if position is not None and position_source == "DIRECT"
                    else "INFERRED_ROLE" if position is not None and position_source.startswith("INFERRED")
                    else "UNKNOWN_ROLE"
                ),
                "provenance": _field_source(player, "position", "NOT_RECORDED"),
            }
            record["_role_observations"].append(role_obs)
            role_observation_count += 1

            rating = {
                "match_id": match_id,
                "observed_at_utc": start_at,
                "rank_tier": player.get("rank_tier"),
                "mmr": player.get("mmr"),
                "rank_tier_provenance": _field_source(player, "rank_tier", "NOT_RECORDED"),
                "mmr_provenance": _field_source(player, "mmr", "NOT_RECORDED"),
            }
            if rating["rank_tier"] is not None or rating["mmr"] is not None:
                record["_rating_observations"].append(rating)

        for team_name, account_ids in per_match_rosters.items():
            team_key = _team_key(team_name)
            key = (match_id, team_key)
            roster_observations[key] = {
                "team_name": team_name,
                "team_id": (
                    next(iter(per_match_team_ids[(match_id, team_key)]))
                    if len(per_match_team_ids[(match_id, team_key)]) == 1 else None
                ),
                "team_id_status": (
                    "EXACT_MATCH_SIDE_ID" if len(per_match_team_ids[(match_id, team_key)]) == 1
                    else "CONFLICTING_TEAM_IDS" if len(per_match_team_ids[(match_id, team_key)]) > 1
                    else "NOT_AVAILABLE"
                ),
                "team_id_provenance": sorted(
                    per_match_team_id_sources[(match_id, team_key)]
                ),
                "owner_top10_display_name_candidate": owner_by_name.get(team_key),
                "match_id": match_id,
                "series_id": series_id,
                "observed_at_utc": start_at,
                "captured_at_utc": captured_at,
                "player_ids": sorted(account_ids),
                "identified_player_count": len(account_ids),
                "lineup_status": "FULL_FIVE_IDENTITIES" if len(account_ids) == 5 else (
                    "PARTIAL_LINEUP" if 0 < len(account_ids) < 5 else "INVALID_LINEUP"
                ),
                "evidence_status": "OBSERVED_MATCH_LINEUP",
                "source": source,
                "source_endpoint": source_endpoint,
            }

    player_rows = []
    observed_team_changes = []
    team_coverage = defaultdict(lambda: {"match_ids": set(), "player_ids": set(), "roster_observations": 0})
    owner_player_ids = defaultdict(set)
    owner_match_ids = defaultdict(set)
    for account_id, record in players.items():
        aliases = []
        for alias in record.pop("_aliases").values():
            aliases.append({
                "normalized_key": alias["normalized_key"],
                "observed_values": sorted(alias["observed_values"]),
                "first_observed_at_utc": alias["first_observed_at_utc"],
                "last_observed_at_utc": alias["last_observed_at_utc"],
                "observation_count": alias["observation_count"],
                "source_fields": sorted(alias["source_fields"]),
                "match_ids": sorted(alias["match_ids"]),
                "valid_from_utc": None,
                "valid_to_utc": None,
                "validity_status": "OBSERVATION_BOUNDS_ONLY_NOT_OFFICIAL_ALIAS_INTERVAL",
            })
        aliases.sort(key=lambda item: (
            parse_time(item.get("first_observed_at_utc")) or datetime.max.replace(tzinfo=timezone.utc),
            item["normalized_key"],
        ))

        team_obs = record.pop("_team_observations")
        team_obs.sort(key=lambda item: (
            parse_time(item.get("observed_at_utc")) or datetime.max.replace(tzinfo=timezone.utc),
            item["match_id"],
            item["team_name"],
        ))
        grouped_teams = defaultdict(list)
        for item in team_obs:
            grouped_teams[_team_key(item["team_name"])].append(item)
            coverage = team_coverage[item["team_name"]]
            coverage["match_ids"].add(item["match_id"])
            coverage["player_ids"].add(account_id)
            owner_team = owner_by_name.get(_team_key(item["team_name"]))
            if owner_team:
                owner_player_ids[owner_team].add(account_id)
                owner_match_ids[owner_team].add(item["match_id"])
        memberships = []
        for key, items in grouped_teams.items():
            memberships.append({
                "team_name": items[0]["team_name"],
                "owner_top10_display_name_candidate": owner_by_name.get(key),
                "first_observed_at_utc": items[0]["observed_at_utc"],
                "last_observed_at_utc": items[-1]["observed_at_utc"],
                "observed_match_count": len(items),
                "match_ids": [item["match_id"] for item in items],
                "team_ids_observed": sorted({
                    str(item["team_id"]) for item in items if item.get("team_id")
                }),
                "team_id_provenance": sorted({
                    str(item["team_id_provenance"]) for item in items
                    if item.get("team_id_provenance")
                }),
                "valid_from_utc": None,
                "valid_to_utc": None,
                "interval_status": "NOT_ESTABLISHED_FROM_MATCH_OBSERVATIONS",
                "evidence_basis": "MATCH_LINEUP_OBSERVATIONS_ONLY",
            })
        for previous, current in zip(team_obs, team_obs[1:]):
            if _team_key(previous["team_name"]) == _team_key(current["team_name"]):
                continue
            observed_team_changes.append({
                "player_id": record["player_id"],
                "from_team_observation": {
                    "team_name": previous["team_name"],
                    "team_id": previous.get("team_id"),
                    "match_id": previous["match_id"],
                    "observed_at_utc": previous["observed_at_utc"],
                },
                "to_team_observation": {
                    "team_name": current["team_name"],
                    "team_id": current.get("team_id"),
                    "match_id": current["match_id"],
                    "observed_at_utc": current["observed_at_utc"],
                },
                "event_type": "OBSERVED_TEAM_CHANGE",
                "evidence_status": "TEAM_CHANGE_BETWEEN_MATCH_OBSERVATIONS",
                "official_transfer_date_utc": None,
                "valid_from_utc": None,
                "valid_to_utc": None,
                "reason": "The actual change date is not established by match lineups alone.",
            })

        roles = record.pop("_role_observations")
        roles.sort(key=lambda item: (
            parse_time(item.get("observed_at_utc")) or datetime.max.replace(tzinfo=timezone.utc),
            item["match_id"],
        ))
        ratings = record.pop("_rating_observations")
        ratings.sort(key=lambda item: (
            parse_time(item.get("observed_at_utc")) or datetime.max.replace(tzinfo=timezone.utc),
            item["match_id"],
        ))
        record["aliases"] = aliases
        record["team_membership_observations"] = team_obs
        record["membership_intervals"] = memberships
        record["role_observations"] = roles
        record["rating_observations"] = ratings
        record["observed_match_count"] = len(record["match_ids"])
        record["observed_match_ids"] = sorted(record.pop("match_ids"))
        record["first_observed_at_utc"] = (
            team_obs[0]["observed_at_utc"] if team_obs else (
                aliases[0]["first_observed_at_utc"] if aliases else None
            )
        )
        record["last_observed_at_utc"] = (
            team_obs[-1]["observed_at_utc"] if team_obs else (
                aliases[-1]["last_observed_at_utc"] if aliases else None
            )
        )
        record["identity_policy"] = "ACCOUNT_ID_ONLY_NO_NICKNAME_MERGE"
        record["official_transfer_events"] = []
        player_rows.append(record)

    player_rows.sort(key=lambda row: (
        row.get("first_observed_at_utc") or "",
        row["player_id"],
    ))
    roster_rows = sorted(
        roster_observations.values(),
        key=lambda item: (item.get("observed_at_utc") or "", item["match_id"], item["team_name"]),
    )
    for roster in roster_rows:
        team_coverage[roster["team_name"]]["roster_observations"] += 1

    coverage_rows = []
    for team_name, values in sorted(team_coverage.items(), key=lambda item: _team_key(item[0])):
        coverage_rows.append({
            "team_name": team_name,
            "owner_top10_display_name_candidate": owner_by_name.get(_team_key(team_name)),
            "observed_match_count": len(values["match_ids"]),
            "unique_player_count": len(values["player_ids"]),
            "roster_observation_count": values["roster_observations"],
        })
    owner_coverage = []
    for team, mapping_status in sorted(owner_catalog.items(), key=lambda item: _team_key(item[0])):
        match_linked = mapping_status == "MATCH_LINKED"
        owner_coverage.append({
            "team_name": team,
            "mapping_status": mapping_status,
            "observed_match_count": len(owner_match_ids[team]),
            "unique_player_count": len(owner_player_ids[team]),
            "evidence_status": (
                "CROSS_PROVIDER_MAPPING_NOT_MATCH_LINKED" if not match_linked
                else "EXACT_DISPLAY_NAME_MATCH_CANDIDATE_CURRENT_CROSSWALK_UNBOUNDED"
                if owner_match_ids[team]
                else "NO_MATCH_LINEUP_EVIDENCE"
            ),
            "identity_validity_intervals_established": False,
        })

    valid_timestamp_count = sum(1 for row in rows if _utc(row.get("start_time")))
    report = {
        "schema_version": 1,
        "generated_at_utc": _utc(generated_at_utc) or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "identity_key": "OpenDota account_id / Steam account ID when directly supplied",
        "identity_policy": {
            "account_id_is_primary_key": True,
            "nicknames_are_never_used_to_merge_players": True,
            "team_assignments_are_match_lineup_observations": True,
            "current_roster_is_never_backfilled_into_old_matches": True,
            "official_transfer_dates_require_independent_dated_evidence": True,
            "match_observations_do_not_establish_continuous_membership_intervals": True,
        },
        "coverage": {
            "observation_rows": len(rows),
            "player_rows_seen": total_player_rows,
            "players_with_stable_account_id": len(player_rows),
            "unique_player_map_observations": len(seen_player_maps),
            "duplicate_player_map_rows": duplicate_player_map_rows,
            "unresolved_rows_without_stable_id": len(unresolved_rows),
            "unresolved_rows_sample": unresolved_rows[:50],
            "roster_observation_count": len(roster_rows),
            "full_five_player_roster_observations": sum(
                row["lineup_status"] == "FULL_FIVE_IDENTITIES" for row in roster_rows
            ),
            "observed_team_change_count": len(observed_team_changes),
            "official_transfer_event_count": 0,
            "official_membership_interval_count": 0,
            "role_observation_count": role_observation_count,
            "observations_with_valid_match_time": valid_timestamp_count,
        },
        "team_coverage": coverage_rows,
        "owner_top10_coverage": owner_coverage,
        "players": player_rows,
        "roster_observations": roster_rows,
        "observed_team_changes": observed_team_changes,
        "unresolved_player_rows": unresolved_rows,
    }
    return report


def write_player_identity_history(path, payload):
    """Atomically persist the derived player registry as a compressed UTF-8 JSON document."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(fd, "wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
                compressed.write(data)
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(temporary_name, target)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def read_player_identity_history(path):
    target = Path(path)
    with gzip.open(target, "rt", encoding="utf-8") as stream:
        return json.load(stream)
