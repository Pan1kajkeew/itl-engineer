# Dota2ty P0 Acceptance Matrix

Status date: 2026-12-10

Repository: `Pan1kajkeew/itl-engineer`  
Branch: `fix/dota2ty-p0-06-sqlite-reliability-20261210`  
Evidence HEAD: `ddf39de61f10dd69719c0b6bd9773abea7dab2de`

| Area | Code | Tests | CI | Production | Evidence |
|---|---|---|---|---|---|
| SQLite | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | Canonical policy and schema migrations are implemented in `dota2/sqlite_db.py` and `dota2/store.py`; backup validation is in `dota2/github_runner.py`. Exact-head CI check runs exist, but conclusions/output are not fully retrievable as a result in this audit session. |
| Restore Journal | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | `dota2/restore_journal.py` implements PREPARING/PREPARED/COMMITTING/ROLLBACK_REQUIRED/COMMITTED recovery and tests exist in `dota2/tests/test_restore_journal.py`. Physical power loss and production restart are not verified. |
| Historical restore bypass | FAIL | FAIL | NOT VERIFIED | NOT VERIFIED | `_restore_historical_calibration_artifact()` in `dota2/github_runner.py` still reads and installs archive members through sequential `target.write_bytes(content)` and has no full `testzip()`/durable journal call. This is confirmed by exact-head source inspection. |
| Historical Integrity | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | `dota2/historical_integrity.py`, `dota2/HISTORICAL_INTEGRITY.md`, and `dota2/tests/test_historical_integrity.py` implement read-only manifests and many integrity checks. Production historical files were not supplied or inspected. |
| Backup | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | `save_runtime_state()` in `dota2/github_runner.py` uses SQLite Backup API and explicitly requires `dota2.sqlite3`, `fixtures.json`, and `latest.json`; optional history/model members are omitted when absent. Manifest/history completeness is not included in the checkpoint. |
| AES-GCM | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | V2 AES-GCM/HKDF implementation and legacy Fernet fallback are in `dota2/github_runner.py`; negative tests and compatibility tests are present under `dota2/tests/test_github_runner.py`. Test-only validation and exact-head CI retrieval are not production proof. |
| Data Pipeline | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | Provider, normalization, storage, collector, live, calibration, audit, API, dashboard and Telegram modules exist, but a complete end-to-end production contract audit is not documented here. No production data was tested. |
| Prediction | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | Calibration/report and live/rule analysis modules exist. Temporal leakage, independent Brier/log-loss evidence, sample sizes and real data confidence intervals remain unverified. |
| API | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `dota2/api.py` and static/API tests exist in the repository, but exact status and full contract results were not established in this audit session. |
| Dashboard | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | Dashboard assets/tests exist, but exact branch validation results require complete CI evidence and browser/data verification. |
| Telegram | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | Telegram authorization, polling, delivery and deduplication code exist; live and notification parity are not production-verified. |

## Confirmed exact-head findings

1. PR #108 is open and draft. Exact recorded HEAD: `ddf39de61f10dd69719c0b6bd9773abea7dab2de`.
2. `main` remains at `7d56063ca1ac4f74eb7699c758f8c892cc43e118` in this audit.
3. No merge or change to `main` was performed.
4. The separate historical calibration refresh bypass is a confirmed P0 defect and remains open.
5. No production historical archive/database was downloaded or decrypted in this audit.
6. No production record counts, date ranges, completeness claims or Production PASS status can be made.

## Backup completeness policy

Required members:

- `dota2.sqlite3`
- `fixtures.json`
- `latest.json`

Optional recognized members:

- `historical/top10_map_history.json.gz`
- `historical/player_series_observations.json.gz`
- `calibration/model.json`
- `calibration/report.json`
- `calibration/series_model.json`
- `calibration/series_report.json`

Required members missing at save time must fail closed. Optional omissions must be reported in save metrics and must not be presented as proof of historical/model completeness. Timestamped snapshots and output directories are not a complete backup unless explicitly inventoried and included in a future tested manifest/checkpoint contract.

## Restore acceptance gaps

- Route `_restore_historical_calibration_artifact()` through `atomic_restore_files()`.
- Validate outer and inner archives with full ZIP CRC tests before member use.
- Validate the history gzip and model/report JSON structures before journal staging.
- Add fault injection for staging, commit marker, partial replacement, rollback and post-commit cleanup.
- Embed or compare a historical integrity manifest before declaring restore consistency.

## Status definitions

- PASS: verified by exact code, tests and CI/production evidence as applicable.
- FAIL: a confirmed defect or missing mandatory requirement.
- PARTIAL: implemented with open verification or remaining gaps.
- NOT VERIFIED: no sufficient evidence in this audit.
- BLOCKED: external production access or owner action is required.
