# DOTA2TY V9 — Production Artifact Audit

**Status:** PARTIAL — real legacy Fernet backups verified; no real AES-256-GCM historical backup found.
**Scope:** Read-only GitHub Actions artifact inspection plus restore into isolated temporary directories. No production runtime path or Actions artifact is modified or deleted.

## Fresh real-backup verification

Workflow run: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48887673352  
Verified V9 source SHA: \`41efc4b7b05a71a13405d3ad39434871ac8fe70c\`

Three current successful \`main\` runtime artifacts were downloaded and independently checked:

| Artifact ID | Envelope | Decrypt | Isolated restore | SQLite |
|---|---|---|---|---|
| 16575030192 | legacy Fernet | PASS | PASS | integrity ok; 0 FK violations |
| 16574553219 | legacy Fernet | PASS | PASS | integrity ok; 0 FK violations |
| 16574491069 | legacy Fernet | PASS | PASS | integrity ok; 0 FK violations |

Each runtime artifact contained the same nine logical members:
- \`dota2.sqlite3\`
- \`fixtures.json\`
- \`latest.json\`
- \`historical/top10_map_history.json.gz\`
- \`historical/player_series_observations.json.gz\`
- \`calibration/model.json\`
- \`calibration/report.json\`
- \`calibration/series_model.json\`
- \`calibration/series_report.json\`

Each decrypted archive passed ZIP CRC validation. The restore proof installed all nine members into a fresh \`TemporaryDirectory\`, compared every restored file byte-for-byte, checked SQLite integrity and foreign keys, and confirmed the restore journal was cleaned after commit. No production data was changed.

Per-artifact SQLite inventory:
- \`integrity_check = ok\`
- \`foreign_key_check = 0 violations\`
- tables: \`snapshots=288\`, \`sent_events=228\`, \`state=32\`, \`telegram_users=1\`, \`map_forecast_observations=0\`
- runtime state contained 32 keys, including Telegram update offset and scheduler last-success state.

All three artifacts are pre-manifest legacy backups: \`LEGACY_UNVERIFIED\`. This is expected for their creation generation; V9 successfully read and restored them through the legacy compatibility path, but they do not carry a Manifest v2 proof.

## AES-256-GCM compatibility

For each real decrypted runtime payload, the current V9 AES-256-GCM writer re-encrypted the actual payload and the current reader decrypted it back successfully. Authentication-tag tampering was rejected.

- Real historical Fernet artifacts decrypted: **3**
- Real historical AES-256-GCM artifacts found: **0**
- AES-GCM production-code round-trip on actual decrypted payload: **PASS**
- AES-GCM authentication-tag tamper rejection: **PASS**

Therefore, real historical AES-GCM backup compatibility remains **NOT VERIFIED** because no such historical artifact was present in the inspected production artifact set. Do not mark this criterion complete.

## Historical calibration inventory

Artifact ID: \`16338389715\` (\`dota2-historical-calibration\`).

- Outer ZIP CRC: PASS.
- Members: model JSON, report JSON, gzip-compressed map history.
- History schema: 2; \`history_complete=true\`.
- Historical map rows: **230,180**.
- Unique \`match_id\`: **230,180**.
- Missing IDs / duplicate IDs / missing start times: **0 / 0 / 0**.
- Date range: 2012-06-05 through 2026-12-09 UTC.
- Top teams: 10.
- Calibration split: train 140,795; calibration 30,198; test 30,189.
- JSON and gzip parsing: PASS.

The separate runtime snapshot history had 230,214 unique map identities in the three current backups. This is a different snapshot generation from the pinned calibration artifact and must not be conflated with its 230,180-row count.

## Canonical production-like audit

The repository already contains \`dota2/production_readonly_audit.py\`, which additionally performs:
- read-only selection of successful \`main\` artifacts;
- historical inventory and semantic calibration reconciliation;
- SQLite integrity / foreign-key checks;
- isolated restore journal transaction and logical fingerprint comparison;
- idempotent journal recovery;
- V9 schema migration and WAL checkpoint validation on the temporary restored database only.

An earlier successful canonical audit (workflow run 48762908351, report artifact 16511412188) passed these checks, including schema version 0 → 2, migration idempotency, preservation of pre-existing table row counts, WAL checkpoint, and post-checkpoint SQLite integrity. A refresh against the newest production artifact set is being run separately; its result must be recorded before claiming current production-like acceptance.

## Fresh canonical audit on current V9 HEAD

Workflow run: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48888166865  
V9 source SHA: \`1199d8cc0419240fa3218024c02e693c156e719e\`  
Sanitized report artifact: \`16576180122\`.

<badge>PASS</badge> The canonical \`dota2/production_readonly_audit.py\` completed successfully against a current successful \`main\` runtime backup and the pinned historical calibration artifact.

Runtime artifact selected by the canonical audit: \`16573953168\`:
- Source format: \`FERNET_LEGACY\`; decryption: PASS.
- Outer and inner ZIP CRC: PASS.
- 9 files inventoried; 0 unreadable; 0 parse failures.
- SQLite: \`integrity_check=ok\`; foreign-key violations: 0.
- Isolated restore: PASS; 9 files; byte and logical fingerprint match; post-install SQLite validation PASS; restore journal cleanup PASS; repeated recovery \`NO_PENDING_RESTORE\`.
- Isolated V9 schema migration: \`user_version 0 → 2\`; migration idempotency PASS; all 5 pre-existing table row counts preserved; new \`opendota_match_details\` table has 0 rows; WAL TRUNCATE checkpoint PASS; post-checkpoint SQLite integrity PASS; foreign-key violations 0.
- AES-GCM rewrap/decrypt of the actual payload: PASS; authentication-tag tampering rejected: PASS.
- A real AES-GCM historical artifact was not present in the selected production backup.

Historical calibration artifact \`16338389715\` was revalidated:
- 230,180 history rows and 230,180 unique match IDs.
- Missing IDs, duplicate IDs, and missing timestamps: 0.
- \`history_complete=true\`; model status \`CALIBRATED\`; six quality checks passed.
- Calibration split counts reconcile: train 140,795; calibration 30,198; test 30,189.

The full V9 CI run on the same SHA succeeded:
- \`python-tests\`: 413 tests passed (one expected PyArrow-dependent skip in the no-PyArrow job).
- \`parquet-pyarrow\`: 413 tests passed with PyArrow installed.
- \`container-build\`: PASS.
- compileall and dashboard JavaScript validation: PASS.

## Safety boundary

- No live production database was opened or modified.
- No production backup or Actions artifact was updated or deleted.
- No key, decrypted payload, or database row content is emitted in the report.
- All restore targets are disposable temporary directories.
- PR #110 remains the V8 dependency. V9 integration order is not changed until PR #110 is accepted.
