# DOTA2TY V9 — Acceptance Report

## Current disposition

**Status: PARTIAL.** Real historical Fernet backups, read-only artifact inventory, isolated production-like recovery, SQLite schema migration, WAL checkpoint, and exact-head CI have been verified. No real stored AES-256-GCM backup was found. PR #110 remains open; no production deployment or restore was performed.

## Evidence-backed acceptance matrix

| Workstream | Status | Evidence |
|---|---|---|
| Collector-wide monotonic deadline | PASS | Shared deadline, bounded HTTP timeouts/retries/pacing, structured diagnostics |
| Synthetic recovery E2E | PASS | Temporary SQLite + Manifest v2 + AES-GCM + durable restore journal |
| Crash injection | PASS | RESTORE_FAULT_INJECTION_MATRIX.md |
| Real legacy Fernet backup compatibility | PASS | Five real artifacts decrypted across current/recent artifact generations |
| Real historical AES-GCM artifact compatibility | NOT VERIFIED | No stored AES-GCM runtime artifact found |
| AES-GCM writer/reader on actual production payload | PASS | Real Fernet-decrypted payload rewrapped with AES-GCM; identical bytes recovered |
| AES-GCM authentication tamper rejection | PASS | Real-payload rewrap test rejects altered authentication tag |
| Read-only Actions artifact inventory | PASS — scoped | 77 artifact metadata records classified; see V9_PRODUCTION_ARTIFACT_AUDIT.md |
| Historical calibration integrity | PASS — pinned artifact | 230,180 unique IDs; no missing/duplicate IDs; six quality checks passed |
| Actual backup isolated restore | PASS | Nine real runtime members restored; byte/logical fingerprint, SQLite, journal cleanup, repeat recovery passed |
| Legacy SQLite schema compatibility | PASS | Actual restored copy migrated user_version 0 → 2; idempotent; all five existing table row counts preserved |
| SQLite WAL validation | PASS | TRUNCATE checkpoint and post-checkpoint integrity PASS |
| Parquet without PyArrow | PASS — HASH_ONLY | Expected dependency-absent behavior; one PyArrow-specific test skipped |
| Parquet with PyArrow | PASS — FULL_VALIDATION | PyArrow 26.0.1; 413 tests passed, including full row-batch decode and corrupt-file detection |
| Container build | PASS | Exact-head CI |
| Production acceptance/deployment | NOT PERFORMED | No production paths modified |

## Production artifact evidence

Detailed evidence and inventory: [V9_PRODUCTION_ARTIFACT_AUDIT.md](V9_PRODUCTION_ARTIFACT_AUDIT.md).

Canonical read-only audit on exact V9 HEAD:
- Workflow run: 48888593949
- Source SHA: \`ff3b81f307f1b3a1e83880b8aad55ea5f1be8f94\`
- Selected real runtime artifact: \`16573119317\`
- Selected envelope: \`FERNET_LEGACY\`
- Decryption, archive CRC, 9-member inventory: PASS
- SQLite integrity: \`ok\`; foreign-key violations: 0
- Isolated restore: PASS; byte and logical fingerprint match; journal cleanup PASS; repeat recovery \`NO_PENDING_RESTORE\`
- Schema migration: \`user_version 0 → 2\`; idempotency PASS; five pre-existing table row counts preserved
- WAL TRUNCATE checkpoint and post-checkpoint integrity: PASS
- AES-GCM rewrap/decrypt of actual payload and authentication-tag tamper rejection: PASS
- Historical calibration artifact \`16338389715\`: 230,180 unique map IDs; six quality checks passed
- Sanitized audit report artifact: \`16573909231\`

Additional real runtime artifacts directly verified in workflow run 48887673352: \`16575030192\`, \`16574553219\`, and \`16574491069\`. The latter was subsequently rotated out by the existing retention job after the read-only test. Canonical audits also verified \`16573953168\` and \`16573119317\`.

The inventory snapshot contained five retained runtime artifacts. The newly uploaded \`16574269035\` was not yet eligible for the canonical selector because its producing main workflow run had not completed successfully at the time of this report. It must be verified after that run completes.

## Exact-head CI

- Workflow run: 48888593949
- Exact tested HEAD: \`ff3b81f307f1b3a1e83880b8aad55ea5f1be8f94\`
- \`python-tests\`: SUCCESS; 413 tests ran; one expected PyArrow-dependent skip in the no-PyArrow job.
- \`parquet-pyarrow\`: SUCCESS; PyArrow 26.0.1; 413 tests passed.
- \`container-build\`: SUCCESS.
- Compileall and dashboard JavaScript validation: PASS.
- \`production-readonly-audit\`: SUCCESS.
- Overall workflow: SUCCESS.
- [GitHub Actions run 48888593949](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48888593949)

## Git safety and dependency

- V9 branch: \`fix/dota2ty-v9-recovery-proof-deadline\`.
- V9 PR #111: https://github.com/Pan1kajkeew/itl-engineer/pull/111 — remains Draft.
- V9 PR base remains the V8 checkpoint/manifest branch.
- PR #110 remains open and unchanged.
- main and integration were not directly modified.
- No merge, production deployment, production restore, retention-policy change, or historical data deletion was performed.

## Remaining before V9 can be COMPLETE

1. Verify the newly uploaded runtime artifact \`16574269035\` after its producing main workflow run completes successfully.
2. Locate a real stored AES-256-GCM historical backup or retain this criterion as NOT VERIFIED if none exists.
3. Accept PR #110 first; then reconcile V9's base/dependency and integration order.
4. Verify that a new production backup after V8 integration embeds and validates Manifest v2.
5. Production deployment/restore acceptance remains a separately authorized operation.

V9 remains **PARTIAL**, not Production Ready.
