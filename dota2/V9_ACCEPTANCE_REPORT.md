# DOTA2TY V9 — Acceptance Report

## Current disposition

**Status: PARTIAL — real historical Fernet artifact and isolated production-like recovery verified; stored production AES-GCM artifact and production acceptance remain outstanding.**

V9 is not Production Ready. No production restore or deployment was performed.

## Evidence-backed progress

| Workstream | Current status | Evidence / limitation |
|---|---|---|
| Collector-wide monotonic deadline | PASS | Exact-head CI run 48762024697 |
| Isolated synthetic recovery E2E | PASS | Temporary SQLite + Manifest v2 + AES-GCM + durable restore journal |
| Crash injection | PASS | RESTORE_FAULT_INJECTION_MATRIX.md; exact-head CI |
| Real historical Fernet compatibility | PASS | Pinned runtime Actions artifact 16505779055; decrypt and inner ZIP validation PASS |
| Real historical AES-GCM artifact compatibility | PARTIAL | No stored production AES-GCM artifact found. V9 AES-GCM re-encrypt/decrypt roundtrip of the actual Fernet-decrypted payload PASS |
| Read-only historical artifact inventory | PASS — pinned artifacts | Runtime artifact: 9/9 files readable, parse failures 0; calibration artifact: 3/3 expected members, CRC/JSON/GZIP PASS. Full production filesystem was not recursively scanned |
| Actual-artifact isolated restore | PASS | All 9 runtime members restored into a temporary target; byte/logical fingerprints, SQLite checks, journal cleanup, repeat recovery PASS |
| Legacy SQLite schema compatibility | PASS | Actual restored DB copy migrated from user_version 0 to 2; 5 existing table row counts preserved; migration idempotent |
| SQLite WAL validation | PASS | Fixed _validate_sqlite_database to validate checkpointed WAL-mode bytes through a temporary file; regression test added |
| Parquet with PyArrow installed | PASS — synthetic fixture | PyArrow 26.0.1; full row-batch decode, metadata reconciliation, schema fingerprint, valid/corrupt fixtures |
| Parquet without PyArrow | PASS — HASH_ONLY | Explicit no-dependency test; no false semantic validation |
| Container build | PASS | Exact-head CI |
| Production acceptance | NOT PERFORMED | No production paths modified; isolated copy only |

## Real production artifact findings

Detailed evidence: V9_PRODUCTION_READONLY_AUDIT.md.

- Runtime artifact 16505779055, from successful main run 48757922581, was a real legacy Fernet envelope. Decryption with the repository secret inside an ephemeral runner passed; the key and plaintext were not emitted.
- Its inner archive contained 9 expected runtime members (724,719,395 uncompressed bytes), with ZIP CRC PASS, 0 duplicate/unknown members, 0 unreadable files and 0 parse failures.
- The archive did not contain the V8 checkpoint manifest: manifest status is LEGACY_UNVERIFIED. This is consistent with PR #110 still being unmerged.
- Historical map history: 230,198 records, unique match_id, 0 duplicates/missing IDs; range 2012-06-05 through 2026-12-10.
- Player/series observations: 2,415 records, unique match_id, 0 duplicates.
- SQLite: 712,167,424 bytes; integrity PASS; foreign-key violations 0; 5 existing application tables.
- A separate historical calibration artifact 16338389715 had 230,180 unique map records, complete-history flag, 6 passing quality checks and 201,182 model samples.
- The actual runtime payload was re-encrypted with V9 AES-GCM v2 and decrypted again with identical SHA-256. This proves the AES-GCM code path against the real payload, but does not establish the existence of a stored historical production AES-GCM artifact.

## Latest exact-head CI evidence

- Workflow run: 48762024697
- Tested source SHA: ad0d15ae18e7361307a050ca21e5dad0ec4849f2
- python-tests: SUCCESS; 413 tests ran, 1 PyArrow-dependent test skipped as expected in the no-PyArrow environment.
- parquet-pyarrow: SUCCESS; PyArrow 26.0.1; 413 tests passed, including the installed-PyArrow Parquet test.
- container-build: SUCCESS.
- production-readonly-audit: SUCCESS; actual Fernet artifact, historical calibration artifact, isolated restore and schema migration all verified.
- Compileall and dashboard JavaScript validation: PASS.
- Timeouts: 20 minutes for the three standard CI jobs; 30 minutes for the read-only production artifact audit.
- Overall workflow: SUCCESS.
- Run: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48762024697

## Git safety and dependency

- V9 branch: fix/dota2ty-v9-recovery-proof-deadline.
- V9 PR #111: https://github.com/Pan1kajkeew/itl-engineer/pull/111 — remains Draft.
- V9 PR base remains the V8 checkpoint/manifest branch.
- PR #110 remains open and unchanged.
- No merge, production deployment, production restore, retention-policy change, or historical data deletion was performed.
- main and integration were not directly modified.

## Remaining before V9 can be COMPLETE

1. PR #110 must be accepted first; then reconcile V9's base/dependency and integration order.
2. After V8 manifest integration is actually running on main, verify a newly produced production checkpoint embeds and validates Manifest v2.
3. Produce and inspect a real stored AES-GCM v2 Actions artifact. The current production artifact is still legacy Fernet.
4. If there are production historical files outside the pinned Actions artifacts, run a separate read-only recursive inventory against an approved, quiesced runtime snapshot.
5. Production recovery/deployment acceptance remains a separately authorized operation; it was not attempted here.

V9 remains PARTIAL because the currently stored production artifact is Fernet legacy and has no embedded checkpoint manifest, no real stored AES-GCM artifact was available, PR #110 remains unmerged, and production restore/deployment acceptance was not performed.
