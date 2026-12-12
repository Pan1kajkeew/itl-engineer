# V12 Changelog

## 2026-12-12 — V12 bootstrap
- Confirmed V11 exact-head CI #1303.
- Created V12 branch and Draft PR #114.
- Added engineering plan, board, quality-lock registry, findings register, test matrix, CI evidence, changelog, acceptance and blocked-items registers.

## V12-F-001 / V12-F-002
- Added missing research/** push filter.
- Corrected dashboard regex escaping after run #1304 exposed the issue.
- Exact-head run #1305 passed: 452 Python tests (1 expected skip), 452 PyArrow tests, container build.
- Locked only CI branch trigger component V12-016.

## V12-F-003
- Added missing/corrupt backup fault-injection cases for runtime_file, SQLite WAL and SHM participants.
- Await exact-head CI before marking the finding fixed or locking Restore Journal.
