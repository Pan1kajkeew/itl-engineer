# V12 Findings Register

| ID | Component | Severity | Finding | Evidence | Status |
|---|---|---|---|---|---|
| V12-F-001 | Workflow/CI | Medium | Push trigger omitted research/**; initial V12 bootstrap received no workflow run. | Bootstrap SHA 0bd488be998fe4ee7236aedf915a13a3ba29889e; run query returned zero | FIXED + VERIFIED by run #1305 |
| V12-F-002 | Workflow/CI | Medium | First trigger-fix commit escaped dashboard script regex incorrectly, so static validation found zero inline scripts. | Run #1304 failed: “Expected one inline dashboard script, got 0” | FIXED + VERIFIED by run #1305 |
| V12-F-003 | Restore Journal | Medium | Existing corrupt/missing backup tests exercise the database participant; explicit role-matrix coverage for runtime_file and sqlite_sidecar backup loss/corruption is absent. This is a test-coverage gap, not a confirmed implementation defect. | 41 dedicated DurableRestoreJournalTests reviewed; only database-specific corrupt/missing backup cases found | OPEN |

## Resolutions
- V12-F-001: added research/** to push branch filters; run #1305 proves trigger works.
- V12-F-002: restored the Python regex word-boundary expression to one backslash; run #1305 passed dashboard JavaScript validation.

## Next action
Extend Restore Journal fault-injection coverage for missing and corrupted backups across participant roles. Do not treat the gap as a proven code defect unless a reproducer demonstrates one.
