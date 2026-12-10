# Dota2ty — Open-source feature adoption plan

Research date: 2026-12-10
Target: `dota2/` only. Production `main` is unchanged.

## Executive decision

Do not import another project's full stack. Dota2ty already has its own single-owner GitHub Actions collector, encrypted SQLite runtime state, static JSON API, Dashboard, Telegram delivery, historical map calibration and live evidence gates. Replacing those with a second database, scheduler, web server or poller would create competing sources of truth.

Adopt the *capabilities and validation patterns* below as isolated modules that consume the existing canonical snapshot and store.

## Repositories reviewed

1. [YASP](https://github.com/ahockersten/yasp) — replay-derived item purchase times, pick order, ward placement, lane heatmaps, teamfight summaries, objective timelines, gold/XP and player event statistics. Its legacy Node/Java/Mongo/Redis architecture is not a fit to transplant.
2. [Dota 2 Draft Helper](https://github.com/jlieuw/dota2-draft-helper) — live pick/ban board, role-aware hero recommendations, ally synergy and enemy counter scores, rank-bracket filters, Valve GSI/OpenDota/STRATZ integration.
3. [serg-gg/dota-analytics](https://github.com/serg-gg/dota-analytics) — compact SQLite analytics, factorized forecast, player form and a forecast → import completed match → factor-level post-match review loop. Its repository currently has no license file, so do not copy source code.
4. [Time-Slice Win-Probability](https://github.com/andriipletinka/dota2-time-slice-win-probability-prediction) — replay snapshots transformed into time slices and a Transformer/MLP model for time-dependent win probability. This is a research direction, not a production-ready model to copy.
5. [AYUANSTUDIO replay analysis](https://github.com/AYUANSTUDIO/dota2-replay-analysis) — causal review, economy drivers, draft/laning reconstruction, attribution and counterfactual questions. Treat as a methodology reference; inspect license before any code reuse.
6. [Dota Engineer](https://github.com/juandtap/dotaengineer) — replay ingestion, idempotent parsing, player telemetry time series, Parquet/DuckDB analytics and spatial economy/movement analysis.

## Existing Dota2ty capabilities — do not duplicate

- GitHub Actions is the sole collector/scheduler/Telegram update owner.
- SQLite and encrypted runtime checkpoints preserve operational state.
- OpenDota supplies pro matches, live evidence, match details and purchase logs; PandaScore is used for fixtures only.
- Static API v1 and Dashboard are derived from one canonical snapshot.
- Map pre-match calibration and forecast audit exist; series and live numeric probabilities remain separately gated.
- Live rule engine checks source freshness, aligned net-worth/kills and repeated observations. It is not a calibrated live probability model.
- Draft fields are present in live snapshots, but that alone does not establish a validated draft model.
- No bookmaker data, odds, implied probabilities, EV or CLV may be introduced.

## Recommended adoptions (ordered)

### P1 — Draft Intelligence (highest immediate product value)

Build a deterministic, explainable draft-analysis module using the existing canonical match/player/hero history. For each draft snapshot:
- normalize picks/bans and team/player/hero identity;
- estimate hero baseline by current patch and side;
- estimate player comfort with shrinkage and minimum sample gates;
- estimate ally synergy and opponent counter effects with sample sizes and uncertainty;
- support role/position hypotheses only when evidence supports them;
- expose per-factor contribution, source timestamp, sample size and missing-data reasons;
- emit recommendations only as descriptive rankings until a dedicated chronological validation proves predictive value.

Do not require Valve GSI for the first iteration: process confirmed draft states already present in OpenDota snapshots. Add GSI only as an optional future adapter if a lawful, stable source is available.

Suggested module boundary: `dota2/draft_intelligence.py`; tests under `dota2/tests/`; add versioned fields to the canonical snapshot and static API only after parity tests.

### P2 — Post-match Evidence Review

Extend the existing forecast-audit loop into a structured post-match review:
- link a pre-match forecast to the exact completed map/series using stable IDs;
- compare predicted direction with actual result and preserve the original forecast unchanged;
- decompose the forecast into form/Elo/roster/draft/patch/tournament evidence;
- distinguish observed facts from inferred causes;
- report what evidence was missing or stale at prediction time;
- run counterfactual *diagnostics* ("would the conclusion change without this factor?") without presenting them as causal proof;
- accumulate model-error cohorts by patch, team, opponent, role and sample size.

Do not let post-match fields leak back into pre-match training features. Use existing SQLite/store and API contracts; no second DB.

### P3 — Replay telemetry (opt-in deep-analysis lane)

Prototype replay parsing as a separate, optional offline worker:
- accept replay only when a valid replay URL/file and match ID are confirmed;
- use a maintained parser after checking its license, supported patch/build, and reproducibility;
- parse item purchase timestamps, objective events, teamfights, wards and player time-series;
- write immutable, versioned derived artifacts keyed by match ID + parser version + replay checksum;
- make ingestion idempotent and preserve raw source provenance;
- never block the five-minute collector on replay downloads/parsing.

Start with a small sample and compare parsed events against OpenDota match details. Only promote fields into the canonical store after parity/error tests. Do not introduce MongoDB, Redis, DuckDB or a separate scheduler into production by default.

### P4 — Live time-slice model (research only)

Build a dataset from verified, timestamped snapshots/replay slices, with strict chronological and match-grouped splits. Candidate features: gold/XP lead, kills, towers/objectives, draft/roster and elapsed time. Evaluate Brier, log loss, calibration slope/intercept and coverage by patch/minute/side. Keep the existing live decision gates closed until the model passes pre-registered acceptance thresholds on untouched holdout data. No numeric live probabilities or BET signals from an unvalidated model.

## Architecture constraints

- Keep all changes inside `dota2/` and its dedicated workflows; do not alter the ITL Engineer root app/build.
- One canonical schema and one production state owner.
- Reuse OpenDota/PandaScore adapters and current rate limits; do not add a paid dependency.
- Keep optional replay parsing outside the five-minute runtime.
- Version every new snapshot/API field; maintain Dashboard/API parity.
- Add deterministic unit tests, fixture-based integration tests, idempotency tests and temporal leakage tests.
- No source-code copying until each upstream repository's license and attribution obligations are verified. Prefer independent implementation from documented behavior.

## Acceptance sequence

1. Audit current draft and forecast-audit modules to avoid duplicating existing functionality.
2. Implement P1 draft evidence output with tests and no numeric prediction claim.
3. Implement P2 post-match review linked to immutable forecast snapshots.
4. Prototype P3 replay parser behind an opt-in command and fixture tests.
5. Research P4 only after timestamped live/replay training data is demonstrably sufficient.

## Explicit non-goals

- No second collector, scheduler, Telegram poller, database or API server.
- No bookmaker odds or market-derived features.
- No replacement or retraining over the protected owner-described ~250K baseline.
- No promotion of the pooled single-map calibration into a series or live model.
- No automatic claim that a hero recommendation or replay-derived correlation proves causation.
