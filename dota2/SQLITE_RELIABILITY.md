# Dota2ty SQLite reliability

Status: implementation in PR #108; not yet merged or production-verified.

## Canonical database

The project continues to use one working database at `DATA_DIR/dota2.sqlite3`.
No second writable SQLite store is introduced. File-backed connections are
created through `dota2.sqlite_db.connect_sqlite`; the in-memory connection in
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
idempotently ensures the existing `state`, `snapshots`, `sent_events`,
`map_forecast_observations`, and `telegram_users` tables and their indexes.
It uses `CREATE TABLE IF NOT EXISTS`; it does not drop, recreate, truncate, or
rewrite existing rows.

Migrations run under `BEGIN IMMEDIATE`, or a SAVEPOINT if the caller already
has a transaction. A failure rolls back the migration scope. A database whose
schema version is newer than the running code is rejected rather than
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
  The PR does not change the snapshot limit or 90-day event/map-observation
  windows.

## Runtime checkpoint and archive

Before an SQLite database is placed in the encrypted runtime artifact:

1. Run `PRAGMA wal_checkpoint(FULL)`.
2. Require a valid three-value result, `busy == 0`, and all reported WAL
   frames checkpointed (when frame counts are available).
3. Use SQLite's Backup API to create a consistent standalone database file.
4. Finalize the backup in DELETE journal mode so it has no WAL/SHM dependency.
5. Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check` on the backup.
6. Only then add the backup file to the runtime ZIP and encrypt the archive.

The live database and its sidecars are removed from the ephemeral runner only
after the encrypted checkpoint has been written successfully. Restore still
validates the database before replacing runtime files.

## Retention and historical archive

No retention policy is changed in this PR. In particular, no old snapshots,
sent events, or map forecast observations are newly deleted. A separate
read-only archive/restore design is still required before proposing any change
to the existing rolling limits. The canonical production database remains the
only writable source of truth.

## Verification boundary

CI verifies unit-level connection settings, migration idempotency/rollback,
existing-row preservation, transaction rollback, parallel readers/writers,
snapshot atomicity, backup contents, integrity, and foreign-key consistency.
CI does not prove a production restore, production concurrency profile, or
multi-cycle equality of live historical row counts. Those require post-merge
runtime evidence and must be reported separately.
