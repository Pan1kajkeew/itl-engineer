# DOTA2TY V9 — Isolated Recovery E2E Report

## Synthetic recovery scenario

The test dota2/tests/test_recovery_e2e.py::IsolatedRecoveryEndToEndTests.test_encrypted_checkpoint_data_loss_restore_and_logical_identity executes the following in a temporary directory:

1. Creates a real temporary SQLite database with parent/child tables, foreign key, and historical map rows.
2. Creates JSON, GZIP/JSON, and CSV historical/runtime fixtures.
3. Builds Checkpoint Manifest v2 with required and optional member declarations.
4. Verifies SHA-256, data fingerprint, manifest fingerprint, SQLite integrity and foreign-key metadata.
5. Packages members and manifest into ZIP.
6. Encrypts and decrypts the ZIP through the production AES-256-GCM runtime-state helpers using a generated test key.
7. Validates the manifest against decrypted archive members before installation.
8. Simulates loss by using an empty, separate restore target directory.
9. Restores files through the durable restore journal.
10. Runs post-install byte and semantic validation before the COMMITTED journal state.
11. Confirms the durable journal reached COMMITTED before cleanup.
12. Compares every restored file byte-for-byte, verifies SQLite integrity/FKs and row counts, then repeats recovery to confirm no-op idempotency.

## Synthetic evidence classification

- Fixture type: synthetic, generated during the test.
- Database: actual temporary SQLite database, not a byte-string placeholder.
- Encryption: actual AES-GCM code path with a generated test key.
- Manifest: actual production Manifest v2 builder and validator.
- Restore: actual durable restore journal implementation.
- Historical real backup compatibility: not proven by this synthetic test.
- Production recovery: not performed by this synthetic test.

## Actual historical artifact recovery (separate read-only workflow)

The V9 production-readonly-audit job downloaded and decrypted the pinned current-main runtime artifact only inside an ephemeral runner, then restored the real payload into a fresh temporary target.

- Real runtime artifact ID 16505779055; source envelope Fernet legacy; decrypt PASS.
- Inner archive: 9 members, CRC PASS, no duplicate/unknown members, no parse failures or unreadable files.
- Actual SQLite database: 712,167,424 bytes; integrity PASS; foreign-key violations 0.
- All 9 recognized members restored through the durable restore journal into a temporary directory. Byte/logical fingerprints, post-install SQLite checks, journal cleanup and repeated recovery no-op all passed.
- The restored copy migrated from user_version 0 to schema version 2. All five pre-existing table row counts were preserved; migration idempotency, WAL policy and TRUNCATE checkpoint passed.
- The actual payload was re-encrypted and decrypted using V9 AES-GCM v2; SHA-256 matched exactly. No stored production AES-GCM v2 artifact was available, so historical AES-GCM artifact compatibility remains PARTIAL.
- The source artifact did not contain a V8 checkpoint manifest (LEGACY_UNVERIFIED), as PR #110 remains unmerged.
- No production path was modified and no production restore was performed.

Report: V9_PRODUCTION_READONLY_AUDIT.md.
Exact-head CI run 48762024697, SHA ad0d15ae18e7361307a050ca21e5dad0ec4849f2: all four jobs passed; 413 tests ran in both Python environments, with one expected PyArrow skip in the no-PyArrow job.
