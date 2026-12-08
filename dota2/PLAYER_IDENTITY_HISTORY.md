# Dota2ty Player Identity and Roster Evidence History

## Purpose

`player_identity_history.json.gz` is a derived, restart-safe index over the historical OpenDota match-detail observations collected by the series model. It is not a second source of match truth and does not manufacture official transfer records.

Runtime path:

```text
$DATA_DIR/historical/player_identity_history.json.gz
```

The registry is rebuilt from the canonical archived observations on each series-model collector update, atomically written as gzip JSON, and included in the encrypted `dota2-runtime-state` artifact. The compact coverage summary is included in `series_calibration_model.player_identity_history` and source health. Full account IDs and match-level observations are not copied into the public latest snapshot.

## Identity rules

- Primary player key: directly observed OpenDota `account_id` (or its documented `steamAccountId` equivalent when that exact field is supplied).
- Provider ID representation is namespaced: `opendota-account:{account_id}`.
- Nicknames are aliases observed for the same stable account ID. They are never used to merge two accounts.
- A row without a stable account ID is retained in `unresolved_player_rows`; it is not promoted to a player entity.
- Match records are deduplicated by exact `(match_id, account_id)`.
- No Steam/OpenDota/STRATZ identity crosswalk is invented. Additional provider IDs may be appended only with an explicit cross-provider evidence record.

## Team and roster evidence

Each player record contains:
- `team_membership_observations`: one observed appearance for a team in an exact match, with match ID, series ID, observation time, provider team ID when available, source and provenance;
- `membership_intervals`: grouped observation bounds for a team, not formal validity intervals;
- `official_transfer_events`: currently empty because match lineups alone do not prove official transfer dates.

For each team appearance, `player_slot` assigns the player to the Radiant or Dire side. The team ID is attached from the exact OpenDota `/proMatches` record with the same `match_id`. Historical observations missing a team ID are enriched only through this exact match-ID + player-slot linkage. Nickname similarity, approximate timestamp joins and current-team crosswalks are not used to assign a historical team ID.

Roster observations are map-scoped and retain all identified account IDs. A five-player roster is labelled `FULL_FIVE_IDENTITIES`; partial records remain partial. The index never substitutes a current five-player roster into an old match.

## Temporal semantics

The registry distinguishes three concepts:

| Field | Meaning |
|---|---|
| `observed_at_utc` | Match start timestamp reported in the historical match record |
| `captured_at_utc` | Time the collector fetched the match details |
| `first_observed_at_utc` / `last_observed_at_utc` | Earliest/latest collected match appearances or alias observations |
| `valid_from_utc` / `valid_to_utc` | Reserved for independently evidenced validity; remain null for lineup-only observations |
| `official_transfer_date_utc` | Reserved for dated official transfer evidence; remains null |

A change from one team appearance to another creates an `OBSERVED_TEAM_CHANGE` edge between the two exact observations. It does not claim that the transfer happened on either match date.

## Nickname and role history

- Alias rows retain observed value(s), first/last observation times, source fields and exact match IDs.
- Position 1–5 is stored with its source. `DIRECT` positions remain distinct from `INFERRED_*` assignments.
- Lane role and roaming flags are retained separately; lane role is not silently relabelled as an official position.
- Role observations are match-scoped and chronological. A role change is a change between observations, not an inferred role-change date.
- `rank_tier` and exact numeric `mmr` remain separate, timestamped rating observations. Rank tier is never converted into MMR.

## Current limitations

- The registry can only cover player details that were actually fetched and retained. Missing match detail is not evidence that a player was absent.
- Owner Top-10 coverage is reported separately. Current match-linked cross-provider mappings remain unbounded historically; Team Falcons' directory-name-only mapping stays explicitly unlinked.
- Team/player counts are observed coverage, not official roster sizes or completeness claims.
- The data collector currently ingests OpenDota match-detail evidence. STRATZ and official tournament announcements are not represented as active roster-evidence providers by this module.
- A public snapshot contains only aggregate identity coverage. The complete player registry is stored under the encrypted runtime artifact.

## Acceptance checks

Unit tests cover account-ID separation despite identical nicknames, alias history, team-change observation edges, direct vs inferred roles, exact team ID enrichment, missing identity, unlinked Top-10 coverage, deduplication, timestamp gaps, atomic gzip persistence and end-to-end generation from the series collector.

The registry does not alter model release gates, series identity selection, chronological feature construction or pre-series leakage controls.
