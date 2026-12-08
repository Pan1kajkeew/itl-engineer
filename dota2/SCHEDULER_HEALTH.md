# Dota2ty scheduler cadence audit

**Audit timestamp:** 2026-12-08 15:47 UTC (18:47 UTC+03)  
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

The most recent scheduled run was #79 at 10:27:31 UTC. It completed at 10:28:27 UTC. The published bridge snapshot `24995612-9dc0-47da-8d3f-0b19b4626768` was captured at 10:28:00.200658 UTC. At the audit timestamp (15:47 UTC), the snapshot was approximately **5 h 19 min old**.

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
