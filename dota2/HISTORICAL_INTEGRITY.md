# Dota2ty Historical Integrity Manifest

Status: V12 source/CI scope is PASS_LOCKED in the open Draft PR #114 lineage (V12-004, exact-head run #1316). Production inventory and acceptance remain NOT VERIFIED. Earlier PR #108 is closed unmerged and is not the source of current acceptance evidence.

## Safety contract

- The scanner reads source files only. It does not update SQLite, run migrations, checkpoint WAL, rewrite gzip files, or delete files.
- SQLite opens with `mode=ro` and `PRAGMA query_only=ON`.
- Unknown files are included in the manifest; there is no implicit extension-based exclusion list.
- Symlinks are recorded but never followed.
- Temporary files and SQLite sidecars are not silently excluded.
- Write the manifest outside the scanned root. The CLI rejects an output path inside the source root.
- Never point this tool at a live SQLite database with active writers. Use a quiesced runtime snapshot for a consistent multi-file baseline. The scanner reports WAL/SHM presence but does not checkpoint them.
- No row values, JSON values, Telegram offsets, tokens, user identifiers, or state values are written to the manifest. SQLite row content is represented only by deterministic SHA-256 digests.

## Commands

From the repository root:

```bash
python -m dota2.historical_integrity inventory --root data/runtime
python -m dota2.historical_integrity create-manifest --root data/runtime --output /secure/audit/dota2ty-before.json --git-sha "$GITHUB_SHA"
python -m dota2.historical_integrity verify-manifest --root data/runtime --manifest /secure/audit/dota2ty-before.json
python -m dota2.historical_integrity compare-manifests --before /secure/audit/dota2ty-before.json --after /secure/audit/dota2ty-after.json
```

The inventory root should include all runtime files that need protection, including the canonical database, historical archives, model/report files, fixtures, latest snapshot, timestamped snapshots, and output directories. For production parity, scan an isolated, quiesced copy rather than a live runner directory.

Exit codes:
- `0`: inventory/create succeeded, verify matched, or compare found no changes.
- `1`: verification mismatch or manifest comparison found changes.
- `2`: invalid arguments, unreadable manifest, invalid root, or scanner error.

## Manifest contents

- Format version, UTC creation time, Git SHA (or unknown), generator version, inventory summary and data fingerprint.
- Per-file relative path, type, byte size and SHA-256.
- JSON/GZIP: readability, strict duplicate-key rejection at every object depth, parse status, compressed and decompressed hashes, GZIP integrity, root structure, schema fingerprint, schema version when declared, record counts, date range and duplicate checks only for confirmed business keys.
- ZIP: full CRC test, member count and sorted member metadata.
- SQLite: database hash, SQLite/schema version, table/column metadata, primary keys, foreign keys, row counts, date ranges, deterministic logical row hashes, schema fingerprint, integrity check, foreign-key check and WAL/SHM presence/state.
- CSV, Parquet, and unknown formats are retained in inventory and hash-checked; content parsing is marked not verified until a supported parser is deliberately added.

## Comparison semantics

- Added, deleted and byte/metadata-changed files are reported separately.
- SQLite comparison includes schema fingerprint, table set, row counts, and per-table logical row hashes.
- JSON/GZIP comparison includes canonical parsed-content SHA-256. A gzip header/mtime-only change can therefore be byte-different while logically equivalent.
- A logical-equivalence result does not suppress byte-level changes.
- A missing or unreadable file is never treated as equivalent.
- Unknown schemas and unconfirmed business keys remain not verified; duplicate counts are never guessed.

## Current limitations / acceptance gates

1. Production counts, hashes, date ranges and schema fingerprints have not been generated.
2. A read-only filesystem snapshot must be supplied by a production workflow or operator; this module does not access or decrypt production artifacts itself.
3. CSV and Parquet payload parsing is not implemented.
4. Large JSON/GZIP documents are currently parsed into memory; a streaming parser is a future optimization if measured production size requires it.
5. The separate historical calibration artifact refresh still needs to be moved under the durable restore journal and covered by fault-injection tests.
6. The manifest is not yet embedded in the encrypted runtime checkpoint. P0-10 must define and test how the manifest is created over the exact checkpoint members and verified after isolated restore before it is added to the production archive contract.
7. Process-kill tests do not prove physical power-loss durability or filesystem guarantees.
