# V12 Changelog

## 2026-12-12 — V12 bootstrap
- Confirmed V11 exact-head CI run #1303 success at SHA 157177bec2fffbb2ffb5d170e9c8f7cc1c074938.
- Created V12 working branch from that exact V11 head.
- Added engineering plan, board, quality-lock registry, findings register, test matrix, CI evidence, changelog, acceptance and blocked-items registers.
- Created Draft PR #114 against the V11 branch.

## 2026-12-12 — V12-F-001 / V12-F-002
- Found missing research/** push filter; added it.
- First workflow revision had a regex escaping regression; run #1304 exposed it.
- Corrected the regex.
- Exact-head run #1305 passed: 452 Python tests (1 expected skip), 452 PyArrow tests, container build.
- Locked only the CI branch-trigger component (V12-016). No other component is locked.

## Next
- Add role-matrix missing/corrupt backup fault-injection tests for Restore Journal.
