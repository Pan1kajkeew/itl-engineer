# Dota2ty — GitHub Actions Cadence Diagnostics

**Branch:** `fix/dota2ty-p0-04-scheduler-diagnostics-20261210`  
**Audit timestamp:** 2026-12-10 11:23 UTC  
**Production architecture:** GitHub Actions collector + encrypted artifact handoff + static API/Dashboard. No second scheduler or paid worker.

## Configured schedule and ownership

The existing workflow `.github/workflows/dota2-five-minute.yml` contains:
- Native cron: `4-59/5 * * * *` (UTC, five-minute cadence, offset away from minute zero).
- `repository_dispatch: dota2-schedule-fallback` for the self-chaining recovery path.
- `concurrency.group: dota2-five-minute-pipeline`.
- `cancel-in-progress: false`.
- Job timeout: 10 minutes.
- Chain active window: 900 seconds.
- Expected interval: 300 seconds.
- One collector entrypoint: `python -m dota2.github_runner`.
- One Telegram poller owner: GitHub Actions (`TELEGRAM_UPDATES_MODE=github-actions`).

No second scheduler is introduced. This work adds diagnostics only.

## Observed production evidence

### Fallback dispatch cadence

GitHub Actions API query: `event=repository_dispatch`, latest 20 runs at audit time.

- Latest completed successful run: #447, run ID `48533907276`, created 11:17:34 UTC.
- Run #448, ID `48534770634`, was in progress at the time of inspection.
- The 19 gaps between the 20 newest run creation timestamps were **308–318 seconds**.
- The latest 20 runs before the in-progress run were completed successfully.
- Effective cadence is therefore being maintained by the fallback dispatch chain at approximately five-minute intervals.

Production static snapshot at the audit time:
- Snapshot ID: `629d15da-45c9-438e-a43e-b0776495d2dc`.
- Captured: `2026-12-10T11:23:16Z`.
- Scheduler: `FRESH`.
- Trigger: `repository_dispatch / dota2-schedule-fallback`.
- Expected interval: 300 seconds.
- Estimated missed intervals: 0.

### Native cron reliability

GitHub Actions API query: `event=schedule`, all 16 retained matching runs returned at audit time.

- Latest native schedule run: #400, ID `48494634921`, created 2026-12-10 07:19:19 UTC; conclusion `cancelled`.
- Previous native schedule run: #236, ID `48367995583`, created 2026-12-09 17:57:40 UTC; conclusion `cancelled`.
- Last successful native schedule run: #86, ID `48227248893`, created 2026-12-09 04:16:41 UTC.
- The latest successful native cron was therefore more than 31 hours old at the audit time.
- The observed native schedule event count is far below the configured five-minute expectation.

The exact cancellation/drop cause is **UNKNOWN** from the Actions run metadata; do not attribute it to concurrency without runner-level evidence. The workflow's `cancel-in-progress: false` and one-pending-run concurrency semantics make pending-run replacement a plausible hypothesis, but it is not confirmed by the available run records. GitHub documents that scheduled events may be delayed or dropped during high load, even when the cron expression is valid. The workflow already offsets its schedule away from minute zero.

## Diagnostic contract added by this branch

For schedule and approved fallback runs, the collector now combines:
1. Current run identity and restored local heartbeat from encrypted SQLite state.
2. Authoritative GitHub Actions run history, queried separately for `schedule` and `repository_dispatch`.

The canonical scheduler object now carries:
- effective cadence status and source;
- last successful effective run;
- native cron status, last success, latest run status/conclusion and run ID;
- fallback dispatch status, last success, latest run status/conclusion and run ID;
- returned run counts and source of diagnostics;
- exact current run trigger/action/run ID.

If GitHub history lookup fails, effective cadence falls back to the existing encrypted-state heartbeat, while the native-vs-fallback split remains `UNKNOWN`. Without a GitHub token in local/dev mode, no external lookup is attempted and the split is explicitly `UNKNOWN`.

The post-publication finalizer refreshes only the trigger that actually completed successfully (native schedule or fallback), preserving the other trigger's independent status. The static API returns the canonical scheduler object from `freshness.json`. The Dashboard now displays native cron and fallback status separately so a healthy fallback cannot hide an unhealthy native schedule.

## Cost and safety

- The collector reads two authenticated GitHub Actions run-list pages per cycle (schedule and repository_dispatch), using the existing `GITHUB_TOKEN`.
- At a 5-minute cycle this is approximately 24 read requests/hour, before retries.
- No extra workflow, cron, runner, scheduler process or paid service is added.
- The existing concurrency group remains the final no-overlap guard.
- Do not disable native cron: it remains a recovery/seed trigger even though the fallback chain currently provides the observed cadence.

## Remaining acceptance

- CI must pass after the diagnostic and Dashboard changes.
- A post-merge production snapshot must show `native_schedule_status` and `fallback_dispatch_status` independently.
- Verify the dashboard renders both statuses from the same `snapshot_id`.
- Continue monitoring actual run gaps and cancellations; do not mark native cron healthy while its latest success remains stale.
