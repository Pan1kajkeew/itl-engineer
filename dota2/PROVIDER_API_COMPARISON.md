# Dota2ty — Provider API quality and quota comparison

Research date: 2026-12-10
Scope: current `main` provider adapters and documented upstream API capabilities.
This is a technical comparison, not a claim that external quotas have been tested with the project's credentials.

## Executive decision

Do not replace OpenDota. Keep it as the primary free professional-match/history source, but fix request efficiency and add an explicit quota budget. Add STRATZ as an optional second enrichment provider for hero synergy/counters and replay-derived fields after a live token/quota probe. Keep PandaScore for fixtures; its richer live WebSocket and historical products are plan-gated and therefore not a free replacement.

## Current Dota2ty provider implementation

### OpenDota — `dota2/providers/opendota.py`

Current calls:
- `GET /proMatches` — newest professional match page (up to 100 rows).
- `GET /live` — live matches.
- `GET /teams` — cached by `team_universe.py` for 12 hours.
- `GET /matches/{match_id}` — detailed post-match records including player stats and purchase logs.

Implementation strengths:
- Optional `OPENDOTA_API_KEY` environment variable.
- Bounded retry/backoff for 429 and 5xx on list endpoints.
- Reads `X-Rate-Limit-Remaining` and `Retry-After` metadata.
- Team directory is cached for 12 hours.

Observed inefficiencies / risks:
- `SnapshotCollector.build()` calls `fetch_recent_target_details(history, detail_limit)` on each collector cycle, default limit 8. That helper selects recent maps again; it does not receive a persistent "already fetched details" exclusion set. The same match details can therefore be requested repeatedly across snapshots.
- The independent series backfill can fetch up to 4 additional match details per cycle (`SERIES_DETAIL_BUDGET_PER_CYCLE=4`), although its own observation state and retry backoff make that queue more restart-safe.
- At a nominal 5-minute cadence (288 cycles/day), the configured upper bound is up to 12 detail requests + 2 base requests per cycle = 4,032 OpenDota calls/day, or about 120,960 per 30 days, before retries and the twice-daily team refresh. This is a conservative configured upper-bound, not measured usage; actual Actions cadence and queue depth may be lower.
- Current public OpenDota API documentation advertises 50,000 free calls/month and 60 requests/minute. On that published free allowance, the nominal configured ceiling is not sustainable. The 60/minute limit is not the main issue; monthly quota and repeated detail fetches are.
- Current generic HTTP client records rate-limit remaining but there is no centralized monthly budget guard, no per-endpoint budget allocation, and no global circuit breaker that stops low-priority detail requests before the allowance is exhausted.

Recommended action:
1. Make match-detail ingestion idempotent: persist successful match IDs and skip already parsed records.
2. Persist failed attempts with Retry-After/backoff; do not hammer a repeated 429.
3. Allocate calls by priority: first-map series lineups for owner Top-10/focus teams; then missing details; then low-priority rotating coverage.
4. Reserve a fixed safety budget for `/proMatches` and `/live`; pause optional details when remaining quota is low.
5. Expose per-endpoint call counts, remaining quota, 429s, retry delay and coverage in `source_health` / API / Dashboard.
6. Only after deduplication, test whether an OpenDota API key changes the actual account quota. Do not assume a key automatically provides unlimited calls.

## PandaScore — `dota2/providers/pandascore.py` and `dota2/schedule.py`

Current Dota2ty usage:
- `GET /dota2/matches/upcoming`
- `GET /dota2/matches/running`
- Token required; one page per endpoint by default.
- Both endpoints are requested on every collector cycle; no local TTL/incident-delta synchronization is implemented in this adapter.
- The adapter records `X-Rate-Limit-Remaining`, but does not implement a rate-aware schedule or retry policy.

Documented product tiers:
- Free Fixtures plan: schedules/results/context; the plan is free.
- Historical plan: Dota 2 match/game details, player and team post-game stats.
- Basic Live / Pro Live: live frames over WebSockets; Pro Live adds events and selected extra frame fields.
- Dota 2 post-game frames are listed as Historical Pro only.
- REST quota documented: 1,000 requests/hour for Schedules, Results & Context; 10,000/hour for Historical & Post-Match and Real-time plans.
- WebSocket frames are emitted every 2 seconds; events are emitted as they happen. Connections are synchronized with public live streams, not advertised as ahead-of-stream low-latency data. Maximum 3 simultaneous connections per match per endpoint.

Assessment:
- PandaScore is a useful fixture/series-format/roster/schedule cross-check.
- Its live WebSocket feed would be technically richer than the current OpenDota `/live` polling for supported tournaments, but it is a paid-plan dependency and coverage is tournament-dependent.
- Do not silently depend on Historical or Live endpoints while the project requirement is zero paid services.

Recommended action:
1. Keep the free fixtures integration, but use `/incidents` / `/additions` / `/changes` where supported to avoid downloading both full pages every cycle.
2. Add a persisted TTL fallback and record source modification timestamps.
3. Keep the PandaScore match/series IDs distinct from OpenDota match IDs; link only via verified team/time/series evidence.
4. Design an optional adapter interface for paid live frames, but leave it disabled unless the owner explicitly approves a paid plan.

## STRATZ — optional enrichment candidate

Documented capability:
- GraphQL API rather than REST-first access.
- STRATZ states it uses the SkadiStats Clarity replay parser plus its own parsers/analytics.
- It exposes general match data and custom analytical data; the ecosystem includes hero matchup/synergy and player/hero statistics used by draft tools.
- The STRATZ API is advertised as free on its official site, but exact current token quotas and plan conditions must be verified against a newly issued token/account page. The frequently quoted 2020 GitHub rate-limit issue (Default: 2,000/hour and 10,000/day; Individual: 4,000/hour and 20,000/day) is historical and must not be treated as a current SLA.

Potential value over current Dota2ty:
- Better draft feature coverage: hero-vs-hero matchup, synergy, bracket/patch context.
- Another replay-derived data pipeline to enrich item/event/player features.
- GraphQL allows requesting only the required fields, reducing payload size.

Risks:
- External quota and access terms may change.
- Public documentation does not establish a guaranteed freshness SLA for every pro match.
- STRATZ and OpenDota can share upstream replay/game data; they are not automatically statistically independent confirmations.
- Identity/patch/time semantics must be reconciled before merging.
- API license/terms govern data use; do not scrape the website or reverse-engineer private endpoints.

Recommended action:
1. Build a read-only optional STRATZ GraphQL adapter after confirming current token issuance, limits, terms and Dota 2 pro coverage.
2. Run a 7-day shadow comparison on a small, fixed sample of known professional matches and hero pairs.
3. Compare field coverage, freshness, match-ID join rate, null rate, patch agreement, request cost and response errors against OpenDota.
4. Keep STRATZ fields under their own source namespace and provenance; do not overwrite OpenDota canonical facts.
5. Promote only fields with measurable coverage/quality advantage and passing identity reconciliation.

## OpenDota parser — self-hosted replay option

[odota/parser](https://github.com/odota/parser) is an MIT-licensed Java replay parser exposing a simple HTTP service: POST a `.dem` file and receive line-delimited JSON events. The OpenDota core stack itself uses a Clarity-based Java parser and a larger Node/Postgres/Redis/ClickHouse microservice architecture.

Potential quality gain:
- Control over parsing and derived features, including item timing, player events and replay-level telemetry, rather than relying only on provider response fields.

Costs / constraints:
- A parser does not magically provide replay files or replay salts. Replay acquisition, retention, patch compatibility, storage and compute remain separate problems.
- The full OpenDota platform stack is not appropriate for this free, GitHub Actions-owned runtime.
- Keep a self-hosted parser as an offline, opt-in lane, not part of the five-minute collector.

Recommended action:
- Prototype the standalone MIT parser in a separate container/command with a small legally/operationally available replay corpus. Verify parser build compatibility and field parity before adopting.

## Draft Helper — useful logic, not a production pro-match data source

[jlieuw/dota2-draft-helper](https://github.com/jlieuw/dota2-draft-helper) is MIT-licensed and combines Valve GSI, OpenDota and optional STRATZ. It caches hero/matchup data in SQLite and refreshes it daily. It ranks hero suggestions by baseline win rate, ally synergy and enemy counter, with role and rank-bracket filters.

Important limitation:
- Its live GSI board is for the local Dota client and documented supported modes. It does not automatically observe professional tournament drafts from a remote broadcast. For Dota2ty, use verified OpenDota/STRATZ pro-match draft records; treat GSI only as a separate optional local test harness.

Adopt the explainable scoring decomposition and cache/versioning patterns, not its local GSI ingestion assumptions or arbitrary weights as validated model coefficients.

## API comparison matrix

| Provider | Best data | Freshness / transport | Free access | Dota2ty decision |
|---|---|---|---|---|
| OpenDota | Pro match history, live feed, parsed match details, purchase logs | REST polling; replay-parsed data | Published free quota 50k/month, 60/min | Keep primary; optimize and budget requests |
| STRATZ | Match/replay analytics, hero matchup/synergy, player/hero context | GraphQL; provider-parsed data | Advertised free; current token limits require verification | Add optional shadow enrichment |
| PandaScore | Fixtures, series structure; richer live frames/events | REST + WebSockets; frames every 2s where enabled | Fixtures free; Historical/Live paid | Keep fixtures; paid live disabled |
| Self-hosted OpenDota parser | Raw replay event telemetry | Upload .dem to parser service | Software MIT; compute/replay access not free by default | Offline prototype only |
| Draft Helper | Draft recommendation method and local GSI | Local GSI + daily cached APIs | MIT; data access has provider limits | Borrow method; do not use as pro-match feed |

## Required shadow-test scorecard before switching or merging data

For each provider and field:
- coverage: % of target Top-10/Top-150 matches with the field;
- freshness: median / p95 source age and publication delay;
- joinability: exact match-ID join rate, verified series join rate;
- completeness: null rate and player identity coverage;
- consistency: agreement on team IDs, roster, patch, result and timestamps;
- reliability: HTTP errors, 429s, timeout rate and retry success;
- quota efficiency: calls per new usable match / per new usable feature;
- model impact: out-of-time Brier/log loss/calibration change, not in-sample accuracy.

No external source is considered "better" based only on its website claims or larger feature list. It must win on this scorecard on a shared, time-aligned professional-match sample.

## Sources

- OpenDota API reference: https://opendota.apidocumentation.com/ (50,000 free calls/month; 60 requests/minute as documented at research time).
- OpenDota parser: https://github.com/odota/parser (MIT).
- OpenDota core: https://github.com/odota/core (MIT; platform architecture).
- STRATZ official site/API overview: https://stratz.com/ (GraphQL, Clarity replay parsing, analytics).
- STRATZ historical rate-limit discussion: https://github.com/STRATZ-eSports/knowledge-base/issues/15 (2020 figures only; not a current guarantee).
- PandaScore overview: https://developers.pandascore.co/docs/introduction
- PandaScore plan/endpoint matrix: https://developers.pandascore.co/docs/plan-reference
- PandaScore REST rate limits: https://developers.pandascore.co/docs/rate-and-connections-limits
- PandaScore WebSockets: https://developers.pandascore.co/docs/websockets-overview
- Draft Helper: https://github.com/jlieuw/dota2-draft-helper (MIT).
