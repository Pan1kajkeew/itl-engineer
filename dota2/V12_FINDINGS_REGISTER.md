# V12 Findings Register

| ID | Component | Severity | Finding | Evidence | Status |
|---|---|---|---|---|---|
| V12-F-001 | Workflow/CI | Medium | Push trigger omitted research/**; initial V12 bootstrap received no workflow run. | Bootstrap SHA 0bd488be998fe4ee7236a6d... | FIXED + VERIFIED by run #1305 |
| V12-F-002 | Workflow/CI | Medium | First trigger-fix commit escaped dashboard script regex incorrectly. | Run #1304: “Expected one inline dashboard script, got 0” | FIXED + VERIFIED by run #1305 |
| V12-F-003 | Restore Journal | Medium | Missing/corrupt backup coverage did not explicitly exercise runtime_file and SQLite sidecar participants. | 41 prior dedicated tests had database-only corrupt/missing backup cases | FIX IMPLEMENTED; awaiting exact-head CI |

## V12-F-003 implementation
Added two role-matrix fault-injection tests covering:
- runtime_file backup missing and corrupted;
- SQLite -wal backup missing and corrupted;
- SQLite -shm backup missing and corrupted.

Each case interrupts a restore after install, corrupts or removes the selected backup, invokes recovery, and verifies fail-closed behavior, retained journal, and no false rollback success. This is a test-coverage improvement; no implementation defect has yet been proven.

## Workflow findings
- V12-F-001: added research/** to push branch filters; run #1305 proves trigger works.
- V12-F-002: restored the Python regex word-boundary expression to one backslash; run #1305 passed dashboard JavaScript validation.
