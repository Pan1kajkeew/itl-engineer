# DOTA2TY V9 — Production Artifact Audit

**Disposition: PARTIAL.** Real legacy Fernet backups have been decrypted and restored in isolated environments. No real stored AES-256-GCM historical backup has been found. PR #110 is still open, and no production deployment or restore was attempted.

## Read-only artifact inventory

GitHub Actions inventory snapshot: **77 artifacts**.

| Artifact family | Count | Classification |
|---|---:|---|
| \`dota2-runtime-state\` | 5 | Main-branch encrypted runtime backups |
| \`dota2-historical-calibration\` | 17 | 15 main-branch history artifacts; 2 feature-branch artifacts excluded from production scope |
| \`dota2ty-production-readonly-audit-report\` | 5 | Sanitized audit reports, not backup payloads |
| \`ITL-Engineer-Release\` | 50 | Release artifacts; 49 feature-branch and 1 main-branch. Main and feature samples contain only \`app-release-unsigned.apk\`, not historical datasets |

The inventory is limited to GitHub Actions artifacts. It is not a recursive scan of a live VDS or production filesystem. No artifacts were changed or deleted by this audit.

## Real runtime backup verification

The following actual encrypted runtime backups were inspected. The first three were tested in workflow run 48887673352; the later two were tested by the canonical production audit.

| Artifact ID | Format | Decryption | Isolated restore |
|---|---|---|---|
| 16575030192 | legacy Fernet | PASS | PASS |
| 16574553219 | legacy Fernet | PASS | PASS |
| 16574491069 | legacy Fernet | PASS | PASS; later rotated out by the existing artifact-retention job |
| 16573953168 | legacy Fernet | PASS | PASS |
| 16573119317 | legacy Fernet | PASS | PASS |

At the inventory snapshot, four of the five currently retained runtime artifacts had been directly verified. The remaining newly uploaded artifact was \`16574269035\`, produced by main workflow run \`48888344377\`; that producer run had not yet reached a completed-success state, so the canonical audit correctly did not select it. Its upload and encrypted-checkpoint validation steps had succeeded.

### Verified runtime payload details

Canonical audit run 48888593949 selected artifact \`16573119317\`:
- Envelope: \`FERNET_LEGACY\`; decryption: PASS.
- Outer and inner ZIP CRC: PASS.
- Nine members inventoried; zero unreadable files and zero parse failures.
- Manifest status: \`LEGACY_UNVERIFIED\`; these backups predate V8 Manifest v2 integration.
- Runtime map history: 230,214 records; zero duplicate or missing \`match_id\`.
- Player/series observations: 2,981 records; duplicate and missing-key checks passed.
- SQLite size: 712,679,424 bytes.
- SQLite \`integrity_check=ok\`; foreign-key violations: 0.
- Table counts: \`snapshots=288\`, \`sent_events=228\`, \`state=32\`, \`telegram_users=1\`, \`map_forecast_observations=0\`.

### Isolated production-like restore and schema proof

The canonical audit restored all nine runtime members to a fresh temporary target:
- Byte comparison and logical inventory fingerprint: PASS.
- Post-install SQLite validation: PASS.
- Restore journal cleanup after commit: PASS.
- Repeated recovery: \`NO_PENDING_RESTORE\`.
- Schema migration on the temporary restored database: \`user_version 0 → 2\`.
- Migration idempotency: PASS.
- All five pre-existing table row counts preserved.
- New \`opendota_match_details\` table had zero rows.
- WAL TRUNCATE checkpoint: PASS.
- Post-checkpoint SQLite integrity: \`ok\`; foreign-key violations: 0.

This is a production-like restore of a real backup into an isolated temporary environment. It is not a restore to the production runtime.

## Fernet and AES-256-GCM compatibility

- Five real runtime backup artifacts have been decrypted across the current and recently rotated artifact set; all inspected envelopes were legacy Fernet.
- Real historical AES-256-GCM artifacts found: **0**.
- V9 AES-256-GCM writer re-encrypted the actual decrypted production payload; the reader recovered identical bytes: PASS.
- AES-GCM authentication-tag tampering was rejected: PASS.
- Synthetic AES-GCM backup/restore and tamper tests also pass in the V9 test suite.

Therefore, compatibility with a real stored historical AES-GCM artifact remains **NOT VERIFIED**. The production writer/reader code path is tested, but that is not proof of a historical AES-GCM backup.

## Historical calibration inventory

Pinned successful main artifact: \`16338389715\` (\`dota2-historical-calibration\`).

- ZIP CRC, gzip integrity, and JSON parsing: PASS.
- Schema version 2; \`history_complete=true\`.
- 230,180 history rows and 230,180 unique \`match_id\`.
- Missing IDs, duplicate IDs, and missing timestamps: 0.
- Time range: 2012-06-05 through 2026-12-09 UTC.
- Ten tracked top teams.
- Calibration samples reconcile: train 140,795; calibration 30,198; test 30,189; total 201,182.
- Model status: \`CALIBRATED\`; six quality checks passed; no failed quality gates.

The 230,180-row calibration artifact and the 230,214-row runtime snapshot are different snapshot generations and must not be conflated. The metadata inventory found 15 main-branch calibration artifacts and two feature-branch artifacts; semantic validation above applies to the pinned latest successful main artifact.

## CI and audit evidence

**Exact V9 HEAD:** \`ff3b81f307f1b3a1e83880b8aad55ea5f1be8f94\`

- Full CI run 48888593949: SUCCESS.
- \`python-tests\`: 413 tests; one expected PyArrow-dependent skip in the no-PyArrow environment.
- \`parquet-pyarrow\`: 413 tests passed with PyArrow 26.0.1.
- \`container-build\`: PASS.
- compileall and dashboard JavaScript validation: PASS.
- Canonical read-only production audit: PASS.
- Sanitized audit report artifact: \`16573909231\`.
- Earlier canonical audit run 48888166865 also passed; report artifact \`16576180122\`.

Workflow links:
- [Exact-head V9 CI and canonical audit](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48888593949)
- [Earlier canonical audit](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48888166865)
- [Real artifact compatibility check for three backups](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48887673352)


### Final retained-artifact audit

The final refresh selected the newly completed runtime artifact \`16574269035\` from successful main run \`48888344377\`.

- Canonical audit workflow run: \`48889416390\`.
- Exact V9 source SHA: \`97358dfc0469e051ce433f2db257167a07927368\`.
- Sanitized report artifact: \`16575608296\`.
- Overall audit: PASS.
- Source envelope: \`FERNET_LEGACY\`; decryption: PASS.
- Nine members, 0 unreadable files, 0 parse failures; SQLite integrity \`ok\`; foreign-key violations 0.
- Isolated restore: PASS; 9 files; byte/logical fingerprint PASS; journal cleanup PASS; repeated recovery \`NO_PENDING_RESTORE\`.
- Isolated schema migration: \`user_version 0 → 2\`; idempotent; all five pre-existing table row counts preserved; WAL TRUNCATE checkpoint and post-checkpoint integrity PASS.
- AES-GCM rewrap/decrypt of actual payload and authentication-tag tamper rejection: PASS.
- Real historical AES-GCM envelope found: no.

The final exact-head CI run \`48889416390\` also passed: 413 tests in the no-PyArrow job (one expected dependency-specific skip), 413 tests with PyArrow 26.0.1, and container build PASS.

## Safety and integration boundary

- Production runtime paths were not modified.
- Actions artifacts were not updated or deleted by the audit.
- No secret or decrypted payload was emitted.
- All restore targets were disposable temporary directories.
- No direct live VDS filesystem inventory was performed.
- PR #110 remains open and unchanged. V9 PR #111 remains based on the V8 checkpoint/manifest branch.
- No merge, production deployment, production restore, retention-policy change, or historical data deletion was performed.

## Remaining before V9 can be COMPLETE

1. Complete read-only verification of the newly uploaded runtime artifact \`16574269035\` after its producing main workflow run is completed successfully.
2. Locate a real historical AES-256-GCM backup or explicitly retain this criterion as NOT VERIFIED if none exists.
3. Accept PR #110 first. Only then re-evaluate V9's base, dependency, and integration order.
4. Verify a new production artifact created after V8 integration contains and validates Manifest v2.
5. Production deployment/restore acceptance remains a separately authorized operation; it was not attempted here.

V9 remains **PARTIAL**, not Production Ready.


Producer run `48888344377` for artifact `16574269035` has now completed successfully. The artifact is now eligible for the canonical read-only selector; this commit triggers a fresh audit against the latest completed main-branch backup.
