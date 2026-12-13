# V12 Engineering Board

Statuses: OPEN, INVESTIGATING, REPRODUCED, FIXING, TESTING, CI_VALIDATION, PASS_LOCKED, BLOCKED, REOPENED.

| ID | Component | Priority | Status | Current evidence / next action |
|---|---|---:|---|---|
| V12-001 | Manifest semantic validation | P0 | PASS_LOCKED | Builder/validator metadata contract fixed; 24 dedicated tests pass; exact-head run #1310 |
| V12-002 | Restore Journal / rollback | P0 | PASS_LOCKED | 43 dedicated tests passed; role-matrix covers runtime_file, SQLite WAL and SHM missing/corrupt backups; exact-head run #1307 |
| V12-003 | SQLite reliability | P0 | PASS_LOCKED | 14 dedicated tests cover connection policy, migrations, backup API, negative schema version and missing/empty checkpoint source; exact-head run #1313 |
| V12-004 | Historical integrity / inventory | P0 | PASS_LOCKED | 37 dedicated tests; strict JSON/GZIP duplicate-key rejection and manifest metadata validation; exact-head run #1316 |
| V12-005 | Production backup format compatibility | P0 | BLOCKED | Current accessible production artifacts are Fernet; real historical AES-GCM artifact not confirmed; GitHub-only scope excludes VDS scan |
| V12-006 | ZIP and path validation | P0 | PASS_LOCKED | 8 dedicated ZIP preflight tests; drive paths, collisions, symlink, special files, encrypted flags; exact-head run #1320 |
| V12-007 | Collector deadlines | P1 | PASS_LOCKED | 13 dedicated tests; shared bounded response reader covers OpenDota, PandaScore, scheduler health and HTTP errors; exact-head run #1327 |
| V12-008 | Provider adapters / quota | P1 | PASS_LOCKED | 17 quota tests plus lock-wait integration; canonical WAL/FULL/FK connection and deadline-bounded authorization; exact-head run #1330 |
| V12-009 | Scheduler / single poller | P1 | PASS_LOCKED | 31 scheduler/watchdog/Telegram tests; workflow concurrency cancel-in-progress=false; exact-head run #1331 |
| V12-010 | Data normalization / quality | P1 | PASS_LOCKED | 20 focused quality/Top-150 tests; invalid timestamps, malformed counts and corrupt/future cache cases covered; exact-head run #1333 |
| V12-011 | Prediction engine / series model | P1 | TESTING | Two confirmed input-cutoff/identity findings fixed with regressions: post-window maps no longer alter map state, and conflicting duplicate series observations are excluded. Exact-head CI pending; broader feature correctness/determinism audit remains OPEN |
| V12-012 | Calibration / prediction audit | P1 | PASS_LOCKED | 34 focused tests; chronological split, time-safe feature construction, expanding-window CV, holdout and completeness gates; exact-head run #1341 |
| V12-013 | Live analytics | P1 | PASS_LOCKED | 14 focused tests; finite telemetry, malformed payload fail-closed, candidate-only signal contract and output path containment; exact-head run #1345 |
| V12-014 | API / Dashboard / Telegram | P2 | OPEN | Audit contracts, rendering and duplicate notifications |
| V12-015 | Monitoring / operations | P2 | OPEN | Audit diagnostics, health and failure reporting |
| V12-016 | GitHub Actions branch trigger | P1 | PASS_LOCKED | research/** push trigger verified by exact-head run #1305 |
| V12-017 | Runtime encryption envelope implementation | P0 | PASS_LOCKED | 4 AES-GCM/Fernet tests; exact InvalidTag/InvalidToken failures; exact-head run #1318 |
| V12-018 | Series model input normalization | P1 | PASS_LOCKED | 3 dedicated regressions; bool/infinite values rejected for IDs, features, positions and BO format; exact-head run #1336 |
| V12-019 | Historical calibration input integrity | P1 | PASS_LOCKED | 4 ingestion regressions; bool IDs/timestamps, malformed start times, conflicting duplicate team IDs and pagination cursor safety; exact-head run #1338 |
| V12-020 | Calibration metric integrity | P1 | PASS_LOCKED | 3 dedicated regressions; aligned labels/probabilities, binary outcomes, finite bounded probabilities and positive bins; exact-head run #1341 |
| V12-021 | Calibration metric completeness | P1 | TESTING | Added tie-aware ROC-AUC, precision, recall, F1 and confusion matrix; focused tests pass locally, exact-head CI pending |
| V12-022 | Forecast observation immutability | P0 | TESTING | Same-key identical retry is idempotent and conflicting forecast fails without replacing the original; regression passes locally, exact-head CI pending |

PASS_LOCKED items are not subjected to repeated full audits while their relevant source and dependency contracts remain unchanged and no regression evidence exists. Required integration compatibility checks still run when dependencies change. Reopen only on relevant changes or new evidence.
