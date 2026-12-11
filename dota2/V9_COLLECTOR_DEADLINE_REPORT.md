# DOTA2TY V9 — Collector Deadline Engineering Report

## Implementation

- Deadline type: `CollectorDeadline`, based exclusively on `time.monotonic()`.
- Scope: one deadline is created by `SnapshotCollector.build()` and installed in a `contextvars.ContextVar`; nested synchronous provider calls read the same object.
- Default budget: 480 seconds, configurable through `DOTA2_COLLECTOR_EXECUTION_DEADLINE_SECONDS`, clamped to 0–3600 seconds. The GitHub Actions collector job currently has a 10-minute job timeout, leaving an operational margin.
- Request timeout: effective timeout is `min(configured request timeout, remaining collector budget)`.
- Retry: per-request cumulative retry-sleep budget remains a separate control; the retry deadline is the earlier of that budget and the collector execution deadline.
- Sleep: retry and provider pacing sleeps are clamped to remaining execution budget. No new request is started after deadline exhaustion.
- Cancellation: `KeyboardInterrupt` / `SystemExit` are not swallowed and cannot schedule another retry; the deadline context is reset in the Collector `finally` block.
- Backward compatibility: existing `get_json(url, headers=None, timeout=20)` calls remain valid. Without an active Collector deadline, legacy request-timeout and retry-budget behavior remains in effect.

## Propagation coverage

| Component | Deadline behavior |
|---|---|
| OpenDota shared HTTP client | Remaining-budget check, timeout cap, retry sleep cap |
| OpenDota match-detail pacing | Stop before next request; pacing sleep capped |
| Series-detail queue pacing | Stop before next detail; pacing sleep capped |
| PandaScore adapter | Per-page remaining-budget check and timeout cap |
| Scheduler-health GitHub API | Per-event request timeout capped |
| SnapshotCollector | Creates one deadline; logs lifecycle and records execution metadata |

## Structured events

Events: `deadline_created`, `request_started`, `retry_scheduled`, `retry_skipped_deadline`, `deadline_exhausted`, `collector_completed`.

Diagnostics contain bounded durations/statuses and do not include URLs, query strings, authorization headers, API keys, or payload data.

## Deterministic tests

- `test_remaining_budget_is_monotonic_and_never_negative`
- `test_zero_and_negative_budget_prevent_request`
- `test_http_timeout_is_capped_by_shared_remaining_budget`
- `test_retry_sleep_cannot_cross_collector_deadline`
- `test_sequential_requests_share_one_execution_budget`
- `test_cancellation_does_not_schedule_retry`
- `test_pandascore_http_timeout_is_capped_by_collector_deadline`
- `test_snapshot_collector_creates_and_clears_one_shared_deadline`

The first V9 CI run at SHA `8d96f90caeac36c3fa6d13a6bebeca0fccce90b9` passed 389 tests, including the initial six deadline tests. Subsequent commits extended adapter propagation and tests; that run is not exact-HEAD evidence. Final CI status must be taken from the latest run linked to the final V9 SHA.

## Remaining limitation

The deadline controls Collector-owned synchronous network operations and their explicit pacing sleeps. It cannot forcibly interrupt arbitrary CPU-bound Python work or a blocking third-party operation that ignores its supplied timeout. The GitHub Actions job timeout remains an independent outer process-level safety limit.


## Exact-head CI evidence

- Workflow: Dota 2 Intelligence CI
- Run ID: `48757672263`
- Exact tested source SHA: `3f06fe60d12dba8ff12036a354d47d2b26a47e11`
- Standard Python job: SUCCESS; **404 tests passed**
- PyArrow-enabled job: SUCCESS; PyArrow `26.0.1`; **404 tests passed**
- Compile package: PASS
- Dashboard JavaScript validation: PASS
- Container build: PASS
- All jobs have a 20-minute timeout
- Run URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48757672263

This exact-head run includes collector deadline propagation, deterministic deadline tests, isolated recovery E2E, expanded crash injection, and both Parquet verification modes.
