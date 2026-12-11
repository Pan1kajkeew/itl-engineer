# DOTA2TY V9 — Acceptance Report

## Current disposition

**Status: PARTIAL — implementation and evidence gathering in progress.**

V9 is not Production Ready and has not been production-verified.

## Evidence-backed progress

| Workstream | Current status | Evidence / limitation |
|---|---|---|
| Live GitHub baseline | Implemented | `V9_INITIAL_AUDIT.md`; exact refs and PR states recorded |
| Collector-wide monotonic deadline | Implemented; exact-head CI PASS | `collector_deadline.py`; run `48756625957` at `a14a95b68443e0cfd587657e25d4ef0a947bc161` |
| Isolated recovery E2E | Implemented; exact-head CI PASS | Synthetic temporary SQLite/JSON/GZIP/CSV + Manifest v2 + AES-GCM + restore; run `48756625957` |
| Crash injection | Expanded; exact-head CI PASS | `RESTORE_FAULT_INJECTION_MATRIX.md`; run `48756625957` |
| Fernet legacy real-fixture compatibility | PARTIAL / NOT VERIFIED | Synthetic/unit fixtures are not real historical artifacts |
| AES-GCM real historical fixture compatibility | PARTIAL / NOT VERIFIED | Production AES-GCM code path tested with generated key; no real historical artifact supplied |
| Parquet with PyArrow installed | NOT VERIFIED | Must be tested in an environment with PyArrow |
| Parquet without PyArrow | PARTIAL | Existing test verifies no-dependency status is not falsely marked verified |
| Historical production inventory | NOT VERIFIED in V9 | Existing V8 inventory retained; no production data accessed |
| Restore safety | PARTIAL | Journal mechanics tested in temporary directories; no production restore |
| Observability | Implemented for deadline events; other metrics partial | No secrets or URLs in new deadline diagnostics |
| Full CI exact final HEAD | PASS | Run `48756625957`, SHA `a14a95b68443e0cfd587657e25d4ef0a947bc161`; 403 tests, compile, dashboard validation, and container build passed |
| Production acceptance | NOT PERFORMED | Explicitly out of scope |

## Git safety

- V9 working branch: `fix/dota2ty-v9-recovery-proof-deadline`.
- V9 PR: https://github.com/Pan1kajkeew/itl-engineer/pull/111 (Draft).
- V9 PR base is the V8 PR #110 head branch because the V9 implementation depends on V8 manifest/restore changes.
- PR #110 remains open and unchanged.
- No merge, deployment, production restore, retention-policy change, or historical data deletion was performed.
- `main` and integration were not directly modified.

## Required before V9 can be COMPLETE

1. Full CI passes on the exact final V9 HEAD.
2. Verify all crash injection tests and isolated recovery E2E pass in CI.
3. Run Parquet validation with PyArrow installed and absent, reporting FULL_VALIDATION versus HASH_ONLY.
4. Supply permitted real historical Fernet and AES-GCM fixtures or retain explicit PARTIAL compatibility status.
5. Update inventory/acceptance documentation with verified artifact-level findings.
6. Reconcile V9 PR base dependency after PR #110 is accepted; do not merge automatically.


## Latest exact-head CI evidence

- Workflow: Dota 2 Intelligence CI
- Run ID: `48756625957`
- Tested source SHA: `a14a95b68443e0cfd587657e25d4ef0a947bc161`
- Python unit/integration suite: **403 passed**
- Python compileall: PASS
- Dashboard JavaScript syntax/contract check: PASS
- Docker/container build: PASS
- CI job execution limits: 20 minutes for each job
- Result: SUCCESS
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48756625957

The exact V9 HEAD passed CI. The overall V9 status remains PARTIAL because real historical encrypted fixtures, PyArrow-installed Parquet verification, and production acceptance are still not established.
