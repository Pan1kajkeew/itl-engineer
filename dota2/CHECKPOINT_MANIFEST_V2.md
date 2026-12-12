# Dota2ty checkpoint manifest v2

## Purpose

This contract binds the exact files placed into a newly encrypted runtime checkpoint to a versioned integrity manifest. The manifest is stored as the ZIP member `dota2ty-checkpoint-manifest.json`; it is not included in its own file inventory.

## Manifest fields

- `manifest_format_version`: 2.
- `archive_format_version`: 2.
- `generation_id`: unique checkpoint generation identifier.
- `project_git_sha`: source SHA recorded by the runner, or `unknown`.
- `required_members`, `optional_members`, `missing_optional_members`.
- `completeness_status`: `COMPLETE` or `PARTIAL_OPTIONAL_ARTIFACTS_MISSING`.
- `inventory_summary`: member count, bytes and unknown-format count.
- `files`: sorted member inventory, byte size, SHA-256, type and verification status.
- `data_fingerprint`: SHA-256 over canonical file-entry JSON.
- `manifest_fingerprint`: SHA-256 over canonical manifest JSON excluding the fingerprint itself and volatile `created_at_utc`.

Canonical serialization uses UTF-8 JSON, sorted keys, compact separators and deterministic member ordering.

## Format verification

- JSON: UTF-8 decode and JSON parse.
- JSON.GZ: GZIP decompression/CRC, UTF-8 decode, JSON parse and decompressed SHA-256.
- SQLite: deserialize from checkpoint bytes; `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, schema fingerprint, table row counts, logical row digest and standalone WAL/SHM state.
- Other members: SHA-256 and explicit `HASH_ONLY` status. This is not a claim of semantic format validation.

Parquet is handled by the historical inventory module when PyArrow is installed; otherwise it is `NOT VERIFIED`. The checkpoint member verifier does not claim Parquet semantic validation.

## Save and restore behavior

Save reads each selected member once and uses those exact bytes for both manifest generation and ZIP creation. Required member absence blocks replacement; optional absence is represented explicitly. The previous encrypted checkpoint is only replaced after the new encrypted artifact has been staged and atomically renamed.

Restore authenticates the encrypted envelope, checks ZIP CRC and duplicate names, validates manifest/member correspondence and hashes, validates SQLite and structured JSON/GZIP, and stages only validated members. After installation, the restore journal invokes a semantic callback while durable backups still exist. The callback re-reads installed files, verifies byte equality, reruns SQLite checks and validates the manifest again. Only then may the journal transition to `COMMITTED`; callback failure follows rollback.

## Compatibility

Old Fernet and AES-GCM checkpoints without this manifest continue through the legacy validation path and are reported as `LEGACY_UNVERIFIED`. No historical completeness is inferred. Unknown manifest versions fail closed. Fernet read support remains in place.

## Operational limitations

- The caller must stop or quiesce all external SQLite connections before replacing the canonical database. File-level journal recovery cannot make active external connections atomic.
- This code path has CI coverage but has not been run against production artifacts or production data.
- The current HTTP retry cap is per request, not yet a collector-wide remaining execution-time budget.


## V9 end-to-end evidence

`tests/test_recovery_e2e.py` exercises Manifest v2 creation and validation against a temporary SQLite database, JSON, GZIP/JSON, and CSV members; then packages, encrypts, decrypts, simulates target-state loss, restores through the durable journal, and verifies the installed generation before COMMITTED. All fixtures and encryption keys are generated for the test. This is synthetic E2E evidence, not proof of historical artifact compatibility. The test does not include Parquet; Parquet dependency-mode verification remains separate.

## V11 semantic validation hardening

V11 extends the v2 validator without changing the on-disk format version:

- Reject duplicate JSON object keys in Manifest and structured JSON payloads.
- Require the Manifest's required/optional declarations to match the trusted restore contract exactly; reject overlap and unclassified members.
- Validate required fields, supported integer versions, timezone-aware timestamp, SHA-256 shape, non-negative integer sizes, file type and verification status.
- Recompute the inventory summary from actual entries and payload sizes.
- Reject Windows drive paths, non-NFC Unicode paths and case-fold/Unicode-normalization collisions while preserving V10 raw-segment checks.
- Carry the verified Manifest generation ID into the Restore Journal and compare it again during post-install semantic validation before COMMITTED.

V11 implementation and regression tests are recorded in `V11_MANIFEST_SEMANTIC_VALIDATION.md`. These additions do not by themselves establish full V11 acceptance; exact-head CI and the remaining recovery/SQLite/history checks must pass separately.
