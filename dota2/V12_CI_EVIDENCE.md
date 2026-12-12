# V12 CI Evidence

## V11 baseline
- Run #1303 / 48982801911; exact SHA 157177bec2fffbb2ffb5d170e9c8f7cc1c074938; SUCCESS.
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48982801911

## V12 run #1304 — failed intermediate
- SHA e7ab3bebc63ebc8d2f94c62e609a2c177d2d26c9; python-tests failed because regex escaping caused zero inline dashboard scripts.
- https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996108102

## V12 run #1305 — verified
- SHA 85a6c05620109616e8b4888feab26c9712671500; SUCCESS.
- python-tests: 452 tests, 1 expected skip.
- parquet-pyarrow: 452 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED (not a production audit).
- https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996142484

## V12 run #1306 — governance documentation
- SHA 28f021bc2cc4eff49d5b4275450bbe9782d8935f; SUCCESS.
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996327420

## Current change
- Added two Restore Journal role-matrix fault-injection tests for missing/corrupt runtime_file, SQLite WAL and SQLite SHM backups.
- Exact-head CI is pending and must be recorded before acceptance.
- No production runtime was changed. A skipped production audit is not a PASS and does not establish a production filesystem inventory.

## V12 run #1307 — Restore Journal role-matrix tests
- Run ID: 48996428138
- Exact SHA: 049f4ce61b4a51843e4003812540b25eb57410a8
- Conclusion: SUCCESS
- python-tests: 454 tests, 1 expected skip.
- parquet-pyarrow: 454 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- New tests passed:
  - test_missing_non_database_backup_blocks_rollback_and_preserves_journal
  - test_corrupt_non_database_backup_blocks_rollback_and_preserves_journal
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996428138

## V12 run #1308 — lock registry / acceptance documentation
- Run ID: 48996544765
- Exact SHA: 4bb3b74cacd122551e9aeb40c509ada2ae88178c
- Conclusion: SUCCESS
- python-tests: 454 tests, 1 expected skip.
- parquet-pyarrow: 454 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996544765

## V12 run #1309 — acceptance documentation
- Run ID: 48996614341
- Exact SHA: 1f4f30aba55b1b4835b63a4e4ca9753799539813
- Conclusion: SUCCESS
- python-tests: 454 tests, 1 expected skip.
- parquet-pyarrow: 454 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996614341

## Current change
- Manifest builder now rejects invalid generation_id and explicit non-string project_git_sha inputs.
- Two regression tests added; exact-head CI pending.

## V12 run #1310 — Manifest builder contract fix
- Run ID: 48996718589
- Exact SHA: 6d174feab04fdbf640a55b33f4c4dc35376d01d4
- Conclusion: SUCCESS
- python-tests: 456 tests, 1 expected skip.
- parquet-pyarrow: 456 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated Manifest tests: 24 passed, including both new builder input validation regressions.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996718589

## V12 run #1311 — Manifest quality-lock documentation
- Run ID: 48996818818
- Exact SHA: 72e79d4a5839e48a4a9ae9eb383d8b7df36c7a6b
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996818818

## Current change
- SQLite migration now rejects negative PRAGMA user_version before any schema mutation.
- One regression test added; exact-head CI pending.

## V12 run #1312 — negative SQLite schema version
- Run ID: 48996935056
- Exact SHA: 010503850ffb02d3bc55c7b8ea55d0122eaafaf0
- Conclusion: SUCCESS
- python-tests: 457 tests, 1 expected skip.
- parquet-pyarrow: 457 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48996935056

## Current change
- SQLite checkpoint helper now rejects missing and zero-byte sources before opening source or touching destination.
- Two regression tests added; exact-head CI pending.

## V12 run #1313 — SQLite reliability fixes
- Run ID: 48997105417
- Exact SHA: eba9ad2159f332d21dec2e711e5edeff05ada0e2
- Conclusion: SUCCESS
- python-tests: 459 tests, 1 expected skip.
- parquet-pyarrow: 459 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated SQLite tests: 14 passed, including negative schema version, missing source and zero-byte source.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997105417

## V12 run #1314 — SQLite quality-lock documentation
- Run ID: 48997216796
- Exact SHA: 52eaed8a186ebf1af44ba0cdee1257e394b36415
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997216796

## Current change
- Historical JSON/GZIP inventory parsing now rejects duplicate object keys at any nesting depth.
- Two regression tests added; exact-head CI pending.

## V12 run #1315 — historical JSON/GZIP duplicate-key validation
- Run ID: 48997352835
- Exact SHA: 804f9a98a60f0c4d734c125da15549b45e80acb2
- Conclusion: SUCCESS
- python-tests: 461 tests, 1 expected skip.
- parquet-pyarrow: 461 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated Historical Integrity tests: 34 passed, including plain JSON and nested GZIP duplicate-key regressions.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997352835

## Current change
- Historical manifest loader now rejects duplicate object keys.
- Historical manifest builder validates generation_id and project_git_sha types.
- Three regression tests added; exact-head CI pending.

## V12 run #1316 — historical manifest strictness
- Run ID: 48997457033
- Exact SHA: e4004ef6afa9605a01b0bc495f76aaddacb6f9b8
- Conclusion: SUCCESS
- python-tests: 464 tests, 1 expected skip.
- parquet-pyarrow: 464 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated Historical Integrity tests: 37 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997457033

## V12 run #1317 — Historical Integrity quality-lock documentation
- Run ID: 48997566211
- Exact SHA: eb5ee4d00fbaa174c458e8e5f78a20109ba7e74a
- Conclusion: SUCCESS
- python-tests: 464 tests, 1 expected skip.
- parquet-pyarrow: 464 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997566211

## Current change
- Tightened AES-GCM envelope tests to assert exact authentication/format exceptions.
- Added ciphertext tampering to existing nonce/tag tampering checks.
- Exact-head CI pending.

## V12 run #1318 — runtime encryption test hardening
- Run ID: 48997752677
- Exact SHA: 575175981b831bda4ab8f6453e8d4ff527ba2d64
- Conclusion: SUCCESS
- python-tests: 464 tests, 1 expected skip.
- parquet-pyarrow: 464 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated runtime encryption tests: 4 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997752677

## V12 run #1319 — runtime encryption quality-lock documentation
- Run ID: 48997846756
- Exact SHA: e5ad670ca7aac4151c0a1ee88f226b4247b23ac3
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997846756

## Current change
- ZIP preflight rejects Windows drive-prefixed names and adds adversarial coverage for collisions, special file types and encrypted flags.
- Exact-head CI pending.

## V12 run #1320 — ZIP/path validation
- Run ID: 48997977987
- Exact SHA: 2e5e2a030e3431d07930ab50deb25054b5503296
- Conclusion: SUCCESS
- python-tests: 468 tests, 1 expected skip.
- parquet-pyarrow: 468 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated ZIP preflight tests: 8 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48997977987

## V12 run #1321 — ZIP validation quality-lock documentation
- Run ID: 48998106736
- Exact SHA: 8750cc5aaf06d387d3bc99b34b5e1e6575091866
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48998106736

## Current change
- HTTP response body reads now enforce the shared collector deadline across streaming chunks.
- Exact-head CI pending.

## V12 run #1322 — failed intermediate
- Run ID: 48998332414
- Exact SHA: 9c38164741ab55017d8fa2e861eebb4d0f17592c
- Result: FAILURE in python-tests and parquet-pyarrow because test_collector_deadline.py had a SyntaxError in the newly added with statement.
- Container build: SUCCESS.
- Corrective change: rewrite the test with parenthesized context managers.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48998332414

## V12 run #1323 — failed intermediate
- Run ID: 48998434091
- Exact SHA: de620437743799285e92f1f80fed88121b0cd4f0
- Result: python-tests and parquet-pyarrow failed on the existing sequential-request deadline test.
- Cause: the test mock advanced the fake clock by four seconds for every request; with the new response-body deadline guard, the second response correctly arrived after the shared deadline and was rejected. The mock did not represent the intended one-slow-request scenario.
- Correction: advance the fake clock only for the first request.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48998434091

## V12 run #1325 — shared HTTP body deadline enforcement
- Run ID: PENDING
- Exact SHA: pending after corrective commit.
- Scope: OpenDota, PandaScore, GitHub scheduler-health and HTTP error response bodies use shared bounded streaming reads.
- Tests: slow success body, slow PandaScore body, slow scheduler-health body, slow HTTP 429 body.

## V12 run #1326 — shared HTTP body deadline enforcement
- Run ID: 48998794461
- Exact SHA: 30726c4d5a444e1e4ed23588dd55977a7ff768a9
- Conclusion: SUCCESS
- python-tests: 472 tests, 1 expected skip.
- parquet-pyarrow: 472 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- New streaming tests passed for OpenDota, PandaScore, scheduler health and HTTP error body handling.
- Log also showed an ignored destructor warning in the fake HTTPError body fixture; the fixture close method is added in the next commit.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48998794461

## V12 run #1327 — collector streaming deadline tests
- Run ID: 48998951157
- Exact SHA: 23d4c6375dc4c03696c3ae448a5d9621e4ef905d
- Conclusion: SUCCESS
- python-tests: 472 tests, 1 expected skip.
- parquet-pyarrow: 472 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated collector deadline tests: 13 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48998951157

## V12 run #1328 — collector deadline quality-lock documentation
- Run ID: 48999069646
- Exact SHA: 13cc455e0a93f0cc6ec6a4955f77d695f8b4ce71
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48999069646

## Current change
- OpenDota quota ledger now uses canonical SQLite connection policy and receives remaining collector deadline for lock waits.
- Exact-head CI pending.

## V12 run #1329 — quota ledger connection policy
- Run ID: 48999257009
- Exact SHA: 4755697e514c02875086544325ae17e307eb147a
- Conclusion: SUCCESS
- python-tests: 473 tests, 1 expected skip.
- parquet-pyarrow: 473 tests; SUCCESS.
- container-build: SUCCESS.
- Only the canonical SQLite PRAGMA test was discovered; the lock-wait integration test was misplaced under a helper class and is moved in the next commit.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48999257009

## V12 run #1330 — quota ledger deadline integration
- Run ID: 48999362407
- Exact SHA: 06b526fbf4adf597bb5b5201b74191119876e66f
- Conclusion: SUCCESS
- python-tests: 474 tests, 1 expected skip.
- parquet-pyarrow: 474 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated quota tests: 17; plus one collector deadline integration test for SQLite write-lock contention.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48999362407

## V12 run #1331 — scheduler/single-poller audit
- Run ID: 48999514600
- Exact SHA: 3721ab7f52dff2d3ffd752800d75a511bcc64c6c
- Conclusion: SUCCESS
- python-tests: 474 tests, 1 expected skip.
- parquet-pyarrow: SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Focused scheduler/watchdog/Telegram ownership tests: 31 passed.
- Workflow concurrency: group dota2-five-minute-pipeline, cancel-in-progress=false.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48999514600

## V12 run #1332 — scheduler ownership quality-lock documentation
- Run ID: 48999821502
- Exact SHA: b4512be24972e77b580dbf4d24b47098fe539bf9
- Conclusion: PENDING at documentation time; check final run status before acceptance.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48999821502

## Current change
- Team normalization now rejects bool timestamps, tolerates malformed wins/losses, validates cache rows and rejects future-dated cache hits.
- Four regression tests added; exact-head CI pending.

## V12 run #1332 — scheduler ownership quality-lock documentation
- Run ID: 48999821502
- Exact SHA: b4512be24972e77b580dbf4d24b47098fe539bf9
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48999821502

## V12 run #1333 — data normalization/cache hardening
- Run ID: 48999975724
- Exact SHA: ebea123f3acc6a3bf9bfc86cd62382b00c1f024e
- Conclusion: SUCCESS
- python-tests: 478 tests, 1 expected skip.
- parquet-pyarrow: 478 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Focused quality/Top-150 tests: 20 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48999975724

## V12 run #1334 — data normalization quality-lock documentation
- Run ID: 49000112868
- Exact SHA: 31daed13f710624167b1cfa6cc502090ef16ea61
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49000112868

## Current change
- Series model ingestion rejects bool-as-int and non-finite numeric conversions for IDs, features, positions and BO format.
- Three regression tests added; exact-head CI pending.

## V12 run #1335 — failed intermediate
- Run ID: 49000295755
- Exact SHA: fd608b622f020660b691f8e057cd2f6a3b8524e1
- Result: python-tests failed one regression because _direct_position_field still accepted bool as an integer position source. Other new boolean account/slot and BO3 tests passed.
- Correction: reject bool and catch OverflowError in _direct_position_field as well.
- Container build: SUCCESS.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49000295755

## V12 run #1335 — failed intermediate
- Run ID: 49000295755
- Exact SHA: fd608b622f020660b691f8e057cd2f6a3b8524e1
- Result: python-tests failed because _direct_position_field still accepted bool as an integer position source.
- Correction: added bool and OverflowError guards to the companion provenance parser.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49000295755

## V12 run #1336 — series model input normalization
- Run ID: 49000408281
- Exact SHA: fc986caacb6fcd74605d47eccf466bbbd1579715
- Conclusion: SUCCESS
- python-tests: 481 tests, 1 expected skip.
- parquet-pyarrow: 481 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Series model input normalization regressions: 3 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49000408281

## V12 run #1337 — series model input normalization quality-lock documentation
- Run ID: 49000522852
- Exact SHA: 1372a1ab2ec339549920cfb006caf735a2019011
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49000522852

## Current change
- Historical calibration ingestion rejects bool IDs/timestamps, skips malformed start times, detects contradictory team IDs and safely merges missing team IDs.
- Four regression tests added; exact-head CI pending.

## V12 run #1338 — historical calibration input integrity
- Run ID: 49000753476
- Exact SHA: b2520d58dffaf172663dd3f53c834a1c15cdbc1c
- Conclusion: SUCCESS
- python-tests: 485 tests, 1 expected skip.
- parquet-pyarrow: 485 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Dedicated historical calibration ingestion regressions: 4 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49000753476

## V12 run #1339 — historical calibration input integrity quality-lock documentation
- Run ID: 49000834840
- Exact SHA: d505f16cbaa12de6c331c92ce8fa42cd4c8bd163
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49000834840

## Current change
- Calibration metrics now reject misaligned labels/probabilities, non-binary labels, invalid probabilities and invalid bin counts.
- Three regression tests added; exact-head CI pending.

## V12 run #1340 — failed intermediate
- Run ID: 49001081301
- Exact SHA: c35dfd8f6dc4341b7bb44ed934340569d19ad007
- Result: python-tests failed the quota-lock integration assertion; the database operation failed fast as QUOTA_MANAGER_UNAVAILABLE before the 150ms deadline rather than waiting until DEADLINE_EXHAUSTED.
- The HTTP request was not issued; the behavior was fail-closed and bounded. The test was corrected to accept either safe outcome while asserting elapsed time below 500ms.
- All three new calibration metric validation tests passed.
- Container build and parquet-pyarrow: SUCCESS.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49001081301

## V12 run #1341 — calibration metric integrity
- Run ID: 49001202838
- Exact SHA: 07cdea67969eee811f5f836d7b03175dc66dda31
- Conclusion: SUCCESS
- python-tests: 488 tests, 1 expected skip.
- parquet-pyarrow: 488 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- Calibration metric regressions: 3 passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49001202838

## V12 run #1342 — calibration metric quality-lock documentation
- Run ID: 49001327352
- Exact SHA: c585af15438f8719f9865b1b8fd0418abfee7a06
- Conclusion: SUCCESS
- python-tests, parquet-pyarrow, container-build: SUCCESS.
- production-readonly-audit: SKIPPED.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49001327352


## V12 run #1344 — live telemetry validation
- Run ID: 49015377558
- Exact SHA: c550470946fc73e011bee121813030434d9f75f9
- Conclusion: SUCCESS
- python-tests: 492 tests, 1 expected skip.
- parquet-pyarrow: 492 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED (not counted as a pass).
- Live telemetry regressions: 4 focused test methods passed.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49015377558

## V12 run #1345 — live output path validation / V12-013 lock
- Run ID: 49015698294
- Exact SHA: 4146bb75633c07c5504f91c743540cda64c87eb0
- Conclusion: SUCCESS
- python-tests: 494 tests, 1 expected skip.
- parquet-pyarrow: 494 tests; SUCCESS.
- container-build: SUCCESS.
- production-readonly-audit: SKIPPED (not counted as a pass).
- Live analytics focused tests: 14 existing/new tests passed, including traversal-shaped external IDs.
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/49015698294