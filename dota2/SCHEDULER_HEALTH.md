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


## Post-fix live collector verification — 2026-12-08 19:45 UTC

### Verified production-shaped smoke run

- Workflow run [#83](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48145743674) completed successfully on commit `ed8779ecb14eb6178c9b6e912fd8cf950583b773`. Its trigger was `push`, not `schedule`.
- Collector job `collect-and-notify` succeeded. Snapshot `d1544743-54db-4db3-a6af-59a88595af93` was captured at `2026-12-08T19:45:38.062100Z` and published to `chatgpt-bridge-inbox` (bridge commit `944ab69b2bbb399b1f1758889cd04000257fa86a`).
- The snapshot now reports `GitHubActionsScheduler=STALE`, reason `SCHEDULE_GAP_EXCEEDED`, `remote_lookup_status=OK`, and authoritative source `GitHubActionsWorkflowRuns`. It correctly identifies run #79 (ID `48039895531`) as the last successful scheduled run, with completion `2026-12-08T10:28:27Z`, age `33431` seconds, stale threshold `900` seconds, and `111` estimated missed intervals at snapshot capture.
- This is the first production-shaped snapshot after PR #62 proving the `updated_at` fallback is active: the prior false `UNKNOWN / NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED` is now the correct `STALE / SCHEDULE_GAP_EXCEEDED`.
- Encrypted `dota2-runtime-state` artifact ID `16207942810` (22,201,292 bytes) uploaded successfully at `2026-12-08T19:46:09Z`.
- The step `Record successful schedule after snapshot publication` was correctly **SKIPPED**, because run #83 was a push event. The push smoke test did not advance the successful-schedule heartbeat and is not counted as cron evidence.

### Current cadence and remaining #44 acceptance blockers

1. The repository Actions API still returns 13 genuine `event=schedule` runs; the latest is run #79 at `2026-12-08T10:27:31Z`. No new scheduled cycle after the cron offset change and PR #62 merge has appeared. The five-minute delivery requirement is therefore still unproven.
2. Several sequential post-fix `event=schedule` runs are required. Each must have a successful collector, matching snapshot/run identity and capture timestamp, published snapshot, and encrypted runtime-state artifact.
3. Persistence across a newly provisioned GitHub-hosted runner has not been demonstrated. A single successful artifact upload is not runner-restart continuity proof.
4. API/Dashboard parity remains unverified. Issue [#46](https://github.com/Pan1kajkeew/itl-engineer/issues/46) is OPEN; `dota2/api.py` is not present on main. Telegram status alone does not satisfy the API/Dashboard criterion in #44.
5. Render worker state, persistent storage, and exclusive Telegram `getUpdates` poller ownership remain UNKNOWN from the available evidence. Run #83 logged `TELEGRAM_UPDATES_MODE=github-actions`, but does not establish that no Render worker is polling.

**Decision:** the post-PR #62 parser integration check is now PASS. #44 remains **OPEN / BLOCKED ON REAL SCHEDULE CADENCE, RUNNER-RESTART PERSISTENCE, API/DASHBOARD PARITY, AND RENDER POLLER OWNERSHIP**. Do not start #45. No secrets, production settings, or freshness gates were changed.


## Cross-run encrypted-state restoration verification — 2026-12-08 19:46 UTC

**Runner persistence: PASS for GitHub Actions artifact handoff.** The log of collector run [#83](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48145743674), job `collect-and-notify`, contains the explicit line:

`RUNTIME STATE RESTORED: 16208140811 | created: 2026-12-08T19:32:17Z`

Artifact `16208140811` was uploaded by the preceding collector run [#82](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48143003352). Run #83 then restored it, continued collection, emitted a new snapshot, and uploaded successor artifact `16207942810`. GitHub-hosted Actions jobs use a newly provisioned runner environment for each run; this is direct evidence that the encrypted artifact handoff restores state across separate runs rather than relying on a runner-local filesystem.

Scope limitation: this verifies GitHub Actions artifact-based state continuity. It does **not** prove Render persistent-disk durability or Render worker restart behavior; those require live Render deployment evidence.

The earlier blocker statement that runner restart persistence was unverified is superseded by this evidence and should be treated as PASS for the Actions artifact path.

## Telegram poller configuration discrepancy — 2026-12-08

The production-shaped run #83 log reports `TELEGRAM_UPDATES_MODE=github-actions`. The current `render.yaml` sets the Render worker's environment to `TELEGRAM_UPDATES_MODE=render`. This is a configuration discrepancy, not by itself proof that two pollers were live simultaneously:

- If the Render worker is live, both processes may attempt Telegram `getUpdates` unless the GitHub repository Actions variable `TELEGRAM_UPDATES_MODE` is set to `render`.
- If the Render worker is not live, GitHub Actions remains the active poller.
- The repository does not expose Render deployment state or the Actions variable value through the checked run logs. Actual Render worker health and exclusive poller ownership remain UNKNOWN until the Render service and repository variable are inspected.

Do not change the GitHub variable or stop either poller until Render service status is confirmed; doing so could leave the bot with no active command consumer.

### Updated #44 remaining blockers

1. Real schedule cadence: no post-fix `event=schedule` run after run #79; multiple consecutive scheduled successes are still required.
2. API/Dashboard parity: issue [#46](https://github.com/Pan1kajkeew/itl-engineer/issues/46) remains OPEN and `dota2/api.py` is absent from main.
3. Render deployment and exclusive Telegram poller ownership: UNKNOWN; inspect the actual worker and the Actions repository variable before switching polling ownership.

**Verified PASS:** timestamp-parser integration on run #83; snapshot publication; encrypted artifact upload; encrypted runtime state restored from run #82 on run #83. **Still BLOCKED:** actual GitHub schedule delivery and API/Dashboard parity. **Still UNKNOWN:** Render worker live state and single-poller ownership.
