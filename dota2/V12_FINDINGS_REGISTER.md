# V12 Findings Register

No new V12 code-level finding has been confirmed yet. This is an initial register, not a clean-audit declaration.

| ID | Component | Severity | Finding | Evidence | Status |
|---|---|---|---|---|---|
| V12-F-001 | Workflow/CI | Medium | PR-trigger filter only targets base branch main; V11 PR base is V10 branch, so exact-head push CI is the available evidence path for this chain. | .github/workflows/dota2-ci.yml to be re-audited in V12 | INVESTIGATING |
| V12-F-002 | Restore Journal | — | No new V12 finding recorded; V11 fault-injection coverage exists but is not yet a V12 lock. | V11 exact-head CI #1303 | BASELINE_PENDING |

New findings must include reproduction, root cause, affected scope, severity and linked regression test or explicit reason no test is possible.
