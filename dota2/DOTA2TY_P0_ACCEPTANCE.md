# Dota2ty P0 Acceptance Matrix

Status date: 2026-12-10

Repository: `Pan1kajkeew/itl-engineer`  
Branch: `fix/dota2ty-p0-06-sqlite-reliability-20261210`  
Evidence HEAD: `3e2a4d9d539d7814b3dd1e47364507e100d82482`

| Area | Code | Tests | CI | Production | Evidence |
|---|---|---|---|---|---|
| SQLite | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | Canonical policy and schema migrations are implemented in `dota2/sqlite_db.py` and `dota2/store.py`; backup validation is in `dota2/github_runner.py`. Exact-head CI check runs exist, but conclusions/output are not fully retrievable as a result in this audit session. |
| Restore Journal | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | `dota2/restore_journal.py` implements PREPARING/PREPARED/COMMITTING/ROLLBACK_REQUIRED/COMMITTED recovery and tests exist in `dota2/tests/test_restore_journal.py`. Physical power loss and production restart are not verified. |
| Historical restore bypass | PASS (code path) | PARTIAL (regression/fault tests added) | PENDING exact-head CI | NOT VERIFIED | Historical archive now receives full ZIP CRC validation, exact-one-member checks, GZIP/JSON validation, and a separate file-only Durable Restore Journal transaction. The journal is recovered before local calibration state is read. CI must pass on the final head; production restore remains unverified. |
| Historical Integrity | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | `dota2/historical_integrity.py`, `dota2/HISTORICAL_INTEGRITY.md`, and `dota2/tests/test_historical_integrity.py` implement read-only manifests and many integrity checks. Production historical files were not supplied or inspected. |
| Backup | PARTIAL | PARTIAL | PENDING exact-head CI | NOT VERIFIED | `save_runtime_state()` uses SQLite Backup API and fails closed for missing required members. It now reports the complete expected optional-member set, omissions, and `PARTIAL_OPTIONAL_ARTIFACTS_MISSING` status rather than silently implying completeness. No historical manifest is embedded in the checkpoint yet. |
| AES-GCM | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | V2 AES-GCM/HKDF implementation and legacy Fernet fallback are in `dota2/github_runner.py`; negative tests and compatibility tests are present under `dota2/tests/test_github_runner.py`. Test-only validation and exact-head CI retrieval are not production proof. |
| Data Pipeline | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | Provider, normalization, storage, collector, live, calibration, audit, API, dashboard and Telegram modules exist, but a complete end-to-end production contract audit is not documented here. No production data was tested. |
| Prediction | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | Calibration/report and live/rule analysis modules exist. Temporal leakage, independent Brier/log-loss evidence, sample sizes and real data confidence intervals remain unverified. |
| API | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `dota2/api.py` and static/API tests exist in the repository, but exact status and full contract results were not established in this audit session. |
| Dashboard | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | Dashboard assets/tests exist, but exact branch validation results require complete CI evidence and browser/data verification. |
| Telegram | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | Telegram authorization, polling, delivery and deduplication code exist; live and notification parity are not production-verified. |

## Confirmed exact-head findings

1. PR #108 is open and draft. Exact recorded HEAD for this update: `95a23db4e7adaff6d2f449c06c2b87554d8788c6`.
2. `main` remains at `7d56063ca1ac4f74eb7699c758f8c892cc43e118` in this audit.
3. No merge or change to `main` was performed.
4. The separate historical calibration refresh bypass was confirmed and has been routed through a dedicated file-only Durable Restore Journal transaction in this update. Exact-head CI and production behavior remain to be verified.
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

- Historical calibration refresh now uses `atomic_restore_files(..., database_name=None)` with its own journal, leaving the live SQLite database and sidecars untouched.
- Historical calibration artifact ZIP is validated with `ZipFile.testzip()` before member use; ambiguous duplicate member matches are rejected.
- Validate history GZIP decompression/JSON and model/report JSON object structure before journal staging.
- Add file-only restore success and process-interruption rollback tests; existing journal tests cover staging, partial replacement, rollback and post-commit cleanup.
- Embed or compare a historical integrity manifest before declaring restore consistency.

## Status definitions

- PASS: verified by exact code, tests and CI/production evidence as applicable.
- FAIL: a confirmed defect or missing mandatory requirement.
- PARTIAL: implemented with open verification or remaining gaps.
- NOT VERIFIED: no sufficient evidence in this audit.
- BLOCKED: external production access or owner action is required.


## Historical calibration restore remediation — 2026-12-10

- Added file-only mode to `dota2/restore_journal.py`; it journals non-SQLite artifact generations without touching the canonical SQLite database or WAL/SHM sidecars.
- Routed `_restore_historical_calibration_artifact()` through that journal.
- Recover an interrupted calibration journal before reading local calibration report metadata.
- Validate the historical artifact ZIP CRC before reading members; require exactly one match for each required member.
- Validate GZIP decompression and JSON parsing for map history, and JSON object structure for model/report before staging.
- Added regression coverage for file-only success, interrupted multi-file rollback, corrupted ZIP rejection and malformed GZIP/JSON rejection.
- Latest code evidence HEAD: `3e2a4d9d539d7814b3dd1e47364507e100d82482`. The earlier exact-head CI run for `a497d09d5250c730e1ab0d888c38f144332233cb` passed 332 tests, compile, dashboard validation and container build; the latest backup-metrics addition still requires its own exact-head CI. Production validation is not claimed.

- Runtime checkpoint save metrics now report all expected optional history/model members, the missing optional-member list, and an explicit `PARTIAL_OPTIONAL_ARTIFACTS_MISSING` status. A regression assertion covers this behavior.
