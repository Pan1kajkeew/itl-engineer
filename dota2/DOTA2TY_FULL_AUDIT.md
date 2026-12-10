# Dota2ty — Full Audit (working baseline)

**Audit date:** 2026-12-10  
**Repository:** `Pan1kajkeew/itl-engineer`  
**Scope:** `dota2/`, dedicated GitHub Actions workflows, static API/Dashboard publication, and production evidence exposed by GitHub Actions.  
**Audited production base:** `main` at `7d56063ca1ac4f74eb7699c758f8c892cc43e118`.  
**Status:** WORKING AUDIT — not a final acceptance report.

> This report separates repository/code evidence from production runtime evidence. A passing CI run does not prove a deployed service is active. No merge to `main` was performed as part of this audit.

## 1. Executive summary

Dota2ty is present as a substantial Python subsystem inside the existing ITL Engineer repository. It already has a single GitHub Actions collector chain, SQLite-backed runtime state, encrypted Actions artifacts, a static versioned read-only JSON API, a Dashboard source tree, Telegram command/delivery code, historical map calibration, series-history collection, and explicit model/data-quality gates.

The immediate risks are not absence of a codebase. They are:
1. OpenDota availability and request-budget control.
2. Avoiding repeated match-detail requests across five-minute cycles.
3. Proving the long-running fallback chain and native schedule independently.
4. Enforcing the single Telegram `getUpdates` owner across legacy entrypoints.
5. Completing public Dashboard deployment and end-user Telegram delivery acceptance.
6. Building enough timestamped, roster-confirmed BO3/BO5 examples to validate a separate series model.

## 2. GitHub and repository state

| Check | Evidence | Status |
|---|---|---|
| Repository access | Repository metadata read; connected account has admin/maintain/push permissions | PASS |
| Default branch | `main` | PASS |
| Audited main HEAD | `7d56063ca1ac4f74eb7699c758f8c892cc43e118` | PASS |
| Recent history | Latest 50 commit references queried | PASS |
| Research branch | `research/dota2ty-open-source-adoptions-20261210` exists | PASS |
| PR #102 | OPEN / DRAFT; documentation-only; base main SHA matches audited HEAD | PASS |
| Main modifications | None made by this audit | PASS |
| Working code PR #103 | Open Draft; persistent OpenDota detail deduplication | IMPLEMENTED / CI VERIFIED |
| Working code PR #104 | Open Draft; standalone Telegram poller ownership guard | IMPLEMENTED / CI VERIFIED |

PR #102 contains the open-source adoption and provider comparison research. It is not a production code fix and has not been merged.

## 3. Dota2ty tree inventory

Recursive Git tree at the audited main commit: 87 entries.

- 42 non-test Python modules.
- 30 Python test files.
- 6 existing Markdown documents:
  - `ANALYSIS_PROMPT.md`
  - `MEDIA_REGISTRY.md`
  - `PROJECT_BASELINE.md`
  - `README.md`
  - `SCHEDULER_HEALTH.md`
  - `SERIES_MODEL.md`
- Existing subdirectories include `config/`, `output/`, `providers/`, and `tests/`.

The ten requested `DOTA2TY_*.md` control documents do not exist under those exact names on the audited main tree. The existing operational/model documents should be reconciled and reused rather than copied into duplicates. This working audit is the first new control document proposed for the suite.

## 4. Architecture actually present

The current runtime path is:

`OpenDota / PandaScore` → `providers` → `collector.py` → identity/reconciliation/quality/model modules → `Store (SQLite)` + runtime artifacts → canonical snapshot → static API v1 / Dashboard / Telegram delivery.

Important existing components:
- Provider adapters: OpenDota and PandaScore.
- Shared HTTP helper: `providers/http.py`.
- Canonical persistence: `store.py`.
- Collector: `collector.py`.
- Runtime/Actions orchestration: `github_runner.py`, scheduler chain/health/finalize/watchdog modules.
- Models: historical map calibration and separate series-model code.
- Live rules: live normalization, live engine and live worker modules.
- Static API generation: `static_api.py`.
- Telegram: `telegram_bot.py`, bridge delivery and access-control modules.

Production architecture recorded in issue #44 is intentionally free:
- GitHub Actions owns collection, scheduling and Telegram polling.
- SQLite state is restored/saved through encrypted Actions artifacts.
- A static read-only API is generated from a canonical snapshot.
- GitHub Pages serves the static Dashboard after owner enablement.
- No mandatory Render worker, dynamic API server, second database or second Telegram poller.

## 5. Production snapshot evidence

Latest inspected published snapshot:

- Snapshot ID: `584109fd-83c7-4ab2-be7b-41dbe5620a65`
- Captured: `2026-12-10T08:57:53.937852+00:00`
- Collector run: #420, run ID `48509619596`
- Trigger: `repository_dispatch / dota2-schedule-fallback`
- Scheduler status: `FRESH`
- Expected interval: 300 seconds
- Estimated missed intervals: 0

Recent fallback runs #417–#420 were observed at approximately five-minute spacing and completed successfully. This confirms recent fallback-chain operation, not a 24/7 SLA.

### Native schedule versus fallback

The workflow contains native cron `4-59/5 * * * *` and the self-chaining `repository_dispatch` fallback. Recent dispatch runs are the effective verified cadence. The most recent inspected native schedule run (#400, 2026-12-10 07:19 UTC) was cancelled; the last successful native schedule run found in the inspected history was #86 at 2026-12-09 04:16 UTC. Do not describe native cron as continuously healthy. Continue to report trigger type separately.

### Source status at snapshot time

| Source | Snapshot status | Evidence |
|---|---|---|
| OpenDota Teams | FRESH | Cached directory, 54 records |
| OpenDota ProMatches | UNKNOWN | HTTP 521, zero records in this cycle |
| OpenDota Live | UNKNOWN | HTTP 521, zero records in this cycle |
| OpenDota Match Details | NOT_REQUESTED in the main selector | ProMatches response was not complete; however, the series backfill separately attempted 4 detail requests and all 4 failed. The 521 response included a 120-second Retry-After value. The current source-health summary does not aggregate those series-backfill attempts, so this is an observability parity defect. |
| PandaScore Schedule | FRESH | Upcoming/running requests OK; 8 matches seen |

The HTTP 521 responses blocked fresh pro-match/live ingestion in this snapshot. This is an upstream availability incident; the correct system output is UNKNOWN, not synthetic or stale numeric data.

## 6. Models and data readiness

### Single-map model

- Status: CALIBRATED.
- History count: 201,182 maps.
- Train/calibration/test: 140,795 / 30,198 / 30,189.
- Scope: one shared global map model with Top-10 holdout diagnostics.
- The Top-10 diagnostics are not ten separately trained team models.

### Series model

- Status: COLLECTING_PLAYER_HISTORY.
- Usable series examples: 738.
- Train/calibration/test: 516 / 111 / 111.
- Completed explicitly linked series in 1,095-day window: 24,007.
- First-map details collected: 818.
- Series still waiting for first-map details: 23,189.
- Numeric series probabilities: disabled.
- Current blocker: insufficient completed series with confirmed rosters and pre-series player history.

The series model must remain separate from the pooled map calibrator. Do not enable numeric BO3/BO5 probabilities or live probabilities based on this sample alone.

### Top 10

The snapshot exposes ten owner-selected teams and holdout diagnostics. Their current diagnostic status is `SHARED_MODEL_DIAGNOSTIC_ONLY`. Team-level holdout counts differ. The system currently has 54 teams in its dynamic OpenDota directory; this is not equivalent to a fully validated Top-10 team-specific model suite.

## 7. Runtime state and SQLite

Merged PRs:
- #98: removed expensive `hashFiles('data/runtime-state.enc')` check for the large encrypted state; added explicit non-empty validation and required archive-member checks.
- #99: SQLite integrity checks across runtime checkpoints.
- #100: regression coverage for fallback to the previous valid checkpoint.
- #101: reduced checkpoint overhead and made restore replacement atomic.

The main workflow now validates the encrypted checkpoint with a shell `test -s` and uploads it after successful validation. The specific 120-second `hashFiles()` failure on the 145–146 MB encrypted state file was addressed.

Current Actions artifact metadata shows recent `dota2-runtime-state` artifacts around 193 MB each at the artifact-package level. This figure is not the raw encrypted file size. Continue to capture separate source archive bytes, encrypted bytes, upload duration, restore duration and member sizes. Do not delete historical baselines or reduce the checkpoint by destructive cleanup.

Production cross-runner acceptance still requires consecutive real runs that prove the same database history, detail deduplication, fixtures, latest snapshot and Telegram offsets survive restore. The code contains SQLite `integrity_check` on restore, but this audit does not claim that every possible failure/restore path has been exercised in production.

## 8. API and Dashboard

Issue #46 is closed. It records a versioned static read-only API generated from the canonical snapshot, with:
- `health.json`
- `freshness.json`
- `snapshot.json`
- `teams.json`
- `players.json`
- `rosters.json`
- `series.json`
- `matches.json`
- `decisions.json`
- `quality.json`
- `openapi.json`

The API is intentionally static/read-only; it is not a dynamic write API or mandatory server process.

Issue #44 remains open for public GitHub Pages enablement/deployment, public Dashboard smoke acceptance, and a successful owner-chat Telegram delivery check. The Dashboard source exists, but public deployment and end-user delivery are NOT VERIFIED in this audit.

## 9. Telegram single-owner risk

The production workflow explicitly sets `TELEGRAM_UPDATES_MODE=github-actions`, and GitHub Actions is the documented production owner.

The legacy `telegram_bot.run_bot()` entrypoint still calls `deleteWebhook` and starts `getUpdates` polling without enforcing that ownership mode. Legacy systemd/Docker entrypoints therefore present a code-level second-poller risk if started concurrently. This audit has not established that a legacy host process is currently running.

Draft PR #104 adds a fail-closed guard requiring explicit `TELEGRAM_UPDATES_MODE=standalone` before the legacy process can call Telegram polling APIs. It does not change secrets or the production GitHub Actions owner.

A delivered message to the owner's chat is still not evidenced. API connectivity and a successful `getUpdates` request are not equivalent to successful message delivery.

## 10. OpenDota request efficiency

At audited main, `SnapshotCollector.build()` selects recent target details on every cycle. The selector did not receive a persistent set of successfully enriched match IDs. The series model has its own persisted observation/retry state, but that does not prevent the main detail selector from selecting the same recent IDs again.

Draft PR #103 adds:
- A SQLite table for successful detail IDs and failed-attempt backoff.
- Exact requested/returned match-ID validation.
- Exclusion of successful IDs from later selection.
- Retry-after state for failed requests.
- A shared exclusion helper that also reads successful IDs and active backoff from the series-model observation archive, preventing the main selector and series backfill from independently re-fetching the same map.
- Regression tests for rotation, persistence, duplicate success, backoff expiry and shared series/main-selector state.

The first PR #103 version passed CI runs #915 and #916 (281 tests, compile, Dashboard JavaScript validation and Docker build). The shared-series-state and HTTP 521 retry additions subsequently passed CI runs #934 and #935: 283 unit tests, Python compilation, Dashboard JavaScript validation and Docker build. PR remains unmerged; production effect is not yet verified.

### Additional telemetry gap

The inspected snapshot reported `OpenDotaMatchDetails.status=NOT_REQUESTED` in the main collector health block while the series model reported four direct detail fetches and four errors in the same cycle. The main source-health contract currently reflects only the main selector, not the independent series backfill. Aggregate both paths before using this field as the provider-wide detail status.

### Remaining quota gap

There is no complete centralized OpenDota provider/endpoint monthly quota manager in audited main. Existing bounded per-cycle detail budgets and response metadata do not provide actual monthly usage accounting or a global budget guard.

Separate these values in future reporting:
1. Configured/theoretical upper bound.
2. Actual observed requests from persisted ledger/logs.
3. Provider-published quota.
4. Unknown/account-specific quota.

Do not infer a higher quota from the presence of an API key. Implement the central budget manager only against verified provider terms and preserve a critical reserve for ProMatches/Live.

## 11. Issue and PR state

Relevant open issues:
- #95 — full end-to-end audit.
- #96 — runtime-state reliability and restore acceptance.
- #97 — legacy Telegram poller ownership guard.
- #44 — collector continuity, public Dashboard and Telegram acceptance.
- Other open issues cover series history, roster provenance, draft intelligence, live events, Dashboard and reporting.

Relevant PRs:
- #102 — open-source/provider research, documentation-only, Draft.
- #103 — OpenDota detail deduplication, Draft, CI passed.
- #104 — Telegram poller guard, Draft, CI passed.

No PR was merged by this audit.

## 12. Acceptance matrix

| Area | Status | Reason |
|---|---|---|
| Repository access / main SHA / PR #102 | VERIFIED | Direct GitHub metadata |
| Dota2ty tree inventory | VERIFIED | Recursive Git tree |
| Fallback collector recent cadence | VERIFIED (limited window) | Runs #417–#420 |
| Native cron continuity | NOT VERIFIED | Recent native schedule run cancelled |
| Runtime-state upload guard | IMPLEMENTED / MERGED | PR #98 |
| SQLite integrity validation | IMPLEMENTED / MERGED | PR #99 |
| Previous-checkpoint fallback tests | IMPLEMENTED / MERGED | PR #100 |
| Checkpoint overhead optimization | IMPLEMENTED / MERGED | PR #101 |
| Cross-runner production restore across multiple consecutive cycles | NOT VERIFIED | Requires production runtime evidence |
| OpenDota detail deduplication | IMPLEMENTED / CI VERIFIED | PR #103 open; latest head passed runs #934 and #935 (283 tests), including cross-selector dedup and HTTP 521 retry-after |
| Central monthly OpenDota quota manager | NOT IMPLEMENTED | No persistent global usage budget |
| Top-10 holdout diagnostics | VERIFIED | Snapshot evidence |
| Ten independent team models | NOT IMPLEMENTED | Shared global map model |
| Series model numeric probabilities | BLOCKED | Insufficient validated series sample |
| OpenDota current freshness | BLOCKED / UNKNOWN | HTTP 521 at inspected snapshot |
| Static API contract | VERIFIED (issue #46 evidence) | Ten data endpoints, shared snapshot |
| Public Pages deployment | NOT VERIFIED | Owner enablement / public smoke acceptance pending |
| Telegram production polling owner | VERIFIED in workflow configuration | GitHub Actions mode set |
| Legacy Telegram fail-closed guard | IMPLEMENTED / CI VERIFIED | PR #104 open |
| No concurrent legacy poller on external host | NOT VERIFIED | No host/process access |
| Owner-chat Telegram message delivery | NOT VERIFIED | No confirmed delivery receipt |
| Bookmaker inputs excluded | VERIFIED in snapshot/policy | Explicit disabled policy and model flag |

## 13. Prioritized next work

### P0
1. Merge-review PR #103 and PR #104 separately; do not merge without owner authorization.
2. Build centralized OpenDota request accounting and quota guard in existing SQLite.
3. Add/verify transient handling for HTTP 521 on list, live and detail endpoints; preserve Retry-After.
4. Prove runtime restore and deduplication across at least three consecutive production runner cycles.
5. Inspect actual workflow run cadence, cancellation and chain ownership over a longer window.
6. Confirm no second Telegram poller on any externally managed host; the current chat/GitHub integration cannot inspect host processes.
7. Complete the public Pages and owner-chat Telegram acceptance steps in #44.

### P1
1. Continue Top-10 series first-map detail backfill while preserving focus-team priority and temporal roster rules.
2. Run STRATZ shadow comparison only after token/quota/terms are confirmed.
3. Keep PandaScore fixtures-only unless a paid feature is separately approved.
4. Add draft intelligence as explainable descriptive analysis before any predictive claim.
5. Improve Dashboard data/source freshness visibility and API parity tests.

### P2
1. Prototype replay parsing offline and opt-in.
2. Evaluate time-slice live modeling only after timestamped training coverage is sufficient.

## 14. Audit limitations

This audit used GitHub repository metadata, Git trees/files, PR/Issue data, Actions runs/artifact metadata and the published snapshot. It did not have:
- SSH or shell access to an external host.
- Access to private runtime processes outside GitHub Actions.
- A direct Telegram owner-chat delivery receipt.
- A newly issued STRATZ credential or verified account quota.
- An independent live OpenDota availability probe beyond the actual collector response in the inspected snapshot.

Therefore these areas remain NOT VERIFIED rather than assumed healthy.
