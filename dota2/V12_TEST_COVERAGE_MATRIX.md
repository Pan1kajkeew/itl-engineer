# V12 Test Coverage Matrix

| Component | Unit | Negative/adversarial | Fault injection | Integration/E2E | Exact-head CI | Status |
|---|---|---|---|---|---|---|
| Manifest | 24 dedicated tests, including 2 new builder-contract regressions | Duplicate keys, path, schema, fingerprints | N/A | Recovery E2E | #1310: 456 tests, 1 skip | PASS_LOCKED |
| Restore Journal | 43 dedicated tests pass | Journal schema, checksum, symlink, allowlist, missing/corrupt backups for runtime files and WAL/SHM | Crash/restart/partial cleanup covered | Recovery E2E passes | #1307: 454 tests, 1 skip | PASS_LOCKED |
| SQLite | 14 dedicated tests | Migration/integrity cases, negative user_version, missing/empty source | Transaction rollback | Backup API tests | #1313: 459 tests, 1 skip | PASS_LOCKED |
| Historical integrity | 37 dedicated tests, including 5 strict JSON/manifest regressions | JSON/GZIP parsing, SQLite read-only checks, symlink inventory | N/A | Manifest checks | #1316: 464 tests, 1 skip | PASS_LOCKED |
| Runtime encryption envelope | 4 dedicated tests | Nonce/ciphertext/tag tampering, truncation, wrong key, unknown header, legacy Fernet read | N/A | Encrypted restore E2E | #1318: 464 tests, 1 skip | PASS_LOCKED |
| Production backup format compatibility | GitHub artifact header evidence | Fernet header inspected; real AES-GCM artifact not found | N/A | Partial artifact provenance | V11 artifact audit | BLOCKED |
| ZIP/path | 8 dedicated tests | Traversal, drive paths, casefold/Unicode collisions, symlink, special files, encrypted flags | N/A | Checkpoint restore | #1320: 468 tests, 1 skip | PASS_LOCKED |
| Collector deadlines | Existing deadline suite + slow-streaming response regression | Retry budgets, zero/negative deadline, timeout caps, cancellation, late response rejection | Streaming response fault injection | Provider integrations | #1321 suite green; current fix pending | CI_VALIDATION |
| Provider adapters / quota | 17 quota tests + 1 lock-wait integration | Monthly/daily/per-minute/endpoint/retry budgets, concurrent reservations, WAL/FULL/FK connection policy | SQLite lock contention | HTTP request admission | #1330: 474 tests, 1 skip | PASS_LOCKED |
| Scheduler/bot | Existing tests; V12 audit pending | Pending | Pending | Pending | #1305 suite green | OPEN |
| Prediction/calibration/live | Existing tests; V12 audit pending | Pending | Pending | Pending | #1305 suite green | OPEN |
| API/dashboard/monitoring | Dashboard static check passed; broader audit pending | Pending | Pending | Pending | #1305 suite green | OPEN |
| CI workflow trigger | Trigger observed on research branch | Regex validation passed | N/A | Push workflow execution | #1305 all required jobs green | PASS_LOCKED |

CI green alone does not establish complete component correctness. Record exact test identifiers during each component-specific audit.

| Series model input normalization | 3 dedicated tests | Bool-as-int, infinite numeric values, account ID, player slot, BO format | Malformed match detail payloads | Historical feature construction | #1336: 481 tests, 1 skip | PASS_LOCKED |
