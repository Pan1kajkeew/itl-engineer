# DOTA2TY V9 — Acceptance Report

Evidence refreshed against exact V9 HEAD `97358dfc0469e051ce433f2db257167a07927368` on 2026-12-11.

## Current disposition

**Status: PARTIAL.** All five currently retained real runtime backup artifacts have now been decrypted and restored in isolated environments. The canonical read-only production audit and V9 CI pass. No real stored AES-256-GCM historical backup was found. PR #110 remains open; no production deployment or restore was performed.

## Evidence-backed acceptance matrix

| Workstream | Status | Evidence |
|---|---|---|
| Collector-wide monotonic deadline | PASS | Shared deadline, bounded HTTP timeouts/retries/pacing, structured diagnostics |
| Synthetic recovery E2E | PASS | Temporary SQLite + Manifest v2 + AES-GCM + durable restore journal |
| Crash injection | PASS | RESTORE_FAULT_INJECTION_MATRIX.md |
| Real legacy Fernet backup compatibility | PASS | Five retained main-branch runtime backups decrypted and restored; one additional rotated backup also tested |
| Real historical AES-GCM artifact compatibility | NOT VERIFIED | No stored AES-GCM runtime artifact found |
| AES-GCM writer/reader on actual production payload | PASS | Actual decrypted payload rewrapped with AES-GCM; identical bytes recovered |
| AES-GCM authentication tamper rejection | PASS | Altered authentication tag rejected |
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

Detailed evidence: [V9_PRODUCTION_ARTIFACT_AUDIT.md](V9_PRODUCTION_ARTIFACT_AUDIT.md).

All five retained runtime artifacts at the inventory snapshot were verified:
- \`16575030192\`
- \`16574553219\`
- \`16574269035\`
- \`16573953168\`
- \`16573119317\`

A sixth artifact, \`16574491069\`, was also decrypted and restored successfully before the existing artifact-retention job rotated it out. Every inspected runtime backup used \`FERNET_LEGACY\`; no actual historical AES-GCM backup was found.

Final canonical audit:
- Workflow run: 48889416390
- Exact source SHA: \`97358dfc0469e051ce433f2db257167a07927368\`
- Selected runtime artifact: \`16574269035\`
- Decryption, archive CRC, 9-member inventory: PASS
- SQLite integrity: \`ok\`; foreign-key violations: 0
- Isolated restore: PASS; byte and logical fingerprint match; journal cleanup PASS; repeat recovery \`NO_PENDING_RESTORE\`
- Schema migration: \`user_version 0 → 2\`; idempotency PASS; five pre-existing table row counts preserved
- WAL TRUNCATE checkpoint and post-checkpoint integrity: PASS
- AES-GCM rewrap/decrypt of actual payload and authentication-tag tamper rejection: PASS
- Historical calibration artifact \`16338389715\`: 230,180 unique map IDs; six quality checks passed
- Sanitized audit report artifact: \`16575608296\`

The latest runtime snapshot contains 230,214 map-history records and 2,981 player/series observations. The separate pinned calibration artifact contains 230,180 map-history records; these are different snapshot generations.

The Actions inventory snapshot contained 77 artifacts: 5 runtime backups, 17 calibration artifacts (15 main and 2 feature branch), 5 sanitized audit reports, and 50 release artifacts (49 feature branch and 1 main branch; inspected samples contained only the APK). This inventory is not a recursive scan of a live VDS filesystem.

## Exact-head CI

- Workflow run: 48889416390
- Exact tested HEAD: \`97358dfc0469e051ce433f2db257167a07927368\`
- \`python-tests\`: SUCCESS; 413 tests ran; one expected PyArrow-dependent skip in the no-PyArrow job.
- \`parquet-pyarrow\`: SUCCESS; PyArrow 26.0.1; 413 tests passed.
- \`container-build\`: SUCCESS.
- Compileall and dashboard JavaScript validation: PASS.
- \`production-readonly-audit\`: SUCCESS.
- Overall workflow: SUCCESS.
- [GitHub Actions run 48889416390](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48889416390)

## Git safety and dependency

- V9 branch: \`fix/dota2ty-v9-recovery-proof-deadline\`.
- V9 PR #111: https://github.com/Pan1kajkeew/itl-engineer/pull/111 — remains Draft.
- V9 PR base remains the V8 checkpoint/manifest branch.
- PR #110 remains open and unchanged.
- main and integration were not directly modified.
- No merge, production deployment, production restore, retention-policy change, or historical data deletion was performed.

## Remaining before V9 can be COMPLETE

1. Locate a real stored AES-256-GCM historical backup or retain this criterion as NOT VERIFIED if none exists.
2. Accept PR #110 first; then reconcile V9's base/dependency and integration order.
3. Verify that a new production backup after V8 integration embeds and validates Manifest v2.
4. Production deployment/restore acceptance remains a separately authorized operation.

V9 remains **PARTIAL**, not Production Ready.
