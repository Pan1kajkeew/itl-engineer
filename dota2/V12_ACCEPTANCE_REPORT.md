# V12 Acceptance Report

## Current result: IN PROGRESS

### Completed
- [x] V11 exact-head CI run #1303 succeeded.
- [x] V12 branch created from the verified V11 head.
- [x] Draft PR #114 created against the V11 branch.
- [x] Nine initial engineering governance documents committed.
- [x] Found and fixed missing research/** push trigger.
- [x] Found and fixed regex escaping regression in the workflow.
- [x] V12 exact-head run #1305 succeeded: python-tests (452, one expected skip), parquet-pyarrow (452), container-build.
- [x] V12 exact-head run #1307 succeeded: python-tests (454, one expected skip), parquet-pyarrow (454), container-build.
- [x] V12-002 Restore Journal PASS_LOCKED; V12-016 CI branch trigger PASS_LOCKED.
- [x] V12-001 Manifest semantic validation PASS_LOCKED after builder/validator contract fix.
- [x] V12-003 SQLite reliability PASS_LOCKED for connection policy, migrations and checkpoint backup creation.
- [x] V12-004 Historical integrity / inventory PASS_LOCKED for JSON/GZIP, manifest loading/building and supported inventory parsers.
- [x] V12-006 ZIP/path validation PASS_LOCKED for archive preflight and path metadata checks.
- [x] V12-016 GitHub Actions branch trigger set to PASS_LOCKED.

### Completed
- [x] Restore Journal role-matrix backup fault injection (V12-F-003); V12-002 is PASS_LOCKED after 43 dedicated tests passed.

### In progress
- [x] V12-001 Manifest builder contract fix; 24 dedicated tests pass and component is PASS_LOCKED.

### In progress
- [x] V12-003 negative schema-version guard; verified by run #1312.
- [x] V12-003 missing/zero-byte checkpoint source guard; 14 dedicated SQLite tests pass and component is PASS_LOCKED.
- [x] V12-004 historical JSON/GZIP duplicate-key rejection; verified by run #1315.
- [x] V12-004 manifest loader/builder strictness; 37 dedicated tests pass and component is PASS_LOCKED.
- [x] V12-017 encryption envelope test hardening; 4 dedicated tests pass and component is PASS_LOCKED.
- [x] V12-006 ZIP drive-prefix guard and adversarial matrix; 8 dedicated tests pass and component is PASS_LOCKED.
- [x] V12-007 streaming HTTP response deadline fix; 13 dedicated tests pass and component is PASS_LOCKED.
- [x] V12-008 quota ledger connection/deadline fix; 17 quota tests and lock-wait integration pass; component is PASS_LOCKED.
- [x] V12-010 data normalization/cache validation; 20 focused tests pass and component is PASS_LOCKED.
- [x] V12-018 series-model input normalization; 3 dedicated regressions pass and subcomponent is PASS_LOCKED.
- [ ] V12-011 overall prediction engine feature correctness/leakage/inference audit remains OPEN.
- [x] V12-019 historical calibration input integrity; 4 dedicated ingestion tests pass and component is PASS_LOCKED.
- [x] V12-020 calibration metric input validation; 3 dedicated tests pass and component is PASS_LOCKED.
- [ ] Remaining V12 component audits and additional locks.
- [ ] P0 data-integrity/recovery audit.
- [ ] Full V12 acceptance and review.

### Blocked
- [ ] V12-005 real historical AES-GCM production artifact compatibility: NOT VERIFIED; current accessible production artifact is Fernet. No VDS scan under GitHub-only boundary.

### Completed
- [x] V12-017 runtime encryption envelope implementation PASS_LOCKED; synthetic AES-GCM/Fernet code tests passed. This does not close V12-005 production artifact compatibility.
- [x] V12-012 calibration/temporal leakage audit PASS_LOCKED. Overall prediction engine V12-011 remains OPEN.
- [x] V12-008 OpenDota quota manager PASS_LOCKED for canonical SQLite policy, bounded reservation lock waits and budget accounting.
- [x] V12-009 scheduler/single-poller PASS_LOCKED for dispatch ownership, duplicate suppression, watchdog and workflow serialization.
- [x] V12-010 data normalization/quality PASS_LOCKED for timestamps, Top-150 counts and cache integrity.
- [x] V12-018 series model input normalization PASS_LOCKED; broader prediction engine remains OPEN.
- [x] V12-019 historical calibration input integrity PASS_LOCKED; V12-012 temporal calibration/leakage audit is independently PASS_LOCKED.
- [x] V12-020 calibration metric integrity PASS_LOCKED.
- [x] V12-012 calibration/temporal leakage audit PASS_LOCKED for chronological split, walk-forward feature, CV and holdout evaluation contract.
- [x] V12-007 collector execution deadlines PASS_LOCKED for bounded streaming reads across OpenDota, PandaScore and scheduler health.

### Scope boundary
GitHub-only. No VDS/SSH, production mutation, deployment or secret access. Production filesystem inventory remains out of scope. The production-readonly-audit job was skipped and is not represented as a successful audit.

## V12 run #1324 — collector deadline test fixture correction
- Run ID: 48998526199
- Exact SHA: b5587c8912994f60547166bf2d272b3c268ae183
- Conclusion: SUCCESS
- python-tests: 469 tests, 1 expected skip.
- parquet-pyarrow: 469 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48998526199

## Historical iteration — collector response deadlines
- Bounded streaming response reader now shared by OpenDota, PandaScore and scheduler health, including HTTP error bodies.
- Three additional deadline regression tests were added; subsequent exact-head run #1327 verified the change and V12-007 is now PASS_LOCKED.

## V12-011 — prediction state cutoff
- Reproduced that a result after `training_end` changed the map inference state while leaving the training window unchanged.
- `build_walk_forward_features()` now excludes post-cutoff matches before updating Elo/form state.
- Added `test_matches_after_training_end_do_not_change_latest_prediction_state`.
- Reproduced a conflicting duplicate series observation being silently selected as the first map; duplicates also contaminated future player history.
- Series examples now collapse equivalent observations and discard all observations for a match ID with conflicting series/time/player evidence.
- Added `test_build_series_examples_rejects_conflicting_duplicate_match_observations`.
- Both regression tests failed on the original code and pass after the fixes. Final local runs: 522 tests with one expected optional-PyArrow skip, and 522 tests with PyArrow enabled; both passed.
- `python3 -m compileall -q dota2`, dashboard contract/`node --check`, Docker build, `git diff --check`, and quality registry JSON parsing passed.
- Exact-head CI for the feature branch has not run yet. V12-011 remains OPEN pending CI and the wider feature/determinism audit.
- Feature branch: `research/dota2ty-v12-prediction-audit-20261213`; parent V12 SHA: `3b9335ac601bd4b6620b888caefd6ca19fce7ade`.

## V12-013 — Live analytics PASS_LOCKED
- Live telemetry now rejects boolean and non-finite values before numeric operations; negative kill scores and malformed source delay fail closed.
- Malformed matches payloads are ignored safely instead of aborting the live poll.
- Live/prematch/premap output filenames no longer interpolate raw external identifiers; path-confinement test verifies live checkpoint stays under OUTPUT_DIR/live.
- 14 focused tests passed. Exact-head run #1345: 494 Python tests (1 expected skip), 494 PyArrow tests, container build SUCCESS.
- Production-readonly-audit: SKIPPED; no production filesystem or VDS audit is claimed.
- Exact SHA: 4146bb75633c07c5504f91c743540cda64c87eb0. PR #114 remains Draft and unmerged.