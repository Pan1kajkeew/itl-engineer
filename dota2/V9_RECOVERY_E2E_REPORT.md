# DOTA2TY V9 — Isolated Recovery E2E Report

## Scenario

The new test `dota2/tests/test_recovery_e2e.py::IsolatedRecoveryEndToEndTests.test_encrypted_checkpoint_data_loss_restore_and_logical_identity` executes the following in a temporary directory:

1. Creates a real temporary SQLite database with parent/child tables, foreign key, and historical map rows.
2. Creates JSON, GZIP/JSON, and CSV historical/runtime fixtures.
3. Builds Checkpoint Manifest v2 with required and optional member declarations.
4. Verifies SHA-256, data fingerprint, manifest fingerprint, SQLite integrity and foreign-key metadata.
5. Packages members and manifest into ZIP.
6. Encrypts and decrypts the ZIP through the production AES-256-GCM runtime-state helpers using a generated test Fernet-compatible key.
7. Validates the manifest against decrypted archive members before installation.
8. Simulates loss by using an empty, separate restore target directory.
9. Restores files through the durable restore journal.
10. Runs post-install byte and semantic validation before the COMMITTED journal state.
11. Confirms the durable journal reached COMMITTED before cleanup.
12. Compares every restored file byte-for-byte, verifies SQLite integrity/FKs and row counts, then repeats recovery to confirm no-op idempotency.

## Evidence classification

- Fixture type: synthetic, generated during the test.
- Database: actual temporary SQLite database, not a byte-string placeholder.
- Encryption: actual AES-GCM code path with a generated test key.
- Manifest: actual production Manifest v2 builder and validator.
- Restore: actual durable restore journal implementation.
- Historical real backup compatibility: NOT VERIFIED by this synthetic test.
- Production recovery: NOT PERFORMED.

## Known scope limits

- No real historical encrypted Actions artifact was supplied as a permitted fixture.
- CSV is included as a byte-preserved artifact; checkpoint manifest records it as hash-only.
- Parquet is not included in this E2E scenario; optional-dependency Parquet validation remains a separate acceptance item.
- The test runs isolated from production directories and credentials.

Exact-head CI passed at SHA `3f06fe60d12dba8ff12036a354d47d2b26a47e11`; see the final CI evidence below.


## Exact-head CI result

The isolated recovery E2E test passed in GitHub Actions run `48757672263` at source SHA `3f06fe60d12dba8ff12036a354d47d2b26a47e11`. The standard job and PyArrow-enabled job each ran the full suite with **404 tests passed**. Container build, compileall, dashboard JavaScript validation, and the PyArrow job also passed.

Run: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48757672263.
