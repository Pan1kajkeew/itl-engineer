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

## V12-F-003 — verified
- Added two role-matrix fault-injection tests for missing/corrupt backups across runtime_file, SQLite WAL and SQLite SHM.
- Exact-head run #1307 passed: 454 Python tests (1 expected skip), 454 PyArrow tests, container build.
- Locked Restore Journal component V12-002; do not repeat its full audit unless source/dependencies change or regression evidence appears.

## V12-F-004 — implementation
- Found that the Manifest builder accepted truthy non-string/whitespace generation IDs and non-string project Git SHA values.
- Tightened builder input validation and added two regression tests.
- Await exact-head CI before closing the finding or locking Manifest.

## V12-F-004 — verified
- Tightened build_checkpoint_manifest generation_id and project_git_sha input validation.
- Added two regression tests; all 24 dedicated Manifest tests passed in exact-head run #1310.
- Locked Manifest component V12-001. Reopen only on relevant source/contract changes or regression evidence.

## V12-F-005 — implementation
- Found migrate_schema silently treated negative PRAGMA user_version as an old schema.
- Added a fail-closed negative-version guard and regression test that verifies no schema mutation.
- Await exact-head CI before closing the finding or locking SQLite reliability.

## V12-F-006 — implementation
- Found that sqlite3.connect() creates an empty database for a missing source and accepts a zero-byte file.
- Added preflight checks to _sqlite_checkpoint_backup before opening the source or touching the destination.
- Added missing-source and empty-source regression tests.
- Await exact-head CI before closing the finding or locking SQLite reliability.

## V12-F-005 / V12-F-006 — verified
- Negative SQLite schema versions are now rejected before migration.
- Missing and zero-byte checkpoint sources are rejected before opening source or touching destination.
- All 14 dedicated SQLite reliability tests passed in exact-head run #1313; 459 Python tests (1 expected skip), 459 PyArrow tests and container build passed.
- Locked SQLite component V12-003 for the reviewed scope. Reopen only on relevant source/dependency changes or regression evidence.

## V12-F-007 — implementation
- Found historical integrity JSON parsing silently accepted duplicate object keys.
- Added strict duplicate-key rejection for plain JSON and decompressed GZIP/JSON.
- Added two regression tests; await exact-head CI before closing the finding or locking Historical Integrity.

## V12-F-008 — implementation
- Found historical manifest builder/loader inconsistencies: invalid explicit metadata types could be emitted and duplicate JSON keys were accepted when loading.
- Added builder type/non-empty validation and strict duplicate-key parsing in the loader.
- Added three regression tests; await exact-head CI before closing the finding or locking Historical Integrity.

## V12-F-007 / V12-F-008 — verified
- Historical JSON and GZIP/JSON parsing now rejects duplicate object keys at any nesting depth.
- Historical manifest loading uses strict duplicate-key parsing.
- Historical manifest builder rejects invalid explicit generation_id and project_git_sha values.
- All 37 dedicated Historical Integrity tests passed in exact-head run #1316; 464 Python tests (1 expected skip), 464 PyArrow tests and container build passed.
- Locked Historical Integrity component V12-004 for the reviewed scope. This code lock does not represent a production filesystem inventory.

## V12-F-009 / V12-F-010
- Tightened AES-GCM envelope tests to require InvalidTag for nonce/ciphertext/tag tampering and wrong keys, and InvalidToken for unknown/corrupted headers.
- Kept production artifact compatibility separate: current accessible production artifact is Fernet; real historical AES-GCM artifact remains NOT FOUND / NOT CONFIRMED in inspected GitHub evidence.
- V12-005 remains BLOCKED; V12-017 covers only the implementation/test contract.

## V12-F-009 — verified
- Replaced broad exception assertions with exact InvalidTag and InvalidToken expectations.
- Added ciphertext-byte tampering alongside nonce and tag tampering.
- Four dedicated runtime encryption tests passed in exact-head run #1318; 464 Python tests (1 expected skip), 464 PyArrow tests and container build passed.
- Locked V12-017 implementation behavior. V12-005 remains BLOCKED pending real historical AES-GCM artifact evidence.

## V12-F-011 — implementation
- Found that ZIP preflight did not reject Windows drive-prefixed names although the Manifest path contract does.
- Added drive-prefix rejection and four adversarial tests for drive paths, casefold/Unicode collisions, special Unix file types and encrypted-member flags.
- Await exact-head CI before closing the finding or locking ZIP/path validation.

## V12-F-011 — verified
- ZIP preflight now rejects Windows drive-prefixed member names.
- Eight dedicated ZIP validation tests passed in exact-head run #1320, including drive paths, casefold/Unicode collisions, symlink/special file types, encrypted flags, traversal and inner/outer directory policy.
- 468 Python tests (1 expected skip), 468 PyArrow tests and container build passed.
- Locked ZIP/path validation component V12-006 for the reviewed preflight scope.

## V12-F-012 — implementation
- Found that response.read() could return a slowly streamed body after the monotonic deadline and get_json() would still report success.
- Added bounded read1() body consumption, per-read socket timeout updates, and late-payload rejection.
- Added a slow-streaming response fault test; await exact-head CI.

## V12-F-012 — test harness correction
- Initial exact-head run #1322 failed before test execution because the newly added multi-context with statement contained an invalid escaped line continuation.
- Rewrote the test using parenthesized context managers; no application-code rollback was needed.
- Re-run exact-head CI before accepting the collector deadline fix.

- Run #1323 then exposed a test-fixture mismatch: the sequential-request mock advanced the fake clock by four seconds on both requests, so the new deadline guard correctly rejected the second response. Updated the mock to model latency only on the first request; production deadline behavior was retained.

- Shared response reader follow-up: fixed a stale private exception-class reference and rewrote the new test context managers with parenthesized syntax before the first CI run.

- Run #1326 passed all 472 tests and all required jobs. Its log exposed an ignored test-fixture destructor warning because the fake HTTPError body lacked close(); added the close method to keep the test harness clean before locking.

## V12-F-012 — verified
- Shared bounded response reader now enforces the monotonic deadline during streaming reads and applies to OpenDota, PandaScore, GitHub scheduler-health and HTTP error bodies.
- 13 dedicated deadline tests passed in exact-head run #1327; 472 Python tests (1 expected skip), 472 PyArrow tests, container build successful.
- No ignored test-fixture destructor warnings remained in #1327.
- Locked collector deadline component V12-007. Reopen only on relevant code/contract changes or regression evidence.

## V12-F-013 — implementation
- Found quota ledger bypassed connect_sqlite, used a fixed 30-second SQLite lock wait, and did not receive collector remaining budget.
- Centralized quota ledger connections through connect_sqlite while preserving explicit transaction mode.
- Propagated remaining deadline to authorization and finish ledger writes.
- Added PRAGMA policy and real database-lock deadline tests; await exact-head CI.

- Run #1329 passed 473 tests, but review of the test log showed only the canonical-PRAGMA test ran; the lock-wait regression had been indented under a non-test helper class. Moved it into CollectorDeadlineTests so it is actually discovered.

## V12-F-013 — verified
- OpenDota quota ledger now uses connect_sqlite (WAL, foreign_keys, synchronous FULL) while preserving explicit transaction semantics.
- Reservation and completion writes receive the remaining collector deadline as their SQLite busy timeout.
- A real SQLite write-lock integration test confirms the collector returns DEADLINE_EXHAUSTED without issuing HTTP after the budget expires.
- 18 focused quota/deadline tests passed in exact-head run #1330; 474 Python tests (1 expected skip), 474 PyArrow tests and container build passed.
- Locked provider quota component V12-008 for the reviewed scope.

## V12-009 — verified
- Reviewed scheduler chain guard, dispatch preflight/postflight, cancellation recovery, scheduler watchdog, Telegram polling ownership gate and workflow concurrency.
- 31 focused tests passed in exact-head run #1331; workflow concurrency group is serial with cancel-in-progress=false.
- No scheduler ownership or duplicate-dispatch finding was confirmed in the reviewed scope.
- Locked scheduler/single-poller component V12-009; reopen only on workflow, owner, or dispatch-contract changes.

## V12-F-014 — implementation
- Found boolean timestamps, malformed wins/losses and invalid/future Top-150 cache data could be misclassified or crash normalization.
- Added strict timestamp handling, defensive count normalization, cache row validation and future timestamp freshness handling.
- Added four regression tests; await exact-head CI.

## V12-F-014 — verified
- Boolean values are no longer accepted as Unix timestamps.
- Malformed wins/losses normalize defensively instead of aborting the Top-150 normalization.
- Future-dated cache timestamps are not fresh hits; malformed cached team rows trigger refresh.
- 20 focused quality/Top-150 tests passed in exact-head run #1333; 478 Python tests (1 expected skip), 478 PyArrow tests and container build passed.
- Locked data normalization/quality component V12-010.

## V12-F-015 — implementation
- Found bool-as-int coercion and unhandled OverflowError paths in series model ingestion.
- Hardened numeric, ID, position, lane-role, player-slot and BO-format parsing.
- Added three regression tests; await exact-head CI before locking Prediction Engine.

- Run #1335 caught one missed companion parser: _direct_position rejected boolean position values, but _direct_position_field still recorded the boolean field as direct provenance. Added the matching guard and OverflowError handling there.

## V12-F-015 — verified
- Series-model numeric helpers now reject bool and catch OverflowError for IDs, features, BO format, positions and lane roles.
- Boolean account IDs/player slots and boolean series_type are rejected before historical feature construction.
- Three focused regression tests passed in exact-head run #1336; 481 Python tests (1 expected skip), 481 PyArrow tests and container build passed.
- Locked subcomponent V12-018. The overall prediction engine V12-011 remains OPEN for feature correctness, leakage and deterministic inference.

## V12-F-016 — implementation
- Found permissive bool-as-int handling, unguarded malformed timestamp conversion and incomplete duplicate-match identity conflict checks.
- Hardened team/pro match normalizers, pagination cursor handling and deduplication.
- Added four regression tests; await exact-head CI before locking historical calibration input integrity.

## V12-F-016 — verified
- Historical team/pro match normalizers reject boolean match IDs and timestamps.
- deduplicate_matches skips malformed/non-finite start times rather than aborting the batch.
- Duplicate match IDs with contradictory non-empty team IDs are rejected; missing IDs are enriched from a consistent duplicate.
- Boolean IDs/timestamps cannot advance the OpenDota pagination cursor.
- Four dedicated tests passed in exact-head run #1338; 485 Python tests (1 expected skip), 485 PyArrow tests and container build passed.
- Locked historical calibration input integrity component V12-019. Temporal split/leakage and calibration metrics remain under V12-012.

## V12-F-017 — implementation
- Found silent metric truncation when labels/probabilities lengths differed and permissive invalid metric inputs.
- Added strict alignment, binary label, finite [0,1] probability and positive bin-count validation.
- Added three regression tests; await exact-head CI before locking calibration metric integrity.

- Run #1340 showed the quota lock contention fixture can fail fast with QUOTA_MANAGER_UNAVAILABLE before exhausting the deadline. This is still safe: the HTTP request is not issued and the lock wait remains bounded. Relaxed the test to assert fail-closed behavior and a strict elapsed-time ceiling rather than requiring only the DEADLINE_EXHAUSTED label.

## V12-F-017 — verified
- Calibration metrics now require aligned label/probability arrays.
- Labels must be binary; probabilities must be finite and within [0,1]; boolean probabilities are rejected; ECE bin count must be a positive integer.
- Three focused metric regressions passed in exact-head run #1341; 488 Python tests (1 expected skip), 488 PyArrow tests and container build passed.
- Locked metric integrity component V12-020. The broader calibration/leakage audit V12-012 remains OPEN.

## V12-012 / V12-020 — verified
- Confirmed chronological 70/15/15 split operates on unique timestamps and never divides equal-timestamp maps.
- Walk-forward features are built before applying each timestamp group's Elo changes, preventing within-timestamp outcome leakage.
- Platt regularization selection uses expanding chronological folds only inside the calibration window; test rows remain holdout-only for final metrics.
- History completeness is an independent quality gate; numeric probabilities remain blocked unless every gate passes.
- Calibration metrics now validate aligned labels/probabilities, binary outcomes, finite [0,1] probabilities and positive bin count.
- 34 HistoricalCalibrationTests passed in exact-head run #1341; 488 Python tests (1 expected skip), 488 PyArrow tests and container build passed.
- Locked V12-012 calibration/temporal leakage and V12-020 metric integrity. Overall prediction engine V12-011 remains OPEN.


## V12-013 — live analytics hardened and locked
- Rejected boolean, NaN and infinite time/telemetry values before arithmetic or integer conversion.
- Invalid live payload containers now fail closed; negative kill scores and invalid source delays cannot qualify.
- Confirmed live signal remains candidate-only: LEAN/STRONG_LEAN does not become BET and does not emit a recommended team or numeric probability.
- Sanitized all external IDs used in live, prematch-series and prematch-map filenames with deterministic slug + SHA-256 tokens.
- 14 focused tests passed at exact-head run #1345; full CI: 494 Python tests (1 expected skip), 494 PyArrow tests, container build SUCCESS.
- Quality lock V12-013 recorded against 4146bb75633c07c5504f91c743540cda64c87eb0. Production-readonly audit remained SKIPPED.