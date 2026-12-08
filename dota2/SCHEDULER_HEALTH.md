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


## Post-merge API response diagnosis — 2026-12-08 19:31 UTC

After PR #56 was merged into `main` as commit `4ed71537beb5181d8953ec9cb319a9290ee5d804`, collector push run [#82](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48143003352) completed successfully and published snapshot `e3dad86d-2d5d-496e-939c-68399238e703` at `2026-12-08T19:31:26.187588Z`, plus encrypted runtime-state artifact. Both OpenDota providers returned `OK` with 100 records. However, the published scheduler status was `UNKNOWN / NO_SUCCESSFUL_SCHEDULE_RUN_RECORDED`, even though scheduled run #79 is a known successful event.

The exact GitHub Actions run-list response for #79 was inspected:
- `event=schedule`, `status=completed`, `conclusion=success`;
- `created_at=2026-12-08T10:27:31Z`;
- `updated_at=2026-12-08T10:28:27Z`;
- the list-workflow-runs payload has **no `completed_at` property**.

The remote monitor previously required `completed_at` to select a successful schedule. This is inconsistent with the actual run-list payload and caused all successful schedule events to be ignored. The correct completion field for the completed run-list object is `updated_at`; use it only when `status=completed`, while preferring `completed_at` if another compatible payload supplies it. Do not use `updated_at` for an `in_progress` run.

PR [#63](https://github.com/Pan1kajkeew/itl-engineer/pull/63) contains this correction and tests:
- actual #79 response shape without `completed_at` must resolve to last-success #79 and classify the 9h02m59s gap as `STALE`;
- in-progress schedule with a recent `updated_at` must not count as a successful heartbeat.

Validation on exact PR HEAD `e956a6a7b590b81fdef4d65382f92f67f7fd0dc3`: [CI run #607](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48143575417) SUCCESS; compileall, **185 unit tests**, and Docker build all passed.

The cron offset change to `4-59/5 * * * *` is now present on `main` after PR #56 merge. At this audit check, the schedule history still contained 13 events and the latest was #79; the push run #82 is not counted as schedule evidence. After PR #63 is merged, a newly published snapshot must be checked to confirm scheduler health changes from false UNKNOWN to evidence-backed STALE until real schedule events resume.

Remaining acceptance:
1. Confirm a fresh snapshot after the completion-timestamp fix reads the known last-success from the GitHub Actions run-list payload.
2. Observe several consecutive real `event=schedule` runs with matching snapshots and encrypted runtime-state artifacts across runner restart.
3. Confirm API/dashboard parity. The standalone API consumer is still absent from `main`; issue [#46](https://github.com/Pan1kajkeew/itl-engineer/issues/46) remains OPEN. This acceptance criterion cannot be marked complete through Telegram alone.
4. Production schedule actor/account and Telegram polling owner remain unverified without corresponding owner/runtime evidence.

Do not close #44 or start #45 solely on the basis of PR CI or push events.
