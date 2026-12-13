# V12 Test Coverage Matrix

| Component | Focused tests / coverage | Negative / adversarial cases | Exact-head CI | Status |
|---|---|---|---|---|
| Manifest semantic validation | 24 dedicated tests | Invalid metadata, duplicate keys, path/schema/fingerprint contracts | #1310: 456 tests, 1 skip | PASS_LOCKED |
| Restore Journal / rollback | 43 dedicated tests | Missing/corrupt runtime, WAL and SHM backups; recovery journal retained on unsafe rollback | #1307: 454 tests, 1 skip | PASS_LOCKED |
| SQLite reliability | 14 dedicated tests | Negative schema version, missing/zero-byte checkpoint source, atomic backup behavior | #1313: 459 tests, 1 skip | PASS_LOCKED |
| Historical integrity / inventory | 37 dedicated tests | Duplicate JSON/GZIP keys, manifest validation, SQLite read-only checks | #1316: 464 tests, 1 skip | PASS_LOCKED |
| Runtime encryption envelope | 4 dedicated tests | Nonce/ciphertext/tag tampering, truncation, wrong key, unknown header, legacy Fernet read | #1318: 464 tests, 1 skip | PASS_LOCKED |
| Production backup format compatibility | GitHub artifact header/provenance evidence | Current accessible artifact Fernet; real historical AES-GCM artifact not confirmed | V11 artifact audit | BLOCKED |
| ZIP/path validation | 8 dedicated tests | Traversal, drive paths, casefold/Unicode collisions, symlink, special files, encrypted flags | #1320: 468 tests, 1 skip | PASS_LOCKED |
| Collector deadlines | 13 dedicated tests | Slow/trickling bodies, HTTP errors, retry budget, cancellation, timeout caps | #1327: 472 tests, 1 skip | PASS_LOCKED |
| Provider adapters / quota | 18 focused tests | Budget accounting, concurrency, canonical WAL/FULL/FK policy, bounded SQLite lock wait | #1330: 474 tests, 1 skip | PASS_LOCKED |
| Scheduler / single poller | 31 focused tests | Duplicate dispatch, watchdog, Telegram owner gate, workflow serialization | #1331: 474 tests, 1 skip | PASS_LOCKED |
| Data normalization / quality | 20 focused tests | Bool timestamps, malformed counts/cache rows, future cache timestamps | #1333: 478 tests, 1 skip | PASS_LOCKED |
| Prediction engine — series model input normalization | 3 dedicated tests | Bool-as-int, non-finite feature values, boolean account/slot/BO identifiers | #1336: 481 tests, 1 skip | PASS_LOCKED (subcomponent V12-018) |
| Prediction engine — broader feature correctness | Two new cutoff/identity regressions plus remaining audit scope | Post-`training_end` maps cannot alter inference state; conflicting duplicate series observations are excluded | Local CI parity: 522 tests (1 expected skip without PyArrow), 522 with PyArrow; exact-head CI pending | OPEN (V12-011) |
| Historical calibration input integrity | 4 dedicated tests | Bool IDs/timestamps, malformed start time, contradictory team IDs, pagination cursor | #1338: 485 tests, 1 skip | PASS_LOCKED (V12-019) |
| Calibration / temporal leakage | 34 focused tests | Equal-timestamp grouping, future-result leakage, chronological CV, completeness gating | #1341: 488 tests, 1 skip | PASS_LOCKED (V12-012) |
| Calibration metric integrity | 3 dedicated tests | Misaligned arrays, non-binary labels, NaN/Inf/out-of-range probabilities, invalid bins | #1341: 488 tests, 1 skip | PASS_LOCKED (V12-020) |
| Live analytics | 14 focused tests | NaN/Inf/bool telemetry, malformed payloads, negative kills, traversal-shaped filenames and path confinement | #1345: 494 tests, 1 skip | PASS_LOCKED (V12-013) |
| API / Dashboard / Telegram | Dashboard static validation only; component audit pending | Contract, rendering, delivery retry and duplicate notification audit | Pending | OPEN |
| Monitoring / operations | Component audit pending | Diagnostics, health-state semantics and failure reporting | Pending | OPEN |
| GitHub Actions branch trigger | Trigger verification | research/** push filter and dashboard JS validation | #1305: required jobs green | PASS_LOCKED |

CI green alone does not establish complete component correctness. PASS_LOCKED applies only to the reviewed scope and exact source/dependency state; reopen on relevant changes or regression evidence.

## Latest exact-head evidence
- #1344: live telemetry validation; 492 tests, one expected skip; Python, PyArrow and container build succeeded.
- #1345: live output path validation; 494 tests, one expected skip; Python, PyArrow and container build succeeded.
- On both runs, production-readonly-audit was SKIPPED and is not accepted as production audit evidence.
