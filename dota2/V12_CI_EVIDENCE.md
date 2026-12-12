# V12 CI Evidence

## V11 baseline run
- Workflow: Dota 2 Intelligence CI
- Run: #1303 / 48982801911
- Exact SHA: 157177bec2fffbb2ffb5d170e9c8f7cc1c074938
- Branch: fix/dota2ty-v11-manifest-generation-integrity-20261212
- Conclusion: SUCCESS
- Jobs:
  - python-tests: SUCCESS
  - parquet-pyarrow: SUCCESS
  - container-build: SUCCESS
  - production-readonly-audit: SKIPPED (workflow gate did not select this branch)
- Interpretation: CI validation succeeded for the listed jobs. The skipped production audit is not a pass and no production filesystem scan is implied.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48982801911

V12 CI evidence will be appended with exact HEAD SHA, run ID, each job conclusion, test counts and skip reasons. A pending run is not PASS. A skipped mandatory job is not PASS.
