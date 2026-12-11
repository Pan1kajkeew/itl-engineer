# Dota2ty P0 Acceptance Matrix

Status date: 2026-12-10

Repository: `Pan1kajkeew/itl-engineer`  
Branch: `integration/dota2ty-mainline-20261210`  
Last fully CI-verified code HEAD: `79b7da52eee7edb4ab3676f283ccc6a887b430f7`

| Area | Code | Tests | CI | Production | Evidence |
|---|---|---|---|---|---|
| SQLite | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Canonical WAL/FULL policy and transactional migrations preserved. Integration adds schema v2 with the persistent `opendota_match_details` ledger; migration v1→v2 is forward-only. New migration/backoff tests are added but await integration CI. |
| Restore Journal | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | `dota2/restore_journal.py` journals both SQLite runtime generations and file-only historical calibration generations. Fault-injection tests cover staging, partial replace, rollback and committed cleanup. Physical power loss and production restart are not proved. |
| Historical restore | PASS (code path) | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Historical ZIP CRC, exact member uniqueness, GZIP/JSON validation and file-only journaled replacement are implemented. The dedicated journal is recovered before reading calibration metadata. |
| Historical Integrity | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Read-only manifests, file/GZIP/ZIP/SQLite checks, deterministic logical hashes and inventory docs exist. Production historical files have not been scanned. |
| Backup | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | SQLite Backup API, mandatory-member fail-closed behavior and optional-member completeness status are implemented. The checkpoint does not yet embed a versioned historical integrity manifest. |
| AES-GCM | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | AES-256-GCM v2/HKDF and legacy Fernet reads remain; negative tests exist. Production v2 restore is not verified. |
| OpenDota provider | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Provider quotas, request budgeting, successful detail deduplication and persisted retry/backoff are integrated. Quota behavior with production credentials has not been verified. |
| Scheduler | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Native cron/fallback diagnostics are integrated across collector, API, dashboard and scheduler tests. Production cadence still needs post-merge observation. |
| API | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Quality endpoint combines provider-budget and scheduler status data; API/static API tests include both contracts. |
| Dashboard | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Native cron/fallback and source diagnostics are displayed in the dashboard. Static JavaScript validation passed on run #1142 for exact head `79b7da52eee7edb4ab3676f283ccc6a887b430f7`. |
| Telegram | PARTIAL | PARTIAL | SUCCESS — run #1142 on `79b7da52eee7edb4ab3676f283ccc6a887b430f7` | NOT VERIFIED | Standalone polling is disabled unless `TELEGRAM_UPDATES_MODE=standalone`; GitHub Actions remains the designated poller in the free runtime path. Ownership regression test is added. |
| Prediction | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | Temporal leakage, independent holdout metrics, sample sizes, confidence intervals and production calibration are still open. No forecast accuracy claim is made. |

## Confirmed exact-head findings

1. The integration branch is based on PR #108 HEAD `ecd5d8df8d894a831906052deabd126651238b6e`; PR #108 remains open/Draft and is not merged.
2. `main` remains at `7d56063ca1ac4f74eb7699c758f8c892cc43e118`; it was not changed.
3. PRs #103, #104, #106, #107, #102 and #105 are represented in this staging integration with explicit source ancestry and documented conflict resolutions.
4. The integrated SQLite schema is version 2; migration preserves v1 rows and adds the OpenDota match-detail deduplication/backoff table.
5. Historical calibration refresh uses a separate file-only Durable Restore Journal and does not alter SQLite or its sidecars.
6. The integration branch has not been merged or deployed. Full CI succeeded on the documentation HEAD `79b7da52eee7edb4ab3676f283ccc6a887b430f7`; the next doc-only commit will trigger another CI run.
7. No production historical archive/database was downloaded or decrypted in this audit.
8. No production row counts, date ranges, completeness claims or Production PASS status can be made.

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
- History GZIP decompression/JSON and model/report JSON object structure are validated before journal staging.
- File-only restore success and process-interruption rollback tests are added; existing journal tests cover staging, partial replacement, rollback and post-commit cleanup.
- Embed or compare a historical integrity manifest before declaring restore consistency.

## Controlled integration and deferred branches

Integrated on `integration/dota2ty-mainline-20261210`: PR #108 foundation, #103 OpenDota quota/dedup, #106 scheduler diagnostics, #104 Telegram ownership, #107 runtime snapshot metrics, and #102/#105 research/audit documents.

Deferred: #60 player identity/roster history and #74 owner Top-10 holdout diagnostics because their branches are 49 and 43 commits behind current main respectively and overlap core collectors/models. #61 and #30 are historical docs against older repository states. They are retained for rebase/reconciliation, not discarded or merged unchanged. Old archive/data bridge branches are not code merge candidates.

No branch was deleted or force-updated. The full branch integration rationale is documented in `dota2/DOTA2TY_BRANCH_INTEGRATION.md`.

## Status definitions

- PASS: verified by exact code, tests and CI/production evidence as applicable.
- FAIL: a confirmed defect or missing mandatory requirement.
- PARTIAL: implemented with open verification or remaining gaps.
- NOT VERIFIED: no sufficient evidence in this audit.
- BLOCKED: external production access or owner action is required.


## Integration branch acceptance update — 2026-12-10

- Added file-only mode to `dota2/restore_journal.py`; it journals non-SQLite artifact generations without touching the canonical SQLite database or WAL/SHM sidecars.
- Routed `_restore_historical_calibration_artifact()` through that journal.
- Recover an interrupted calibration journal before reading local calibration report metadata.
- Validate the historical artifact ZIP CRC before reading members; require exactly one match for each required member.
- Validate GZIP decompression and JSON parsing for map history, and JSON object structure for model/report before staging.
- Added regression coverage for file-only success, interrupted multi-file rollback, corrupted ZIP rejection and malformed GZIP/JSON rejection.
- Integration code HEAD `79b7da52eee7edb4ab3676f283ccc6a887b430f7` was validated by Dota 2 Intelligence CI run #1142 (`48559136622`): 364 Python tests completed successfully, Python compile succeeded, dashboard JavaScript validation succeeded, and container build succeeded. Production validation is not claimed.

- Runtime checkpoint save metrics now report all expected optional history/model members, the missing optional-member list, and an explicit `PARTIAL_OPTIONAL_ARTIFACTS_MISSING` status. A regression assertion covers this behavior.


## Integrated feature scope (staging only)

- PR #103: OpenDota request budget, provider adapter/quota reporting, persistent match-detail deduplication and retry/backoff ledger. `store.py` is upgraded from schema version 1 to version 2 without dropping or rewriting existing rows.
- PR #106: native cron/fallback cadence diagnostics and related scheduler/API/dashboard changes.
- PR #104: standalone Telegram polling requires explicit `TELEGRAM_UPDATES_MODE=standalone`; the GitHub Actions collector remains the production polling owner in the documented free architecture.
- PR #107: snapshot-level checkpoint metrics are being integrated into the existing AES-GCM + durable restore implementation; metrics are counts/status only and do not emit player or user payloads.
- PR #102/#105: provider adoption comparison and full audit baseline documents are retained as source documents; production readiness remains subject to current evidence, not their historical conclusions.

The full branch disposition and conflict-resolution record is in `dota2/DOTA2TY_BRANCH_INTEGRATION.md`.

This branch is not merged or deployed. Exact-head CI and runtime production acceptance are required before merge.


## Final integration evidence

- Main base: `7d56063ca1ac4f74eb7699c758f8c892cc43e118`.
- Integration branch: `integration/dota2ty-mainline-20261210`.
- CI run #1142 is green on code HEAD `79b7da52eee7edb4ab3676f283ccc6a887b430f7`: 364 tests, compile, dashboard JS and container build all succeeded.
- Consolidated PR: #109 (Draft, open, not merged).
- Merge/deployment status: not performed.


## P0-10 V8 checkpoint manifest integration — implementation status

- Added `checkpoint_manifest.py` with manifest format v2, deterministic canonical JSON, generation ID, member SHA-256, data fingerprint, and a manifest fingerprint that deliberately excludes volatile `created_at_utc`.
- The encrypted checkpoint save path reads the selected source members into memory once, builds the manifest from those exact bytes, and writes the manifest as a separate ZIP member. Required members remain SQLite, fixtures and latest snapshot; missing required members block artifact replacement. Optional omissions are recorded as `PARTIAL_OPTIONAL_ARTIFACTS_MISSING`.
- Manifest validation checks archive/member set equality, duplicate and unsafe paths, SHA-256, JSON/GZIP parsing, SQLite `integrity_check`, `foreign_key_check`, schema fingerprint, table row counts and a deterministic logical row digest.
- Restore retains the legacy no-manifest path and labels it `LEGACY_UNVERIFIED`; Fernet and AES-GCM decryption paths are unchanged.
- Durable restore now accepts a post-install semantic validator. The runtime restore callback re-reads installed files, compares their bytes, rechecks SQLite and revalidates the manifest before the journal can write `COMMITTED`. Validator failure is handled by the journal rollback path while old backups still exist.
- Directory symlink inventory now checks `is_symlink()` before `is_dir()`; CSV structure checks and optional PyArrow Parquet inspection are included in the historical manifest.
- Retry sleep is capped by a per-request cumulative budget (default 30 seconds, configurable up to 120 seconds). This is not yet a collector-wide remaining-time deadline; do not treat F-01 as fully closed until that integration is implemented and tested.
- This is source/CI evidence only. No production restore or deployment was performed. External SQLite connections still must be quiesced by the caller.



## V9 continuation — collector deadline and recovery evidence

V9 adds a shared monotonic execution deadline to `SnapshotCollector.build()`. The deadline is propagated to OpenDota HTTP requests/retries, PandaScore requests, scheduler-health API requests, and explicit detail-collection pacing. Request timeout, per-request retry-sleep budget, Collector deadline, and the outer GitHub Actions job timeout remain distinct controls. See `V9_COLLECTOR_DEADLINE_REPORT.md`.

An isolated encrypted checkpoint → Manifest v2 → simulated data loss → restore → semantic verification test is added in `tests/test_recovery_e2e.py`. It uses generated synthetic fixtures and does not establish compatibility with real historical encrypted artifacts. See `V9_RECOVERY_E2E_REPORT.md`.

Crash injection coverage is expanded and mapped by test name in `RESTORE_FAULT_INJECTION_MATRIX.md`. All V9 results remain PARTIAL until CI passes on the exact final V9 HEAD; production acceptance has not been performed.
