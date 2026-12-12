# V12 Findings Register

| ID | Component | Severity | Finding | Evidence | Status |
|---|---|---|---|---|---|
| V12-F-001 | Workflow/CI | Medium | Push trigger omitted `research/**`; the V12 branch therefore had no workflow run after bootstrap commit. | `.github/workflows/dota2-ci.yml`; commit `0bd488be998fe4ee7236aedf915a13a3ba29889e`; commit workflow-runs query returned zero runs | FIXED — awaiting exact-head CI |
| V12-F-002 | Restore Journal | — | No new V12 defect confirmed yet; V11 fault-injection coverage exists but is not a V12 lock. | V11 exact-head CI #1303 | BASELINE_PENDING |

## V12-F-001 resolution
Added `research/**` to the push branch filters. The workflow path filter already includes `.github/workflows/dota2-ci.yml`, so this change should trigger CI on the V12 branch. Verify by checking a push run on the resulting exact HEAD; do not mark resolved until it exists and completes.

New findings must include reproduction, root cause, affected scope, severity and linked regression test or explicit reason no test is possible.
