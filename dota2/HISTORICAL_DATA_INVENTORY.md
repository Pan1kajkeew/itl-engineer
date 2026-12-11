# Dota2ty Historical Data Inventory

Status: pinned production Actions artifacts inventoried read-only; full production runtime filesystem NOT SCANNED.
Audit date: 2026-12-11
Branch: fix/dota2ty-v9-recovery-proof-deadline
Reference head: ad0d15ae18e7361307a050ca21e5dad0ec4849f2

## Scope and evidence boundary

This inventory combines source-code contracts with a read-only inspection of two pinned GitHub Actions production artifacts. The runtime artifact was downloaded and decrypted only inside an ephemeral GitHub runner using the repository secret; the secret and decrypted payload were not emitted. The decrypted archive was extracted into a temporary directory, inventoried, and restored into a separate temporary target. No production filesystem path was written, no Actions artifact was changed/deleted, and no production restore was attempted. This is an artifact-level inventory, not a recursive scan of every production runner directory.

## Canonical runtime checkpoint members

`dota2/github_runner.py::save_runtime_state` explicitly considers these nine archive members:

| Archive member | Source | Role | Required by restore | Backup inclusion |
|---|---|---|---|---|
| `dota2.sqlite3` | SQLite Backup API copy of `DB_PATH` | Canonical relational/runtime state | Yes | Included; checkpoint copy is validated |
| `fixtures.json` | `FIXTURES_PATH` | Fixture/schedule state | Yes | Included when present; absence blocks save |
| `latest.json` | `LATEST_PATH` | Latest published snapshot | Yes | Included when present; absence blocks save |
| `historical/top10_map_history.json.gz` | `historical_calibration.py` | Primary map history / calibration input | No | Optional member |
| `calibration/model.json` | `historical_calibration.py` | Derived map model | No | Optional member |
| `calibration/report.json` | `historical_calibration.py` | Derived map calibration report | No | Optional member |
| `historical/player_series_observations.json.gz` | `series_model.py` | Player/series observations and fetch attempts | No | Optional member |
| `calibration/series_model.json` | `series_model.py` | Derived series model | No | Optional member |
| `calibration/series_report.json` | `series_model.py` | Derived series report | No | Optional member |

Optional members are omitted when their source path does not exist, but the integrated checkpoint now reports the full expected optional-member set, omissions, and an explicit `COMPLETE` or `PARTIAL_OPTIONAL_ARTIFACTS_MISSING` status. This is diagnostic completeness, not proof that optional history is complete or that a historical manifest is embedded in the checkpoint.

The encrypted member is written as data/runtime-state.enc. V9 writes use the authenticated AES-256-GCM v2 envelope; the reader retains legacy Fernet compatibility. The inner ZIP stores already compressed .gz members without another DEFLATE pass. The outer GitHub Actions artifact wraps the encrypted file. The pinned current-main runtime artifact inspected on 2026-12-11 used a legacy Fernet envelope and did not contain dota2ty-checkpoint-manifest.json; its manifest status is LEGACY_UNVERIFIED. No stored production AES-GCM v2 artifact was found in the pinned artifact.

## Historical and model source definitions

### Map history

- Path: `historical/top10_map_history.json.gz`.
- Writer/reader: `dota2/historical_calibration.py`, including `_write_gzip_json` and `_read_gzip_json`.
- Source: OpenDota pro-match pagination and team-match enrichment.
- Normalized map business key: `match_id`.
- Time field in normalized match rows: `start_time` (Unix timestamp).
- Deduplication: `deduplicate_matches` selects by `match_id` and rejects contradictory identity/result rows.
- Backfill starts provider pagination from timestamp zero; actual coverage depends on provider response and completion metadata.
- Actual record count, first/last timestamp, compression integrity, and duplicate count: NOT VERIFIED against production bytes.

### Player / series observations

- Path: `historical/player_series_observations.json.gz`.
- Writer/reader: `dota2/series_model.py`, `_read_observation_state`, `_write_observations`.
- JSON root: object with `schema_version`, `updated_at_utc`, `observations`, and `fetch_attempts`.
- Declared schema version in current writer: 2.
- Observation business key: `match_id`; current update path builds a dictionary keyed by this field.
- Fetch-attempt keys are match IDs; values track attempts, last attempt, retry time, and error metadata.
- Observation time coverage and actual observation count: NOT VERIFIED against production bytes.

### Calibration and model artifacts

- Map model: `calibration/model.json`.
- Map report: `calibration/report.json`; report includes `trained_at_utc` and source artifact provenance fields may be added by restore.
- Series model: `calibration/series_model.json`.
- Series report: `calibration/series_report.json`.
- These are derived artifacts, not substitutes for their primary historical inputs.
- Exact schema/version and training date ranges must be read from each actual file; do not infer them from filenames.

### Separate historical calibration artifact path

`github_runner.py::_restore_historical_calibration_artifact` refreshes map history, model, and report from a separate Actions artifact. In the integration branch the archive receives a full `ZipFile.testzip()` CRC pass, each required member must match exactly once, the history GZIP/JSON and model/report JSON are parsed before staging, and the three files are installed via a dedicated file-only `atomic_restore_files(..., database_name=None)` transaction. Its journal is recovered before local calibration metadata is read. The calibration-only journal does not touch the canonical SQLite database or its WAL/SHM sidecars.

## SQLite inventory (integration staging schema)

Schema version is read from `PRAGMA user_version`; current migration version is 2. Version 1 creates the original five application tables; version 2 adds the OpenDota match-detail retry/deduplication ledger. The source defines these six application tables:

| Table | Primary key | Time fields | Notes |
|---|---|---|---|
| `state` | `key` | None | Runtime key/value state; values must never be emitted in a manifest |
| `snapshots` | `snapshot_id` | `captured_at_utc` | Snapshot JSON payload is stored in `payload_json`; rolling limit defaults to 288 |
| `sent_events` | `event_key` | `sent_at_utc` | Exactly-once delivery ledger; default retention 90 days |
| `map_forecast_observations` | `(map_id, captured_at_utc)` | `captured_at_utc` | Forecast JSON is stored in `forecast_json`; default retention 90 days |
| `telegram_users` | `telegram_user_id` | `created_at_utc`, `updated_at_utc` | User records; not deleted by `prune_history` |
| `opendota_match_details` | `match_id` | `fetched_at_utc`, `retry_after_utc` | Successful exact-ID detail deduplication and failed-attempt retry/backoff state; not currently pruned |

The schema currently declares no foreign keys for these six tables. A manifest must still execute `PRAGMA foreign_key_check` and report its result. Do not infer the existence of dedicated matches, series, teams, players, rosters, drafts, or predictions tables. Provider request budgeting is exposed by the collector's quota report; the persistent match-detail deduplication/backoff ledger is now included in the integration staging schema, not in the original PR #108 branch.

## Other runtime/output artifacts discovered in source

`collector.py` writes:
- `dota2/output/snapshot_YYYYMMDD_HHMMSS.json`
- `dota2/output/latest.json`

It also writes or manages output groups:
- `dota2/output/live/`
- `dota2/output/prematch/`
- `dota2/output/prematch_maps/`
- `dota2/output/maps/`
- `dota2/output/bundles/`

The source retention policy keeps up to 288 timestamped snapshot files by default and removes files in the five groups older than 14 days by default (minimum two days). These output paths are not among the nine explicit members in `save_runtime_state`; only `latest.json` is. Their business role, reproducibility, publication destination, and whether they are purely derived caches must be confirmed before deciding whether they are required historical sources or safely regenerable output.

Other runtime files and directories must be discovered from an actual runtime-root filesystem scan. Unknown extensions and unknown files must not be silently excluded.

## Backup/restore coverage and gaps

1. The canonical SQLite checkpoint is made through SQLite Backup API after a FULL WAL checkpoint, finalized in DELETE journal mode, and checked with `integrity_check` and `foreign_key_check`.
2. The encrypted runtime ZIP includes the nine explicit candidate members above, but only three are mandatory. Optional omissions are not currently surfaced as a completeness failure.
3. The restore path requires SQLite, fixtures, and latest snapshot; it restores any recognized optional member found in the ZIP.
4. The primary runtime restore and separate historical calibration refresh both use durable restore journals; the calibration refresh has its own file-only journal and full ZIP CRC/payload validation.
5. Timestamped output snapshots and the five output groups are not included as separate checkpoint members. SQLite may contain rolling snapshot payloads, but that does not prove parity for all output files.
6. No Historical Integrity Manifest is currently part of the checkpoint contract.
7. No production byte-level or logical before/after restore comparison has been established by this source audit.
9. The pinned production SQLite database had PRAGMA user_version=0; an isolated copy migrated to schema version 2 with all 5 existing table row counts preserved. The new opendota_match_details table was created empty and the migration was idempotent.
8. The integration schema is version 2 and includes `opendota_match_details`; the original PR #108 branch is version 1.

## Confirmed identity and time fields for manifest logic

Use only keys supported by current writers/readers:
- SQLite primary keys from `PRAGMA table_info` (source of truth at runtime).
- Map history: `match_id`; `start_time`.
- Player-series observations: `match_id`; inspect actual observation time fields rather than guessing.
- Fixtures: `id`; `scheduled_start_utc` (where present).
- Snapshot JSON: `snapshot_id`; `captured_at_utc`.
- Calibration report: `trained_at_utc`.
- Series report: inspect actual writer schema before selecting time fields.

Do not count duplicates using arbitrary field combinations. When the expected key or schema is absent, report duplicate status as `not_verified`.

## Required next actions

1. Add a read-only recursive runtime inventory that includes unknown files by default.
2. Implement a versioned Historical Integrity Manifest with file hashes, decompressed hashes, ZIP/GZIP validation, SQLite schema and table row digests, record counts, confirmed-key duplicate checks, and UTC ranges.
3. Add manifest verification and comparison commands; keep manifest output outside the scanned source root or explicitly exclude only the output file.
4. Include a manifest in future checkpoints only after its generation and restore semantics are tested.
5. The separate calibration artifact refresh is routed through its own file-only journaled transaction with ZIP CRC and GZIP/JSON validation; regression tests cover interrupted rollback and malformed inputs.
6. Classify output folders as primary, derived/reproducible, or ephemeral only after inspecting their writers, readers, and consumers.
7. Run the manifest against an isolated, quiesced production snapshot; do not decrypt or mutate production state as part of this source-only stage.


## V8 checkpoint manifest integration

The new encrypted checkpoint format embeds `dota2ty-checkpoint-manifest.json` (format v2). Its inventory describes the exact archive member bytes and includes SHA-256 values, JSON/GZIP validation and SQLite integrity/schema/table-count/logical-row fingerprints. Optional omissions are explicit; missing required members block save.

This checkpoint manifest is distinct from the full recursive runtime historical inventory described above. It does not silently promote unknown formats to verified. Parquet is semantically inspected when PyArrow is available; V9 CI verified FULL_VALIDATION on generated fixtures with PyArrow 26.0.1 and HASH_ONLY behavior without PyArrow.

Parquet FULL_VALIDATION is verified only for generated fixtures with PyArrow installed; the pinned production archive contained no Parquet member. Pinned production artifact inventory and isolated actual-artifact restore are now verified. A full recursive production filesystem scan and any production restore remain NOT PERFORMED.


## V9 verification boundary

The V9 isolated recovery E2E test creates its own synthetic historical fixtures in a temporary directory. It does not scan, copy, modify, or claim verification of production historical artifacts. Existing inventory records remain preserved. Real historical Fernet compatibility is PASS against artifact 16505779055. The actual payload was re-encrypted/decrypted with V9 AES-GCM v2 and SHA-256 matched, but no stored production AES-GCM artifact was available. Pinned production artifact inventory and actual-artifact isolated restore are PASS; full runtime filesystem scan and production restore remain NOT PERFORMED. V9 CI validated generated Parquet fixtures with PyArrow installed; the pinned production archive contained no Parquet file. No retention policy was changed and no historical artifact was deleted.


## V9 read-only production artifact audit — 2026-12-11

Audit report: V9_PRODUCTION_READONLY_AUDIT.md
Exact-head workflow: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48762024697
Exact tested V9 SHA: ad0d15ae18e7361307a050ca21e5dad0ec4849f2

### Pinned runtime artifact

- Artifact: dota2-runtime-state, ID 16505779055, 194,386,912 bytes.
- Source: successful main workflow run 48757922581, main SHA 7d56063ca1ac4f74eb7699c758f8c892cc43e118.
- Encryption: legacy Fernet; real decrypt PASS.
- Inner ZIP: CRC PASS, 9 members, 724,719,395 uncompressed bytes, no duplicate or unknown members.
- Inventory: 9/9 readable, 0 parse failures, 0 unreadable.
- Member types: 6 JSON, 2 GZIP, 1 SQLite.
- Manifest: absent; status LEGACY_UNVERIFIED.

### Historical records in the runtime artifact

| Member | Records | Identity check | UTC range |
|---|---:|---|---|
| historical/top10_map_history.json.gz | 230,198 | unique match_id, 0 duplicates/missing | 2012-06-05 — 2026-12-10 |
| historical/player_series_observations.json.gz | 2,415 | unique match_id, 0 duplicates/missing | 2023-12-08 — 2026-12-18 |
| fixtures.json | 8 | unique id | 2026-12-11 — 2026-12-14 |

### SQLite facts

- File size: 712,167,424 bytes.
- Source user_version: 0.
- SQLite integrity: PASS; foreign-key violations: 0.
- Existing table rows: state 32, snapshots 288, sent_events 199, map_forecast_observations 0, telegram_users 1.
- The source database had no WAL/SHM sidecars in the artifact.

### Separate historical calibration artifact

- Artifact: dota2-historical-calibration, ID 16338389715, 6,546,124 bytes.
- Source: successful main workflow run 48403978178, main SHA 60ebba7dfe860325dabe4cefe5e9416a5bb7b649.
- ZIP CRC PASS; exactly 3 expected members; 0 duplicate members; all 3 files parsed.
- History: 230,180 records, unique match_id, 0 duplicates/missing, complete-history flag true.
- Model status CALIBRATED; 6 quality checks passed; 201,182 samples (140,795 train / 30,198 calibration / 30,189 test).

### Isolated restore and migration

- Restored all 9 runtime archive members into a temporary target through the durable restore journal.
- Byte and logical fingerprints matched; post-install SQLite validation passed; journal was cleaned; repeated recovery returned NO_PENDING_RESTORE.
- On the isolated restored copy only, migration moved user_version 0 → 2.
- All 5 pre-existing table row counts were preserved; migration was idempotent; opendota_match_details was created with 0 rows.
- SQLite policy verified: WAL, busy timeout 30,000 ms, foreign keys ON, synchronous FULL; TRUNCATE checkpoint completed; post-checkpoint integrity PASS and FK violations 0.
- No production path, source artifact, retention policy, or production database was modified.
