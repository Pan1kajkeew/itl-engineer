# V12 Test Coverage Matrix

| Component | Unit | Negative/adversarial | Fault injection | Integration/E2E | Exact-head CI | Status |
|---|---|---|---|---|---|---|
| Manifest | 24 dedicated tests, including 2 new builder-contract regressions | Duplicate keys, path, schema, fingerprints | N/A | Recovery E2E | #1310: 456 tests, 1 skip | PASS_LOCKED |
| Restore Journal | 43 dedicated tests pass | Journal schema, checksum, symlink, allowlist, missing/corrupt backups for runtime files and WAL/SHM | Crash/restart/partial cleanup covered | Recovery E2E passes | #1307: 454 tests, 1 skip | PASS_LOCKED |
| SQLite | Existing suite + negative user_version + missing/empty source regressions | Migration/integrity cases | Transaction rollback | Backup API tests | #1312 suite green; current fix pending | CI_VALIDATION |
| Historical integrity | Existing suite; V12 audit pending | Symlink inventory cases | N/A | Manifest checks | #1305 suite green | OPEN |
| Encryption | Existing Fernet/AES-GCM tests | Tamper/truncation/wrong key | N/A | Encrypted restore E2E | #1305 suite green | OPEN |
| ZIP/path | Existing ZIP/path tests | Traversal, symlink, metadata | N/A | Checkpoint restore | #1305 suite green | OPEN |
| Collector/providers | Existing tests; V12 audit pending | Pending | Pending | Pending | #1305 suite green | OPEN |
| Scheduler/bot | Existing tests; V12 audit pending | Pending | Pending | Pending | #1305 suite green | OPEN |
| Prediction/calibration/live | Existing tests; V12 audit pending | Pending | Pending | Pending | #1305 suite green | OPEN |
| API/dashboard/monitoring | Dashboard static check passed; broader audit pending | Pending | Pending | Pending | #1305 suite green | OPEN |
| CI workflow trigger | Trigger observed on research branch | Regex validation passed | N/A | Push workflow execution | #1305 all required jobs green | PASS_LOCKED |

CI green alone does not establish complete component correctness. Record exact test identifiers during each component-specific audit.
