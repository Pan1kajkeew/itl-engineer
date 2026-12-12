# V12 Engineering Board

Statuses: OPEN, INVESTIGATING, REPRODUCED, FIXING, TESTING, CI_VALIDATION, PASS_LOCKED, BLOCKED, REOPENED. No item is PASS_LOCKED until V12 evidence is recorded.

| ID | Component | Priority | Initial status | Lock condition |
|---|---|---:|---|---|
| V12-001 | Manifest semantic validation | P0 | OPEN | V12 baseline + targeted adversarial tests + exact-head CI |
| V12-002 | Restore Journal / rollback | P0 | OPEN | Fault-injection matrix + recovery idempotence + exact-head CI |
| V12-003 | SQLite reliability | P0 | OPEN | Connection policy, migrations, backup and integrity tests |
| V12-004 | Historical integrity / inventory | P0 | OPEN | Manifest/inventory correctness and scope limitations documented |
| V12-005 | Backup encryption compatibility | P0 | OPEN | Format evidence separated from synthetic roundtrip tests |
| V12-006 | ZIP and path validation | P0 | OPEN | Adversarial archive/path tests and compatibility checks |
| V12-007 | Collector deadlines | P1 | OPEN | Monotonic budget propagated through HTTP and retry paths |
| V12-008 | Provider adapters / quota | P1 | OPEN | Rate-limit, timeout, retry and provider contract tests |
| V12-009 | Scheduler / single poller | P1 | OPEN | Concurrency, cancellation and duplicate-run tests |
| V12-010 | Data normalization / quality | P1 | OPEN | Schema, provenance and invalid-input tests |
| V12-011 | Prediction engine | P1 | OPEN | Feature, leakage and deterministic prediction tests |
| V12-012 | Calibration / prediction audit | P1 | OPEN | Split integrity, metrics and drift tests |
| V12-013 | Live analytics | P1 | OPEN | Event ordering, stale data and state-transition tests |
| V12-014 | API / Dashboard / Telegram | P2 | OPEN | Contract, rendering and duplicate-notification tests |
| V12-015 | Monitoring / operations | P2 | OPEN | Diagnostics, health and failure-report tests |

## Queue rule
Work the highest-priority actionable OPEN item. BLOCKED items remain visible but do not stop independent work. PASS_LOCKED items are not fully re-audited unless their lock invalidation conditions occur.
