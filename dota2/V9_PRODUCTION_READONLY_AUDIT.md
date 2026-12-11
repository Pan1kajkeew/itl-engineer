# DOTA2TY V9 — Read-Only Production Artifact Audit

**Disposition: PASS for the two pinned Actions artifacts and isolated recovery test. Overall V9 remains PARTIAL.**

Audit timestamp: 2026-12-11T10:17:34Z
Repository: Pan1kajkeew/itl-engineer
V9 tested SHA: ad0d15ae18e7361307a050ca21e5dad0ec4849f2
Workflow: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48762024697

## Safety boundary

- Artifact downloads and decryption ran on an ephemeral GitHub runner.
- DOTA2_STATE_KEY was read from the repository secret; the key was never printed or written to the report.
- Decrypted files and restore target existed only in a temporary directory.
- Only a sanitized metadata report was uploaded as a short-retention Actions artifact.
- No production filesystem path, database, Actions source artifact, retention setting, or production schedule was modified.
- No production restore or deployment was performed.

## Runtime backup — real Fernet artifact

| Field | Value |
|---|---|
| Artifact | dota2-runtime-state |
| Artifact ID | 16505779055 |
| Created | 2026-12-11T09:51:53Z |
| Size | 194,386,912 bytes |
| Source workflow | 48757922581 — SUCCESS |
| Source main SHA | 7d56063ca1ac4f74eb7699c758f8c892cc43e118 |
| Outer ZIP CRC | PASS |
| Encryption envelope | FERNET_LEGACY |
| Fernet decrypt | PASS |
| Inner archive | 9 members; 724,719,395 uncompressed bytes; CRC PASS |
| Duplicate / unknown members | 0 / 0 |
| Manifest | LEGACY_UNVERIFIED — manifest member absent |

The archive contained all three required members and all six optional members. All nine files were readable and parsed; unreadable count and parse-failure count were both zero.

| Member | Size / records | Validation |
|---|---:|---|
| dota2.sqlite3 | 712,167,424 bytes | SQLite integrity PASS; FK violations 0 |
| fixtures.json | 8 fixtures | Unique id; JSON PASS |
| latest.json | 1 snapshot | JSON PASS; 64 map records, 8 post-match details, 7 series fixtures |
| historical/top10_map_history.json.gz | 230,198 maps | GZIP/JSON PASS; unique match_id; 0 duplicates/missing |
| historical/player_series_observations.json.gz | 2,415 observations | GZIP/JSON PASS; unique match_id; 0 duplicates/missing |
| calibration/model.json | 1 JSON object | PASS |
| calibration/report.json | 1 JSON object | PASS |
| calibration/series_model.json | 1 JSON object | PASS |
| calibration/series_report.json | 1 JSON object | PASS |

Map-history timestamp range: 2012-06-05 through 2026-12-10.
Player/series observation timestamp range recorded in the archive: 2023-12-08 through 2026-12-18.

### SQLite source facts

The archived database had PRAGMA user_version=0 and five application tables:

| Table | Rows |
|---|---:|
| state | 32 |
| snapshots | 288 |
| sent_events | 199 |
| map_forecast_observations | 0 |
| telegram_users | 1 |

The archived database had no WAL or SHM sidecar member.

## Separate historical calibration artifact

| Field | Value |
|---|---|
| Artifact | dota2-historical-calibration |
| Artifact ID | 16338389715 |
| Created | 2026-12-09T22:05:20Z |
| Size | 6,546,124 bytes |
| Source workflow | 48403978178 — SUCCESS |
| Source main SHA | 60ebba7dfe860325dabe4cefe5e9416a5bb7b649 |
| ZIP CRC | PASS |
| Members | Exactly 3 expected files; no duplicates |
| Inventory | 3 files parsed; 0 unreadable; 0 parse failures |

The history had 230,180 records, 230,180 unique match_id values, zero missing/duplicate IDs, and a complete-history flag. The model status was CALIBRATED; six quality checks passed.

Sample split: 201,182 total — 140,795 train, 30,198 calibration, 30,189 test.

| Holdout metric | Uncalibrated | Calibrated | Interpretation |
|---|---:|---:|---|
| Brier score | 0.246560 | 0.241835 | Improved (lower) |
| Log loss | 0.686251 | 0.676355 | Improved (lower) |
| ECE, 10 bins | 0.046172 | 0.015290 | Improved (lower) |
| Accuracy at 50% | 0.562556 | 0.560767 | Slightly lower |

The calibration improves the reported probabilistic scoring and calibration metrics; it does not improve the 50% threshold accuracy in this holdout.

## Actual-payload isolated restore

The real Fernet-decrypted runtime archive was restored to a fresh temporary target using the production durable restore journal.

- Restored file count: 9.
- Byte and logical fingerprints: PASS.
- Post-install SQLite validation: PASS.
- Restore journal cleanup: PASS.
- Repeated recovery: NO_PENDING_RESTORE.
- Generation ID: 483ba8bd10964a55a6de7cdeaa9f6733.

No production path was used as a restore destination.

## SQLite schema and WAL compatibility on the isolated copy

The restored copy was then opened through the V9 SQLite connection policy and migrated:

- user_version: 0 → 2.
- Five pre-existing table row counts preserved.
- Migration idempotency: PASS.
- opendota_match_details: created with 0 rows.
- Journal mode: WAL.
- Busy timeout: 30,000 ms.
- Foreign keys: ON.
- Synchronous: FULL.
- WAL TRUNCATE checkpoint: busy 0, log frames 0, checkpointed frames 0.
- Post-checkpoint integrity: PASS.
- Post-checkpoint foreign-key violations: 0.

This migration and checkpoint changed only the temporary restored copy.

## AES-GCM compatibility boundary

The pinned production artifact itself was Fernet legacy; actual_aesgcm_artifact_found=false.

V9 re-encrypted the actual decrypted runtime payload using AES-256-GCM v2, decrypted it again, and verified identical SHA-256. Result: PASS.

This proves the V9 AES-GCM code path against the actual historical payload bytes. It is not evidence of a stored historical production AES-GCM artifact. A real AES-GCM Actions artifact must be generated after the V9/V8 checkpoint integration is deployed and then audited separately.

## Remaining limitations

1. The current production artifact does not contain the V8 checkpoint manifest; status remains LEGACY_UNVERIFIED.
2. PR #110 remains open and unmerged. V9's base dependency must be reconciled only after PR #110 is accepted.
3. No stored production AES-GCM v2 artifact was available.
4. This audit covered two pinned Actions artifacts, not every file on the production runner filesystem.
5. No production restore, deployment, or production acceptance was performed.

## Final result

- Real Fernet artifact compatibility: PASS.
- Pinned historical artifact inventory: PASS.
- Actual-payload isolated restore: PASS.
- Legacy SQLite schema migration and WAL checkpoint: PASS.
- AES-GCM rewrap roundtrip against actual payload: PASS.
- Stored historical production AES-GCM artifact: NOT FOUND.
- Embedded V8 checkpoint manifest in current production artifact: NOT FOUND.
- Production restore/deployment: NOT PERFORMED.
