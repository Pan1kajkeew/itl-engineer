# Dota2ty SQLite reliability

Status: SQLite reliability scope is PASS_LOCKED in the V12 PR #114 lineage (V12-003, exact-head run #1313). The draft remains unmerged to protected `main`; production restore, concurrency and durability are not verified.

## Canonical database

The project continues to use one working database at `DATA_DIR/dota2.sqlite3`.
No second writable SQLite store is introduced. Application/store file-backed connections are
created through `dota2.sqlite_db.connect_sqlite`; dedicated SQLite Backup API and temporary validation connections use direct sqlite3 connections with explicit scoped lifetimes. The in-memory connection in
runtime-state validation is intentionally separate and is not an application
store.

Connection policy:

- `journal_mode=WAL`: allows readers to continue while a writer is active.
  WAL mode is persistent database state, so the helper reads the current mode
  and requests a transition only when needed.
- `busy_timeout=30000` and a 30-second connection timeout: allow transient
  writer contention to clear before SQLite reports a lock error.
- `foreign_keys=ON`: enforce declared foreign-key constraints on every
  application connection.
- `synchronous=FULL`: prioritizes durable commits for the canonical evidence
  store. This is intentionally more conservative than NORMAL; measure runtime
  cost after deployment rather than weakening durability without evidence.

SQLite still serializes writers. WAL does not make multiple writers execute
simultaneously. Callers must keep write transactions short and handle
`SQLITE_BUSY` / `SQLITE_LOCKED` as operational failures, not silently drop
writes.

## Schema migrations

`PRAGMA user_version` is the schema version source of truth. Version 1
idempotently ensures the original `state`, `snapshots`, `sent_events`,
`map_forecast_observations`, and `telegram_users` tables and their indexes.
Version 2 adds the persistent `opendota_match_details` success/deduplication
and retry-backoff ledger plus its retry lookup index. Both migrations use
`CREATE TABLE IF NOT EXISTS`; they do not drop, recreate, truncate, or
rewrite existing rows. A version-1 database is upgraded in place to version
2 inside the migration transaction.

Migrations run under `BEGIN IMMEDIATE`, or a SAVEPOINT if the caller already
has a transaction. A failure rolls back the migration scope. A database whose
schema versions below zero or newer than the running code are rejected rather than
downgraded. Future schema changes must add a new ordered migration and tests
for both a fresh database and a copy of the prior schema.

## Transaction boundaries

- A snapshot row and all associated exact-map forecast observations are saved
  in one transaction. Either both are committed or neither is.
- Telegram event insertion uses `INSERT OR IGNORE` and the affected-row count
  to preserve exactly-once ledger semantics under concurrent attempts.
- The existing connection context manager commits on success, rolls back on
  exceptions, and closes the connection.
- Retention deletes remain in the existing explicit `prune_history` method.
  The existing snapshot limit and 90-day event/map-observation windows are
  unchanged. The new OpenDota match-detail ledger is deliberately not included
  in rolling deletes so success deduplication and retry backoff survive
  collector restarts.

## Current canonical table inventory

The ordered migrations currently create six application tables. The backup
validator enumerates every non-internal SQLite table and emits its row count
plus safe state-key presence flags; it never emits state values.

| Table | Primary key | Time fields | Foreign keys | Retention behavior |
|---|---|---|---|---|
| `state` | `key` | None; values are key/value state | None declared | Not deleted by `prune_history` |
| `snapshots` | `snapshot_id` | `captured_at_utc` | None declared | Rolling limit; default 288, minimum 24 |
| `sent_events` | `event_key` | `sent_at_utc` | None declared | Default 90 days; configured minimum 7 days |
| `map_forecast_observations` | `(map_id, captured_at_utc)` | `captured_at_utc` | None declared | Default 90 days; configured minimum 7 days |
| `telegram_users` | `telegram_user_id` | `created_at_utc`, `updated_at_utc` | None declared | Not deleted by `prune_history` |
| `opendota_match_details` | `match_id` | `fetched_at_utc`, `retry_after_utc` | None declared | Not currently pruned; preserves validated detail deduplication and retry backoff across collector cycles |

The current relational schema does not define dedicated `matches`,
`series`, `teams`, `players`, `rosters`, `drafts`, or
`predictions` tables. Match/player/team and model history is carried through
snapshot JSON and the separate compressed historical artifacts:
`historical/top10_map_history.json.gz` (map calibration history) and
`historical/player_series_observations.json.gz` (series/player observations).
The calibration models and reports are separate JSON members. These artifacts
must be inventoried and checksummed independently of SQLite row counts.

The integrated staging branch includes PR #103's `opendota_match_details`
ledger. It records exact-ID successful detail fetches and failed-attempt
backoff metadata. The original PR #108 branch by itself remains schema version
1; this branch upgrades it to version 2 through a forward migration. Do not
infer that production has this table until the integration is merged and a
production restore/cycle verifies it.

## Runtime checkpoint and archive

Before an SQLite database is placed in the encrypted runtime artifact:

- The checkpoint source must already exist as a non-empty regular file. The backup helper must never let sqlite3.connect() create an empty database for a missing source or overwrite a prior backup from a zero-byte source.

1. Run `PRAGMA wal_checkpoint(FULL)`.
2. Require a valid three-value result, `busy == 0`, and all reported WAL
   frames checkpointed (when frame counts are available).
3. Use SQLite's Backup API to create a consistent standalone database file.
4. Finalize the backup in DELETE journal mode so it has no WAL/SHM dependency.
5. Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check` on the backup.
6. Only then add the backup file to the runtime ZIP and encrypt the archive.

The live database and its sidecars are removed from the ephemeral runner only
after the encrypted checkpoint has been written successfully.

Restore validation:
- Validate both the outer GitHub artifact ZIP and the encrypted inner ZIP with
  `ZipFile.testzip()` before using their members.
- Decrypt the authenticated, versioned AES-GCM v2 envelope before parsing the
  inner ZIP. Artifacts without the v2 magic header are read through the legacy
  Fernet fallback; new checkpoints are written as AES-GCM v2.
- Require the database, fixtures and latest snapshot members.
- Run SQLite `integrity_check` and `foreign_key_check` on the in-memory
  deserialized database before installation.
- Route remote artifact restore and local post-publication restore through
  `dota2.restore_journal.atomic_restore_files`.
- The restore journal records a transaction ID, generation ID, participant
  paths, old/new SHA-256 digests and a checksummed journal envelope.
- Journal states are `PREPARING`, `PREPARED`, `COMMITTING`,
  `ROLLBACK_REQUIRED` and `COMMITTED`. The journal and staged/backup files
  are fsynced; parent directories are fsynced where supported.
- All new files are staged and all old files are durably backed up before
  `PREPARED`. The old SQLite `-wal`/`-shm` files are transaction
  participants and are removed before the replacement database is installed.
  Non-database members are installed first and SQLite is installed last.
- A restart inspects the durable journal before loading runtime state. An
  interrupted `COMMITTING` transaction rolls back from verified backups;
  `PREPARING`/`PREPARED` transactions discard staging without touching live
  files; `COMMITTED` transactions only finish cleanup. Corrupt journals fail
  closed and preserve remaining recovery material.
- The same journaled path is used by remote restore and local finalization.
- Restore must run while SQLite users are quiesced. The current Actions
  workflow calls restore before constructing the Store; the filesystem journal
  does not independently enumerate or terminate external SQLite connections.

Crash-recovery fault-injection tests cover termination during preparation,
after a non-database replacement, after SQLite replacement, and after the
durable commit marker, plus corrupt-journal fail-closed behavior. These are
unit-level process-interruption simulations, not physical power-loss tests.

## Encryption formats

- New artifacts use the versioned AES-256-GCM v2 envelope.
- The AES key is derived from the existing Fernet-compatible secret using
  HKDF-SHA256 with domain separation; the v2 header is authenticated as
  associated data.
- The nonce is 96 bits and the GCM authentication tag is verified on decrypt.
- Legacy Fernet artifacts remain readable. Do not remove the fallback or
  rotate the production secret until a real v2 restore and rollback path have
  been verified against production artifacts.

## Retention and historical archive

No retention policy is changed in this integration branch. In particular,
no old snapshots, sent events, or map forecast observations are newly deleted. A separate
read-only archive/restore design is still required before proposing any change
to the existing rolling limits. The canonical production database remains the
only writable source of truth.

## Verification boundary

CI verifies unit-level connection settings, migration idempotency/rollback,
existing-row preservation, transaction rollback, parallel readers/writers,
snapshot atomicity, backup contents, integrity, foreign-key consistency,
AES-GCM/Fernet compatibility, and journal fault-injection recovery. CI does
not prove physical power-loss durability on the production filesystem, absence
of external SQLite connections, a production AES-GCM restore, production
concurrency profile, or multi-cycle equality of live historical row counts.
Those require post-merge runtime evidence and must be reported separately.


## V9 recovery verification scope

V9 adds an isolated end-to-end restore test using a real temporary SQLite database, with `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, exact member-byte checks, and Manifest v2 validation before the restore journal can become COMMITTED. The test uses synthetic generated fixtures; it is not evidence that any particular real historical production backup is compatible.

The restore journal remains crash-recoverable across multi-file installation and rollback. Callers must stop/quiesce every external SQLite connection before replacing the canonical database. The journal cannot guarantee atomicity against uncontrolled external connections or application processes that continue writing during restore. Production restore remains unverified.


## Checkpoint schema-version gate

Checkpoint validation now reads SQLite `PRAGMA user_version` and rejects negative values or versions newer than the running application's `SCHEMA_VERSION` before a checkpoint can be installed. The validated schema version is returned in the SQLite validation metrics. Versions 0 through the current supported version remain eligible for the existing forward migrations; newer databases fail closed rather than being installed and rejected later during Store initialization.
