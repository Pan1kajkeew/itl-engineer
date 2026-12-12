# V12 CI Evidence

## V11 baseline
- Run #1303 / 48982801911
- Exact SHA: 157177bec2fffbb2ffb5d170e9c8f7cc1c074938
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS
- production-readonly-audit: SKIPPED (workflow gate did not select this branch)
- https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48982801911

## V12 run #1304 — failed intermediate
- Run ID: 48996108102
- SHA: e7ab3bebc63ebc8d2f94c62e609a2c177d2d26c9
- Result: FAILURE in python-tests.
- Cause: workflow regex was escaped incorrectly; dashboard script extraction returned zero scripts.
- This commit also confirmed research/** trigger fired.
- https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996108102

## V12 run #1305 — verified
- Run ID: 48996142484
- Exact SHA: 85a6c05620109616e8b4888feab26c9712671500
- Branch: research/dota2ty-v12-autonomous-engineering-loop-20261212
- Conclusion: SUCCESS
- python-tests: SUCCESS — 452 tests, 1 expected skip.
- parquet-pyarrow: SUCCESS — 452 tests executed.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED (branch/message gate; not a production audit).
- https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996142484

No production runtime was changed. A skipped production audit is not a PASS and does not establish a production filesystem inventory.
