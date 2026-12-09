## Postflight successor ownership check — 2026-12-09

The guard and the successor POST are separated in time by the collector cycle and the configured cadence wait. A different run can create a pending repository_dispatch after the initial guard has evaluated the current trigger but before the current run is ready to enqueue its successor.

To close that race, `queue_next_cycle()` now performs a second read-only workflow-runs lookup immediately before POST:
- If the newest recent dispatch is another `queued` or `in_progress` run, this job skips enqueueing.
- If another dispatch has recently completed successfully, this job assumes its successor was queued and skips enqueueing.
- If the latest dispatch is the current run itself, it is allowed to enqueue its successor.
- If the latest dispatch was cancelled/failed, a replacement successor is allowed.
- If the lookup fails, the step fails closed without posting a potentially duplicate dispatch; the native schedule remains the recovery path.
- A recent unknown dispatch state also fails closed.

This is the final idempotency check before dispatch and complements the status-aware guard. It does not change the five-minute cadence, source request budgets, Telegram owner or model acceptance gates.

## Status-aware successor ownership — 2026-12-09

A post-migration concurrency edge was identified during the P1-1 merge handoff. A normal main-branch push could observe a recent queued/in-progress `repository_dispatch`, decide to relay the chain, and enqueue another successor of its own. GitHub Actions concurrency retains only one pending run in a group; a second dispatch could replace/cancel the already queued successor and add an interval of delay.

The guard now reads the latest workflow-run `status` and `conclusion` in addition to `created_at`:

- `queued` / `in_progress`: that dispatch already owns the next cycle. Push, schedule or manual events do not collect and do not enqueue another successor.
- `completed + success`: the completed chain cycle is expected to have queued its successor before exiting. External triggers do not duplicate it.
- `completed + failure/cancelled`: no successful active owner is guaranteed; a main push, schedule or manual trigger reseeds the collector and the chain.
- missing/unknown status inside the active window: fail closed and do not replace a potentially pending owner. Native schedule can recover after the active window if no successor appears.

This is a no-duplicate-successor rule, not a new polling process. The existing concurrency group remains the final no-overlap safeguard. Unit tests cover queued, in-progress, completed-success, cancelled/failure and unknown states. Production cadence acceptance still requires observing post-merge workflow events and exact snapshot timestamps; code/CI success alone is not cadence evidence.

# Production acceptance update — 2026-12-09 20:49 UTC

> This section supersedes the older Render deployment and billing conclusions later in this file. The historical notes below are retained as an audit trail, not as the current production setup.

## Current production topology

The accepted free production design is:

`GitHub Actions collector (single owner)` → `encrypted Actions runtime-state artifact` → `canonical latest snapshot` + `versioned read-only JSON API` on `chatgpt-bridge-inbox` → `GitHub Pages static Dashboard`.

Render, a paid worker, a paid API host, a persistent Render disk and a second Telegram poller are not production dependencies. Do not follow the older Render setup instructions in the historical sections below.

## Latest verified collector evidence

- Collector workflow: `.github/workflows/dota2-five-minute.yml`, workflow ID `439535751`.
- Cadence target: 300 seconds; stale threshold: 900 seconds (three intervals).
- Runs #262–#270 form the recent approved `repository_dispatch` fallback chain. Runs #262–#269 completed successfully; run #270 completed collection/publication/finalization/artifact rotation and remained active only while holding/queuing the next five-minute successor.
- Run #270: `48401769865`, event `repository_dispatch`, action `dota2-schedule-fallback`.
- Snapshot: `d2cba9fb-7eb2-4c59-996d-0d59e78172b7`, captured `2026-12-09T20:48:10.044185Z`.
- At capture: scheduler `FRESH`, expected interval 300 seconds, last-success age 272 seconds, estimated missed intervals 0. OpenDota Teams, ProMatches, Live, PandaScore Schedule and OpenDota Match Details all classified `FRESH` under their individual thresholds.
- Ten data endpoints (`health`, `freshness`, `snapshot`, `teams`, `players`, `rosters`, `series`, `matches`, `decisions`, `quality`) were independently fetched and verified to carry that same snapshot ID and generated timestamp. `openapi.json` is the static schema document and does not carry a snapshot ID.
- Encrypted runtime-state artifact `16332413853` was uploaded from run #270. The Actions artifact listing contained exactly five active, unexpired `dota2-runtime-state` artifacts after rotation.
- These are approved fallback-dispatch cycles, not native `event=schedule` executions. Native cron health remains separately measurable; do not relabel fallback runs as native scheduled events or claim a 24/7 SLA.

## API and Dashboard acceptance

- PR #86 is merged: free static API and GitHub Pages architecture, with Render removed from production.
- PR #88 is merged as `6772b7871535c276a4b1b746866b1df07e076715`: Dashboard enforces common snapshot identity across its data endpoints, retries publication races and fails closed on mixed snapshots. It exposes separate map/series/live model states, Owner Top-10 diagnostics and per-series WAIT/blockers.
- Main CI run #48401849702 on the merge SHA passed Python compilation, the complete Dota unit suite, inline Dashboard JavaScript syntax validation and container build.
- The Pages deploy run #48401849930 failed only at `actions/configure-pages`: GitHub returned `Resource not accessible by integration` when the repository's Pages site did not yet exist. The linked Actions token cannot create the Pages site. A repository owner must perform the one-time setting: **Settings → Pages → Build and deployment → Source = GitHub Actions**. This does not require billing or a paid service. Rerun the Pages workflow after that setting and record the deployment URL before declaring Dashboard deployment accepted.

## Telegram and model gates

- GitHub Actions remains the sole Telegram `getUpdates` owner; no polling ownership or secrets were changed.
- Bot API connectivity for `@D2stavka_bot` has been observed as OK. In the inspected cycle, zero incoming updates were processed; a successful end-to-end notification to the user's chat is not yet verified.
- Map pre-match baseline is `CALIBRATED` on 201,210 accepted observations in the latest model report; it is not a series or live probability.
- Series model remains `COLLECTING_PLAYER_HISTORY`: 231 usable examples (161 train / 35 calibration / 35 test), below the 1,500 total / 225 calibration / 225 test acceptance thresholds. Live probability model remains `NOT_CALIBRATED`. Numeric series/live probabilities and actionable BET remain disabled; preserve `WAIT` until the gates pass.
- The historical owner Top-10 crosswalk and the model's dynamic historical Top-10 are distinct cohorts. Current team mappings still have unresolved historical validity intervals; do not claim independent per-team calibration.

## Current decision

- **#46 (API contract): completed** and closed after static API/runtime evidence.
- **#44 (scheduler/production acceptance): remains OPEN / BLOCKED only on the owner-controlled Pages enablement, successful Pages deployment and final public Dashboard/Telegram smoke acceptance.** The previous Render billing/provisioning blocker is obsolete after PR #86.
- Do not close #44 until the public Pages deployment URL and final live acceptance evidence are recorded.
- Do not lower calibration thresholds or change provider freshness gates merely to force a green status.

---

# Dota2ty scheduler cadence audit

**Audit timestamp:** 2026-12-08 16:15:35 UTC (19:15:35 UTC+03)  
**Workflow:** `.github/workflows/dota2-five-minute.yml`  
**Workflow ID:** `439535751`  
**Configured cadence:** `2-59/5 * * * *` UTC (every five minutes, offset from minute zero)  
**Configured stale threshold in scheduler telemetry:** 900 seconds (3 × 300-second intervals)

## Observed scheduled runs

The repository Actions API query filtered by `event=schedule` returned 13 runs for the available history. All 13 had conclusion `success`; these are schedule-triggered events, not push, pull-request or manual runs.

| Run | Started at UTC | Conclusion |
|---:|---|---|
| #26 | 2026-12-04 07:23:25 | success |
| #27 | 2026-12-04 16:19:04 | success |
| #28 | 2026-12-04 23:24:19 | success |
| #29 | 2026-12-05 04:39:15 | success |
| #30 | 2026-12-05 13:50:15 | success |
| #31 | 2026-12-05 21:40:52 | success |
| #32 | 2026-12-06 02:48:29 | success |
| #33 | 2026-12-06 11:09:05 | success |
| #35 | 2026-12-06 19:18:19 | success |
| #39 | 2026-12-07 01:21:12 | success |
| #40 | 2026-12-07 10:14:05 | success |
| #72 | 2026-12-07 23:53:49 | success |
| #79 | 2026-12-08 10:27:31 | success |

## Interval analysis

There are 12 observed intervals between the 13 scheduled starts:

- Shortest gap: **5 h 07 min 37 sec** (#31 → #32).
- Median gap: **8 h 20 min 36 sec**.
- Mean gap: **8 h 15 min 20 sec**.
- Longest gap: **13 h 39 min 44 sec** (#40 → #72).
- Gaps exceeding the configured 15-minute stale threshold: **12 of 12**.

The most recent scheduled run was #79 at 10:27:31 UTC. It completed at 10:28:27 UTC. The published bridge snapshot `24995612-9dc0-47da-8d3f-0b19b4626768` was captured at 10:28:00.200658 UTC. At the audit timestamp (16:15:35 UTC), the snapshot was approximately **5 h 47 min 35 sec old**; the last successful schedule event was approximately **5 h 48 min 04 sec old** (20,884 seconds). With a 300-second expected cadence, that represents **69 estimated missed schedule opportunities** after excluding the currently due interval. The 900-second grace threshold had been exceeded by more than five hours.

The snapshot showed successful provider responses at capture time, including OpenDota live at 10:28:00 UTC. That provider response status does not make the snapshot current several hours later. A successful old response and a successful empty response are distinct from scheduler continuity; the scheduler signal must be evaluated independently.

## Code and production state

PR [#56](https://github.com/Pan1kajkeew/itl-engineer/pull/56) contains the scheduler-health implementation and tests. At the time of this audit it remained open and unmerged, based on main SHA `a0659fc094b4312c8db5e03e32f9d18a65c7bacd`. Its PR CI run #415 succeeded, and the repository's Codex review summary reported no code findings.

The implementation classifies cadence as `FRESH`, `STALE` or `UNKNOWN`, persists schedule success separately from provider health, and exposes the same scheduler fields in the snapshot and Telegram `/status`. A follow-up correction in this PR moves the persistence point after successful snapshot publication and before encrypted runtime-state upload. Push/manual/PR events never update the last-success timestamp. Encrypted runtime-state writes are atomic.

## Remaining acceptance checks

1. PR #56 must be reviewed and merged by an authorized repository owner. It is intentionally not merged by this automation.
2. After merge, observe several sequential `event=schedule` runs. Record run IDs, start times, conclusions, snapshot timestamps and `dota2-runtime-state` artifacts.
3. Confirm that a failed collector or failed snapshot-publication step leaves the previous successful schedule timestamp unchanged.
4. Confirm Telegram `/status` displays the same scheduler status, last-success time and age contained in the published snapshot. API parity depends on the standalone API PR being deployed against the same snapshot source; a healthy process alone is not freshness evidence.
5. Confirm the runtime-state artifact persists the last-success timestamp across a new GitHub-hosted runner.

**Conclusion:** the configured five-minute cron is not supported by the observed run history. The data proves sparse scheduled execution, not 24/7 or five-minute continuity. Operational acceptance remains blocked until PR #56 is merged and subsequent production schedule runs provide evidence of regular execution.


## Verification addendum — 2026-12-08 16:15:35 UTC

- No later `event=schedule` run appeared in the workflow-specific history query; the latest remains run #79 at 10:27:31 UTC. The workflow metadata still reports `state=active`. Other push/PR runs are not counted as scheduled cycles.
- PR #56 latest HEAD: `84946b1440b253c5ca3532069ff796a708e0a49b`. [PR CI run #515](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48103676101) succeeded: compile, **167 unit tests**, and Docker container build. The current PR remains open and unmerged.
- Missed-interval estimation now handles partial intervals: at 5m01s one five-minute opportunity is counted as missed; exactly 5m does not count the currently due interval.
- The schedule success timestamp is finalized only after snapshot publication. The workflow step restores the local encrypted runtime artifact, updates SQLite, re-encrypts the state, and runs before the artifact upload. The finalizer step now explicitly receives `DOTA2_STATE_KEY`, `DATA_DIR`, `OUTPUT_DIR` and `FIXTURES_PATH`.
- Telegram `/status` recomputes the scheduler age at request time from the last successful schedule timestamp. It no longer trusts a `FRESH` value frozen into an old snapshot. The test suite verifies a snapshot that was once FRESH becomes STALE after the 900-second threshold.
- API parity remains dependent on the separate Dota2ty API PR being merged/deployed against the same snapshot source. The API endpoint must also recompute scheduler age at request time; otherwise the same stale-snapshot issue would remain.

**Current decision:** code and CI are ready, but operational continuity is still not demonstrated. The available production run history continues to prove sparse schedule execution, not five-minute or 24/7 execution. Do not close #44 until PR #56 is merged by the authorized owner, the API parity change is deployed, and several successive real schedule events with fresh snapshot/artifact timestamps are observed.


## Render / Telegram authoritative heartbeat source — 2026-12-08

The GitHub Actions runner and the Render Background Worker do not share `DATA_DIR`, SQLite, or the encrypted Actions artifact. The Actions schedule heartbeat therefore cannot be read from Render-local Store state.

Telegram `/status` now calls the read-only GitHub Actions workflow-runs endpoint for repository `Pan1kajkeew/itl-engineer`, workflow ID `439535751`, filtered to `event=schedule`. It selects the latest completed successful scheduled run using `completed_at`; push/manual/PR runs and failed scheduled runs are not treated as successful cycles. The same 300-second cadence and 3-interval (900-second) stale threshold are evaluated at the time of the Telegram request.

- Public-repository read access does not require a GitHub token. If `GITHUB_TOKEN` is configured, it is used optionally to increase the REST API rate limit.
- Results are cached in-process for 30 seconds; each request recalculates age and missed intervals against current UTC.
- The latest scheduled event (including failure/in-progress metadata) remains visible separately from the latest successful schedule timestamp.
- If the GitHub API request fails, repository/workflow configuration is invalid, or the response schema is unexpected, Telegram shows `UNKNOWN / SCHEDULE_SOURCE_UNAVAILABLE`. It does not fall back to Render's old local `FRESH` snapshot state.
- Configuration: `DOTA2_SCHEDULER_REPOSITORY`, `DOTA2_SCHEDULER_WORKFLOW_ID`, `DOTA2_SCHEDULER_CACHE_SECONDS`, `DOTA2_SCHEDULER_API_TIMEOUT_SECONDS`.

Tests cover last successful schedule selection, push/manual exclusion, later failed scheduled runs, cache expiry, and fail-closed behavior on GitHub API errors.

This removes the independent-Render-disk mismatch in Telegram. The standalone API must use the same helper and source before API/dashboard parity can be marked complete.

## Diagnostic and recovery follow-up — 2026-12-08

### What the evidence says

- The workflow file exists on the default branch and defines a valid five-minute schedule. The current cron was offset from minute zero; it was not a malformed expression.
- The observed schedule history contains 13 successful event=schedule runs (#26, #27, #28, #29, #30, #31, #32, #33, #35, #39, #40, #72 and #79). The 12 observed gaps range from 5 h 07 min 37 sec to 13 h 39 min 44 sec; every gap exceeds the 15-minute stale threshold.
- Run #79 completed successfully. Its log shows the collector, snapshot publication and encrypted runtime-state artifact upload completed successfully. Snapshot capture was 2026-12-08 10:28:00 UTC; artifact 16158452681 was uploaded at 10:28:23 UTC.
- Therefore, the observed symptom is missing schedule-triggered workflow runs, not a series of collector failures. The runs that did start were successful.
- Push, pull-request and manual runs are not evidence of cron continuity.

### Root-cause assessment

The repository evidence does **not** identify one definitive external cause. The GitHub workflow is active and the cron expression is valid, but that does not prove that the GitHub scheduler delivered each event.

GitHub documents two relevant failure modes:
1. Scheduled events may be delayed or dropped during high Actions load.
2. A scheduled workflow can stop even while enabled and manual dispatch still works if its associated actor is suspended, deleted or deprovisioned; changing the cron expression in a commit by a writer can reactivate it.

The available run payload/log evidence does not expose a definitive actor-suspension signal or a GitHub scheduler incident identifier. High load and a deactivated schedule actor are therefore **plausible causes, not confirmed root cause**. Public-repository auto-disable after 60 days without activity is not established by this evidence and should not be assumed.

References:
- https://docs.github.com/en/actions/how-tos/troubleshoot-workflows
- https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows

### Changes prepared in PR #56

- Bound schedule-history lookups to one request (event=schedule, per_page=100). If all 100 newest schedule events contain no successful completion, health is STALE with a lower-bound age diagnostic; the monitor no longer pages through an arbitrarily long failure history.
- Cache GitHub API lookup failures for the configured TTL and continue to return UNKNOWN; this prevents repeated /status calls from hammering a rate-limited endpoint.
- Added regression coverage for the full failed history window, partial history with no success, and negative caching.
- Shifted the cron offset from minute 2 to minute 4 while retaining a five-minute cadence. After this change is merged to the default branch, it provides the documented schedule-expression reactivation trigger if the prior workflow actor was deactivated. It does not guarantee GitHub will never delay or drop a scheduled event.

### Still required for operational acceptance

1. Merge PR #56 through the repository's normal owner review process.
2. Observe several consecutive real event=schedule runs after the cron change reaches main.
3. For each run, verify the run interval, successful collector, snapshot captured_at_utc, matching run ID, and encrypted dota2-runtime-state artifact; verify a runner restart restores the prior successful heartbeat.
4. If schedule events remain sparse, inspect the workflow's configured actor/account status and GitHub Actions service-side delivery; repository code cannot repair a disabled/deprovisioned GitHub actor or force GitHub's scheduler to deliver events.
5. The separate API/dashboard consumer is tracked in issue #46. Do not claim API/dashboard parity until that API consumes this same authoritative scheduler helper/status contract.

**Decision:** code-side monitoring and retry-storm protections are being completed in PR #56. The external schedule-cadence criterion remains unverified until post-merge schedule evidence exists; do not close #44 solely because CI is green.

## Post-merge live payload correction — 2026-12-08

After PR #56 was merged as `4ed71537beb5181d8953ec9cb319a9290ee5d804`, the first bootstrap `push` cycle (run #82 / ID `48143003352`) completed collector, snapshot publication and encrypted runtime-state upload successfully. Its snapshot was captured at `2026-12-08T19:31:26.187588Z` and artifact `16208140811` was uploaded at `2026-12-08T19:32:17Z`.

The post-merge snapshot exposed a production-payload mismatch: the GitHub Actions workflow-runs response reported the latest scheduled run as `status=completed` and `conclusion=success`, but did not include `completed_at`. The remote helper required that optional field and therefore returned `UNKNOWN / NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED` instead of classifying the known run. This was a real integration defect not caught by the earlier fixture payloads, which always supplied `completed_at`.

PR #62 adds a safe fallback to `updated_at` only when `status=completed`; queued/in-progress runs never use `updated_at` as a completion timestamp. Regression tests cover both the completed response without `completed_at` and the in-progress response. Merge and post-merge production snapshot verification remain required before this correction is considered live.

Important: run #82 was triggered by `push`, not `schedule`. The finalizer correctly skipped it; this run is useful to validate collection/publication/artifact transport, but it does not count as a successful cron cycle and must not update the persisted schedule heartbeat.

## Scheduler-change bootstrap smoke test — 2026-12-08

The collector workflow's existing push bootstrap trigger now also matches changes to the scheduler health implementation, Telegram status formatter, and their regression tests. This ensures that a scheduler-specific code change can produce a fresh production-shaped snapshot on a real GitHub runner without waiting for the next cron tick.

Matched paths added:
- `dota2/scheduler_health.py`
- `dota2/scheduler_remote.py`
- `dota2/scheduler_finalize.py`
- `dota2/telegram_bot.py`
- `dota2/tests/test_scheduler_health.py`
- `dota2/tests/test_scheduler_remote.py`

This is a `push` smoke-test path only. It must not update the persisted schedule-success heartbeat; the finalizer remains gated to `github.event_name == 'schedule'`. A push smoke test can validate that the real Actions API response is parsed correctly and that snapshot/artifact publication works, but it does not prove cron delivery or cadence.


## Self-chained five-minute collector cadence — 2026-12-09

### Why the scheduler was redesigned

The production workflow has a valid five-minute cron expression, but the actual GitHub Actions history showed 14 successful `event=schedule` runs over several days with every observed interval longer than the 15-minute stale threshold. The collector steps themselves succeeded. The failure mode was sparse delivery of the native scheduled trigger, not a repeatedly failing collector.

The earlier recovery path depended on a live Render Background Worker running `scheduler_watchdog.py`. The connected Render workspace exposed no services, and the worker's GitHub token is a manual environment value. That path therefore could not be treated as an available production scheduler.

### New primary cadence

The collector now maintains its own successor run using GitHub Actions `repository_dispatch`:

1. A native `schedule`, manual `workflow_dispatch`, or specially marked bootstrap push starts (or reseeds) the chain.
2. A successful or failed collector cycle queues one successor event of type `dota2-schedule-fallback` for the next five-minute boundary. The dispatch is sent after the snapshot/artifact step and also runs under `always()` so a provider/collector failure does not silently terminate the chain.
3. The next `repository_dispatch` run performs the collector and queues exactly one successor.
4. A native schedule/manual event that arrives while a recent dispatch chain exists becomes a relay: it skips duplicate collection and preserves the chain rather than creating a second collector.
5. An ordinary main-branch push during a recent dispatch chain also becomes a relay, because GitHub concurrency can replace the one pending run when a newer run enters the same group. A push outside an active chain remains a smoke-test-only collector run.
5. The existing concurrency group remains the single-run guard. The Render watchdog remains an optional external recovery source; it is no longer required for normal five-minute cadence.

The loop uses the workflow's existing `GITHUB_TOKEN` with the already-declared `contents: write` permission. No new secret, service, Render payment, or Telegram polling-owner change is required. Push smoke tests do not start an ongoing chain unless the merge commit contains the explicit `[dota2ty-bootstrap-chain]` marker; ordinary pushes during a recent chain relay it without replacing the expected successor.

### Failure and recovery semantics

- A provider/collector failure still produces no successful-cycle heartbeat; the next dispatch is attempted and the next cycle can retry from the last encrypted runtime-state artifact.
- If the GitHub run is terminated before the final queue step, or the GitHub API refuses the dispatch, the chain cannot queue its successor. The native cron remains the automatic reseed mechanism; the marked bootstrap/manual dispatch provides an operator-controlled reseed.
- Schedule/manual/push guard lookup failures fail open to collection and reseeding. The concurrency group prevents parallel collector execution.
- Each cycle is paced to a five-minute start-to-start interval where its collector completes within that interval. If a cycle takes longer, the next cycle starts as soon as the current concurrency slot is released; overlap is never allowed.
- The workflow timeout is increased to ten minutes to allow the collector plus the pacing delay. It is not a promise of 24/7 availability.
- `schedule` success and `repository_dispatch` success remain distinguishable in authoritative scheduler telemetry. Only the approved repository-dispatch action is treated as a successful fallback heartbeat.

### Acceptance evidence required

Do not close #44 merely because the new chain code passes CI. After the marked bootstrap merge:
- observe at least three consecutive `event=repository_dispatch` runs with start times approximately five minutes apart;
- verify each collector result, snapshot `captured_at_utc`, matching current run ID, and encrypted `dota2-runtime-state` artifact;
- verify the second run restores the artifact produced by the first run on a new GitHub-hosted runner;
- verify a deliberately failed collector path still queues one successor without advancing the success heartbeat;
- verify Telegram reports the effective dispatch cadence and that scheduler source failures become `UNKNOWN`.

Exact implementation tests are in `dota2/tests/test_scheduler_chain.py`; exact production evidence must be appended here after the bootstrap run sequence.


## Runtime artifact storage rotation — 2026-12-09

The self-chained collector uploads one encrypted SQLite/model/history state artifact per successful collector cycle. The observed encrypted payload is approximately 24–26 MB. At a five-minute cadence, seven-day retention without rotation would accumulate about 2,016 artifacts, approximately 48–52 GB before any other Actions artifacts/log storage.

GitHub Actions artifact storage allowances vary by plan (the public repository does not expose the owner's plan to this runtime): Free 500 MB, Pro 1 GB, Team 2 GB and Enterprise Cloud 50 GB. Therefore the collector must not rely on the seven-day expiry alone.

After a successful upload, the workflow runs `dota2.runtime_artifact_cleanup` and keeps the five newest non-expired artifacts named exactly `dota2-runtime-state`. It deletes only older artifacts with that exact name; unrelated workflow artifacts are untouched. Five current copies are roughly 125 MB, leaving headroom for ordinary CI artifacts and logs.

Safety rules:
- Cleanup runs only when the current runtime-state upload step succeeds.
- The just-uploaded artifact is newest and is retained.
- Five copies preserve a short recovery window if the latest artifact is corrupt or incomplete.
- List/delete API errors produce a warning and fail open; they never block the successor dispatch. The next cycle retries cleanup.
- The cleanup test verifies that unrelated artifacts are not deleted and that the newest five runtime-state artifacts remain.
