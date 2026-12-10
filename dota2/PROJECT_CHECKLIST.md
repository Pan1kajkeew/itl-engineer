# Dota2ty — master project checklist

**Version:** 1.0  
**Created:** 2026-12-08  
**Status:** recovery plan / acceptance checklist  
**Temporary control location:** `Pan1kajkeew/itl-engineer`, until the separately requested Dota2ty repository is created and verified.

This document is the project-level execution checklist. Existing issues #31 and #44–#55 remain the implementation backlog; this file does not replace them. Every implementation item must be linked to an issue/PR and supported by test or runtime evidence before it is marked complete.

## 0. Governance and repository boundary

- [ ] Create a dedicated repository for Dota2ty and verify owner, visibility, default branch, permissions and CI access.
- [ ] Record the source repository's current HEAD and create a recoverable baseline before migration.
- [ ] Build an allowlist of files that belong to the current Dota2ty runtime: collectors, provider adapters, schemas, models, API, dashboard, Telegram, config templates, tests, workflows, deployment and required documentation.
- [ ] Exclude unrelated ITL Engineer application code, experiments, demos, games and archives.
- [ ] Preserve the user's age rule: do not modify or migrate files last changed before 2026-10-08; uncertain ownership/date means leave untouched and report.
- [ ] Do not migrate secrets, tokens, private Telegram data, local databases, caches or ephemeral artifacts.
- [ ] Verify imports, runtime entry points, dependency closure, workflow paths and deployment paths in the target repository.
- [ ] Run compile, unit, contract, integration and container checks in the target repository.
- [ ] Publish a migration manifest with source path, source SHA, target path, last-change date, decision and reason.
- [ ] Only after validation, designate the new repository as the sole working source of truth. Keep the old repository unchanged as the archive.
- [ ] Keep one authoritative roadmap, one release ledger and one architecture decision record. No parallel implementation branches for dependent work without an integration plan.

**Acceptance:** the new repository is reproducible from a clean checkout, contains only approved current Dota2ty files, passes the agreed checks, and is explicitly named as the only active source of truth.

## 1. Canonical architecture and data contract

- [ ] Define one canonical data model and versioned contracts for teams, organizations, players, aliases, roster observations, confirmed transfers, roles, tournaments, patches, fixtures, series, maps, drafts, game events, player statistics, forecasts, decisions and data quality.
- [ ] Use provider-specific IDs with explicit crosswalks; never assume IDs from different providers are interchangeable.
- [ ] Give every observation its source, source ID, observed-at time, event time (when known), fetched-at time, validity interval, confidence/provenance and freshness status.
- [ ] Preserve null/unknown values; do not infer missing IDs, dates, roles, MMR, map numbers or events without explicit provenance.
- [ ] Version schemas and provide backward-compatible migrations.
- [ ] Separate raw ingestion, normalized entities, derived features, training datasets, model artifacts and user-facing snapshots.
- [ ] Evaluate Firecrawl Alexandria as a historical discovery/ingestion adapter; record the exact provider, source URL/ID, retrieval time, rights/availability constraints, provenance and deduplication outcome. Do not treat scraped output as verified fact without source validation.
- [ ] Evaluate Airtable as an operational catalogue / workflow layer mapped to canonical IDs and versioned fields; do not create a second conflicting team/player/match database. If the integration is not proven end-to-end, mark it NOT_INTEGRATED with the exact blocker.
- [ ] Define a single application/service layer for all business decisions; clients must not reimplement analytics.
- [ ] Add contract tests proving the same entity and decision fields are used by API, dashboard, exports and Telegram.

**Acceptance:** one canonical ID and one definition for each shared concept; schema validation and contract tests run in CI.

## 2. Historical data and the protected ~250K baseline

- [ ] Locate the owner-confirmed pre-trained baseline described as approximately 250,000 observations/maps. Identify exact files, storage location, dataset version, model weights, feature schema, target definition, row counts, date range and chronological split boundaries.
- [ ] Calculate SHA-256 for every protected raw dataset and model artifact; store a read-only manifest and backup location before any processing.
- [ ] Reconcile the claimed ~250K baseline with the currently verified repository artifacts. Do not equate raw API rows, unique map records, accepted model observations and series samples.
- [ ] Current verified snapshot reference (2026-12-08 10:28 UTC): 253,599 raw OpenDota ProMatches rows in the historical calibration report; 230,155 unique map records; 201,168 accepted pooled map-model observations. These are distinct counts and are not proof that the owner's original ~250K asset has been located.
- [ ] Preserve the existing shared single-map model and its source lineage; never overwrite it with a new run before the baseline manifest and comparison are complete.
- [ ] Define history windows and update policy for all owner-selected Top-10 teams; prioritize Team Yandex and Team Liquid without excluding the remaining teams or corrupting global chronology.
- [ ] Maintain separate counts for raw rows, deduplicated maps, accepted map samples, completed series, map details, player observations, roster coverage and rejected rows.
- [ ] Implement durable backfill queues with pagination, checkpoints, retries, backoff, rate limits, deduplication and resumability.
- [ ] Record missing pages, provider caps, 429/5xx/network errors, incomplete responses and data gaps.
- [ ] Validate Firecrawl Alexandria and other candidate historical sources against the existing canonical dataset using exact IDs, source timestamps, duplicate/conflict rates and sample audits before backfill use.
- [ ] Validate any Airtable sync with a round-trip contract test for canonical IDs, field types, timestamps and quality flags; Airtable must not overwrite raw evidence or model artifacts.
- [ ] Reconcile provider identities using exact match/team/player identifiers and evidence; keep ambiguous links unresolved.
- [ ] Produce a coverage report by team, season, patch, tournament, map, series and source.

**Acceptance:** protected baseline is located or explicitly marked unavailable; all counts reconcile; a fresh run can resume without data loss; no fabricated rows or silent overwrites.

## 3. Top-10 team universe and schedule

- [ ] Freeze the owner-selected Top-10 source cohort and supplied IDs in a versioned registry.
- [ ] Keep the owner cohort, eight current runtime alias groups, dynamic OpenDota Top-150 directory and historical calibration cohort distinct until identity reconciliation proves a mapping.
- [ ] Resolve duplicate/missing source ranks without silently renumbering the original source ranking.
- [ ] Store team aliases, tags, organization changes and provider ID mappings with evidence and effective dates.
- [ ] Track upcoming, live, completed, postponed and cancelled fixtures; record BO format, tournament stage, source timestamp and timezone.
- [ ] Reconcile fixtures with at least two sources where possible; preserve uncertainty and change history.
- [ ] Never link a fixture/series to an OpenDota map using only nearby time and team names.
- [ ] Measure Top-150 completeness against requested count and explain provider-side limitations (the latest checked result returned 54 teams, not 150).

**Acceptance:** every team has a stable canonical entity and evidence-backed provider mappings; calendar records are deduplicated and auditable.

## 4. Player identity, transfers and roster history

- [ ] Create canonical player identities from exact stable provider account IDs.
- [ ] Keep nickname/alias history with first/last observed times and source evidence; do not merge on nickname similarity alone.
- [ ] Store match-scoped lineup observations with exact match ID, team ID, player slot, event time, source and capture time.
- [ ] Distinguish observed team appearances from official membership and officially confirmed transfers.
- [ ] Store official transfer events only with a source and effective date; keep inferred membership windows separate.
- [ ] Represent roster validity using evidence-backed `valid_from` / `valid_to`; unknown boundaries remain null.
- [ ] Track stand-ins, substitutions, temporary replacements and role changes by match/series.
- [ ] Build lineup continuity, teammate co-appearance and roster stability features using only information available before each prediction cutoff.
- [ ] Report identity conflicts, unresolved accounts, full five-player lineups and coverage by team and date.

**Acceptance:** historical roster for each training/prediction sample can be reconstructed as-of that date without future information or invented transfers.

## 5. Player ability, role and lane intelligence

- [ ] Separate exact numeric MMR from medal/rank tier; never convert rank tier to invented MMR.
- [ ] Store every MMR/rank observation with timestamp and source; distinguish current from historical.
- [ ] Represent positions 1–5, lane role and observed/inferred role as separate fields.
- [ ] Record direct role evidence separately from inferred lane/farm-order evidence.
- [ ] Build role history per player and detect role switches with timestamps and confidence.
- [ ] Measure player performance by role, hero, patch, lane matchup, team, opponent strength and time window.
- [ ] Include GPM, XPM, net worth, last hits, denies, hero damage, tower damage, kills/deaths/assists, wards, objective participation and other fields only when the source actually supplies them.
- [ ] Compare lane outcomes and farm distribution by position; define feature windows and denominators explicitly.
- [ ] Measure team resource allocation: farm priority, lane efficiency, net-worth share, timing of item progression and role-specific economy.
- [ ] Add sample-size and uncertainty flags so a small number of maps cannot dominate a player rating.

**Acceptance:** player/team features expose provenance, timestamps, role evidence and sample coverage; no missing metric is silently fabricated.

## 6. Draft, hero and patch intelligence

- [ ] Normalize picks/bans, order, side, tournament, match/series/map ID and exact patch version.
- [ ] Build player–hero, role–hero, team–hero and lane matchup histories using only pre-match observations.
- [ ] Calculate pick/ban rates, win rates, comfort, synergy, counters and matchup strength with sample-size controls.
- [ ] Track patch transitions and prevent pooling incompatible patches without an explicit adjustment.
- [ ] Distinguish draft contribution from baseline team strength.
- [ ] Run ablation and temporal holdout tests to prove whether draft features add predictive value.
- [ ] Keep unknown or partial drafts explicitly incomplete.

**Acceptance:** draft/hero features improve a held-out baseline or remain disabled; all features respect the prediction timestamp.

## 7. Pre-match map and series analysis

- [ ] Keep single-map and BO1/BO3/BO5 targets separate.
- [ ] Build pre-match map features from form, opponent strength, side, patch, team/player history and confirmed lineup.
- [ ] Build one observation per confirmed series for the series model; require exact series linkage and consistent result.
- [ ] Reconstruct both teams' five-player lineups as of the series start.
- [ ] Include roster continuity, player tenure, role fit, role switches and previous player form, with strict pre-series cutoffs.
- [ ] Use chronological train/calibration/holdout splits and walk-forward validation.
- [ ] Prevent target leakage from current-map outcomes, post-match statistics, future roster changes or data fetched after the cutoff.
- [ ] Show the factors, evidence, sample size, uncertainty, unknowns and reason codes behind each forecast.
- [ ] Return WAIT / INSUFFICIENT_DATA when fixture, roster, sample or freshness gates fail.

**Acceptance:** map and series models are independently validated, reproducible and never presented as the same prediction.

## 8. In-match / live data and event intelligence

- [ ] Normalize game clock, score, team/player state, net worth, XP, gold lead, buildings, towers, barracks, kills, pauses and buybacks with event/source timestamps.
- [ ] Distinguish Roshan kill, Aegis pickup, Aegis expiration and other objective events; do not infer unavailable events.
- [ ] Collect item purchases and purchase times per exact player and match ID where supported.
- [ ] Track item timings relative to game state, role, hero and opponent; distinguish missing from not-yet-observed data.
- [ ] Store periodic snapshots and event streams separately; never backfill a missed live moment as if it were observed.
- [ ] Enforce strict live freshness and upstream-delay limits; fail closed to STALE/UNKNOWN.
- [ ] Keep a separate live-state model and calibration report; pre-match map calibration is not a live model.
- [ ] Validate state transitions, duplicate events, late events, pauses, reconnects and feed outages.
- [ ] Show lead changes and key timing/economy signals with provenance and uncertainty.

**Acceptance:** a live screen is based on a confirmed map ID and fresh source data; stale, incomplete or unlinked states cannot produce a live prediction.

## 9. Model training, evaluation and probability calibration

- [ ] Maintain separate model artifacts and release gates for map, series, draft contribution and live-state tasks.
- [ ] Define each target, prediction cutoff, cohort and evaluation unit before training.
- [ ] Use leakage-safe chronological splits and walk-forward validation; never random-split time-dependent matches.
- [ ] Evaluate Brier score, log loss, ECE/reliability diagrams, calibration slope/intercept, discrimination and confidence intervals.
- [ ] Report accuracy only alongside class balance, coverage, calibration and a baseline comparison.
- [ ] Segment diagnostics by team, opponent strength, patch, role/roster continuity, tournament and prediction horizon.
- [ ] Compare against simple baselines and prior model versions; retain model cards, data manifests and reproducible training commands.
- [ ] Set minimum sample thresholds before training; existing series-model gate is at least 1,500 usable series, 225 calibration series, 225 holdout series, at least 50 recent holdout series and required calibration limits unless a documented, evidence-backed change is approved.
- [ ] Do not chase 100% confidence or optimize only for headline accuracy. Target calibrated probabilities that match observed frequencies and remain stable on unseen future matches.
- [ ] Suppress numeric probabilities if the relevant task-specific gates fail; show NOT_CALIBRATED / WAIT instead.
- [ ] Monitor drift and recalibrate only with time-safe, versioned data.

**Acceptance:** each numeric forecast is backed by a task-specific calibration report, sufficient recent holdout and reproducible model version. No model is marketed as near-certain without evidence.

## 10. Unified API and decision service

- [ ] Build a dedicated Dota2ty API outside the ITL Engineer UI.
- [ ] Publish versioned OpenAPI contracts for teams, players, rosters, matches, series, maps, drafts, live events, forecasts, decisions and diagnostics.
- [ ] Use one shared application/decision service for API, dashboard, exports and Telegram.
- [ ] Return the same entity IDs, timestamps, model version, quality/freshness flags, evidence summary and reason codes to every client.
- [ ] Include health, readiness, source freshness, ingestion progress, model status and data-quality endpoints.
- [ ] Add authorization, rate limiting, structured errors, request IDs and audit logging.
- [ ] Add schema/contract/integration tests and verify client parity.

**Acceptance:** API, dashboard and Telegram return matching canonical decision fields from the same service; no client owns separate prediction logic.

## 11. Web dashboard and Telegram channel

- [ ] Deliver a standalone mobile-first web dashboard with Overview, Match Center, Live Center, Teams, Players, Drafts, Model Quality, Data Quality and Admin/Operations sections.
- [ ] Show latest successful sync, source age, completeness, model status and data-quality warnings visibly.
- [ ] Provide historical filters by team, tournament, patch, player, role, map and time period.
- [ ] Provide player/roster timelines, lane/economy comparisons, draft explorer and item timing views.
- [ ] Keep Telegram an independent bot with its own commands, subscriptions, delivery log and retry/error handling.
- [ ] Allow explicit dashboard-to-Telegram sharing of selected match/team/player/report data; do not duplicate the whole dashboard inside Telegram.
- [ ] Add mobile and desktop usability, accessibility, empty/loading/error states and end-to-end tests.
- [ ] Ensure Telegram notifications link back to the exact dashboard entity/snapshot.

**Acceptance:** website and bot are separate user channels over the same API and data/decision core; key decisions and quality flags match.

## 12. Runtime, orchestration and observability

- [ ] Choose exactly one active Telegram getUpdates poller at a time; verify the actual production owner.
- [ ] Verify Render deployment, worker heartbeat, persistent disk, environment variables and restart recovery directly.
- [ ] Verify GitHub Actions scheduled runs by event type and timestamps; push/manual/PR runs do not count as cron evidence.
- [ ] Make runtime ownership mutually exclusive across GitHub Actions and Render; document safe handover/rollback.
- [ ] Persist ingestion checkpoints, Telegram offsets and worker state durably and atomically.
- [ ] Add locks/leases suitable for the actual deployment topology; a local file lock is not a cross-host distributed lock.
- [ ] Add structured logs, metrics, error alerts, missed-cycle diagnostics and source-level freshness.
- [ ] Prove recovery after process/container/runner restart and avoid duplicate processing or lost updates.
- [ ] Add runbooks for deploy, rollback, restore, backfill pause/resume and incident response.

**Acceptance:** monitored production runtime, one poller, durable state, documented recovery and repeated successful scheduled cycles are demonstrated with runtime evidence.

## 13. Security, privacy and data preservation

- [ ] Keep secrets outside Git; rotate only through an approved operational process.
- [ ] Do not expose private chat IDs, phone numbers, access records or tokens in public branches, logs, artifacts or dashboard responses.
- [ ] Restrict public bridge branches to non-sensitive data; review whether roster/player data or user content is appropriate for a public repository.
- [ ] Keep retention, backup, restore and deletion policies for raw/derived data.
- [ ] Preserve original raw source records and artifact hashes; derived tables must be reproducible.
- [ ] Do not delete files based only on names; verify imports, workflows, runtime references, Git history and age policy first.
- [ ] Keep bookmaker odds, lines and market-implied probabilities out of ingestion, features, training, calibration and reporting.

**Acceptance:** secrets scan and access review pass; protected assets are recoverable; no prohibited market data is present.

## 14. Release gates and final go-live checklist

- [ ] Dedicated repository is the confirmed single source of truth.
- [ ] Historical baseline manifest and hashes are complete.
- [ ] Owner Top-10 identities and provider crosswalk are verified or ambiguity is explicitly visible.
- [ ] Backfill progress is measurable and resumable.
- [ ] Player identity, roster, transfer, role and MMR provenance are auditable.
- [ ] Map, series, draft and live models are separate and only enabled when their own gates pass.
- [ ] API contract tests prove parity across dashboard and Telegram.
- [ ] Dashboard critical journeys pass desktop/mobile tests.
- [ ] Telegram single-poller and restart recovery are proven in production.
- [ ] Scheduled collector cadence is proven by multiple consecutive real schedule runs and fresh snapshots.
- [ ] Alerts, backup/restore and runbooks are tested.
- [ ] Final audit documents completed items, unresolved blockers, limitations and evidence links.

## Current baseline — verified 2026-12-08

The latest available inbox snapshot was captured at **2026-12-08 10:28:00 UTC** (snapshot `24995612-9dc0-47da-8d3f-0b19b4626768`). At the time this checklist was prepared, it was already stale.

| Metric | Verified value | Interpretation |
|---|---:|---|
| Raw ProMatches rows in historical calibration | 253,599 | Raw source rows, not accepted model rows |
| Unique map records | 230,155 | Deduplicated maps |
| Accepted pooled map-model observations | 201,168 | Shared single-map model |
| OpenDota Teams returned | 54 | Below requested 150 |
| Completed series in 1,095-day window | 24,042 | Candidate series |
| Map details available in window | 58,684 | Potential detail backlog |
| All map details collected | 49 | As of this snapshot |
| First-map details collected | 20 | Roster-linkage bottleneck |
| Series waiting for details | 24,022 | Backfill backlog |
| Usable series samples | 6 | Too few to enable series probabilities |
| Owner Top-10 map details collected | 34 | 3,343 still waiting |
| Live games in snapshot | 0 | No active live map to evaluate |

**Do not conflate** the owner's protected ~250K pre-trained baseline with the 253,599 raw rows, 230,155 deduplicated maps or 201,168 accepted observations in the separately verified pooled map-model run. The original owner-described artifact has not yet been located by a reproducible repository manifest.

## Execution order

1. **P0 — repository governance and operational continuity:** repository boundary, #44 scheduler evidence, #45 single-poller/runtime proof.
2. **P0 — canonical API/data contract:** #46.
3. **P1 — historical backfill and identity/roster foundations:** #47–#49.
4. **P2 — independent map/series/draft/live models and calibration:** #50–#52.
5. **P3 — dashboard, Telegram parity and observability/reporting:** #53–#55.
6. **Go-live:** only after every relevant acceptance gate above has evidence.

Do not open overlapping implementation work for dependent phases. Resolve existing review findings, merge in dependency order, rebase dependent branches onto the latest accepted main, and rerun full CI after each integration.
