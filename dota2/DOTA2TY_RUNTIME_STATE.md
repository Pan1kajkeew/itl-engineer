# Dota2ty — Runtime State Integrity, Restore and Size Audit

> Historical evidence record. The production measurements below describe the specific Actions runs inspected at 2026-12-10 11:30 UTC. They are retained for auditability and must not be presented as current production status.

**Original evidence branch:** `feat/dota2ty-p0-05-runtime-state-audit-metrics-20261210`  
**Integrated branch:** `integration/dota2ty-mainline-20261210`  
**Audit timestamp:** 2026-12-10 11:30 UTC  
**Status:** Historical production evidence recorded at the timestamp below; snapshot-level metric instrumentation is being integrated with the durable restore and checkpoint implementation. The three-cycle measurements are not a claim about the current production runtime.

## Existing production pipeline

The existing GitHub Actions runner:
1. Lists the previous `dota2-runtime-state` artifact.
2. Selects the newest complete, decryptable checkpoint; skips corrupt/incomplete artifacts and can fall back to the previous valid artifact.
3. Decrypts and validates SQLite before atomically restoring the files.
4. Runs the collector against the restored canonical SQLite.
5. Saves a complete encrypted checkpoint.
6. Restores that same-cycle checkpoint for post-publication scheduler finalization.
7. Saves the finalized checkpoint again and uploads it.

The duplicate save is intentional in the current two-process workflow: the finalizer is a separate process and must restore the encrypted checkpoint before changing scheduler state. Removing the first save would reduce recovery protection if finalization or the runner fails.

Required members: `dota2.sqlite3`, `fixtures.json`, `latest.json`. Optional members include map/series calibration models and reports plus compressed historical player/map observations.

## Observed production evidence — three consecutive cycles

Three consecutive successful fallback runs were inspected:

| Cycle | Run | Restored artifact | Newly uploaded artifact |
|---|---:|---:|---:|
| A | #446 / `48532997985` | `16400400379` | `16399463942` |
| B | #447 / `48533907276` | `16399463942` | `16399897339` |
| C | #448 / `48534770634` | `16399897339` | `16398719329` |

This proves the A→B→C artifact handoff and successful decryption/restore of each preceding checkpoint.

### SQLite and archive metrics

Across all three restore operations:
- `PRAGMA integrity_check`: `ok`.
- SQLite state rows: 32.
- Telegram sent-event rows: 187.
- Restored members: 9, including the canonical SQLite, fixtures, latest snapshot, calibration models/reports and compressed historical files.
- Restored payload: approximately 723.06–723.07 MB.
- Restore duration: 8.62–13.61 seconds.

Across the six checkpoint saves (collector save + post-finalizer save per run):
- SQLite file: 712,065,024 bytes.
- ZIP archive: approximately 144.76–144.84 MB.
- Fernet-encrypted artifact: approximately 193.02–193.12 MB.
- Save duration: approximately 5.12–6.37 seconds per save.
- The largest member is SQLite at approximately 137.07 MB after DEFLATE level 1.
- Already-gzipped history members are stored without recompressing.

The uploaded GitHub artifacts were approximately 193 MB and had seven-day expiration. The existing workflow retention policy keeps a small rolling set; no historical rows were deleted by this audit.

### Latest canonical snapshot counts

Snapshot `532d96b3-c548-401a-b91f-ebddccfa4e34`, captured `2026-12-10T11:28:25Z`:
- 74 map records.
- 8 post-match detail records in the snapshot.
- 6 series fixtures.
- 846 usable series-model examples.
- 54 Top-150 teams.
- 10 historical Top-10 teams.
- 0 map probability forecasts in this snapshot.

These are snapshot-level counts, not SQLite table row counts. The model's series examples are not equivalent to the number of completed series.

## Gaps in the previous checkpoint diagnostics

Before this branch, checkpoint validation logged only:
- `integrity_check`;
- `state` row count;
- `sent_events` row count.

It did not log table-by-table counts, foreign-key violations, Telegram offset-key presence, persistent OpenDota detail-ledger rows, quota-ledger rows or structured snapshot counts. Therefore, the three-cycle restore chain is verified, but a full per-table equality proof across A/B/C was not available from the old logs.

## Changes in this branch

### SQLite checkpoint inventory
- Count every non-internal SQLite table.
- Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`.
- Reject a checkpoint with foreign-key violations.
- Record state-key count and presence of `telegram_update_offset` and scheduler heartbeat keys without logging their values.
- Expose counts for snapshots, map forecasts, sent events, OpenDota detail deduplication and provider request ledger when those tables exist.
- Log structured latest-snapshot counts for maps, post-match details, series fixtures, live games, forecasts, team coverage and series-model sample counts.
- Emit the same diagnostics on both save and restore.

### Compact authenticated encryption v2
The previous Fernet token is base64-encoded, which adds approximately 33% to the compressed archive size. The observed 144.8 MB ZIP therefore became a 193.1 MB encrypted artifact.

This branch writes a versioned AES-256-GCM envelope. It validates the existing Fernet-compatible `DOTA2_STATE_KEY`, then derives a domain-separated AES key with HKDF-SHA256 (`info=dota2ty-runtime-state-aesgcm-v2`):
- random 96-bit nonce;
- authenticated version header as associated data;
- 128-bit authentication tag;
- raw binary output without Fernet's base64 expansion.

Expected encrypted size is approximately archive size plus a few dozen bytes (about 145 MB rather than 193 MB). This is an estimate; the actual production artifact size must be measured after merge.

**Backward compatibility:** restore detects the v2 header and decrypts AES-GCM; artifacts without the header continue through the legacy Fernet decrypt path. Existing Fernet artifacts remain restorable. The current secret does not need to be rotated.

## CI evidence

- Final-head run [#48536716990](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48536716990): SUCCESS.
- 284 Python tests passed.
- Earlier run [#48536358741](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48536358741) also passed before the final test additions.
- Python compilation, Dashboard JavaScript validation and Docker build passed.
- Tests cover table inventory, Telegram offset-key presence, foreign-key rejection, compact AES-GCM roundtrip, legacy Fernet compatibility, tamper rejection and encrypted checkpoint restore.

## Acceptance still required

- CI must pass after the new encryption, SQLite inventory and tests.
- A post-merge run must produce a measured v2 artifact size and confirm it is materially smaller than the previous 193 MB artifact.
- Inspect three new sequential runs and compare `sqlite_table_counts`, `state_key_presence`, `foreign_key_violations`, snapshot counts and artifact IDs.
- Confirm `telegram_update_offset` is present and monotonic; do not log its private value.
- Confirm `opendota_match_details` and `provider_request_ledger` rows persist after their respective PRs merge.
- Keep the previous Fernet artifact available until at least one successful v2 restore is observed.
- No production P0-05 DONE claim before those checks.

No second SQLite, data deletion, paid storage or separate runtime service is introduced.
