# V11 Manifest Semantic Validation

## Trusted contract

The restore caller's required and optional member sets are authoritative. Manifest declarations must exactly match those sets. The sets must be disjoint, sorted and unique in the serialized Manifest. The builder rejects any supplied member that is outside the declared contract.

## Parser and schema

Manifest JSON is decoded as UTF-8 with duplicate object keys rejected at every nesting level. Required fields, supported format versions, generation ID, project SHA field, timezone-aware creation timestamp, file entries and fingerprint encodings are validated before member acceptance.

## Inventory and payload binding

The validator requires a one-to-one match between Manifest entries and actual archive members. It checks sorted unique paths, path safety, case-fold/Unicode collision safety, member size, SHA-256, semantic verification status, file type and logical metadata. It independently recomputes the inventory summary from the verified entries.

## Path handling

V10 raw path-segment validation remains in force. V11 additionally rejects Windows drive prefixes, non-NFC Unicode names, and case-fold/Unicode-normalization collisions. These checks are applied to both the builder's member mapping and the validator's archive member mapping.

## Generation binding

The verified Manifest generation ID is passed to the restore transaction. The journal persists that exact ID rather than generating an unrelated ID. The post-install callback revalidates the installed Manifest and requires its generation ID to equal the journal's generation ID before the journal can reach COMMITTED.

## Regression coverage

Tests cover trusted-contract substitution, required/optional overlap, unknown members, duplicate JSON keys, inventory summary tampering with recomputed fingerprints, boolean format versions, Unicode/case collisions, Windows drive paths and journal generation binding.

## Limitations

This report documents code and test coverage; it does not claim successful V11 CI until the exact V11 HEAD workflow has completed. ZIP external attributes/symlink metadata and full crash-injection coverage remain part of the wider V11 audit and are not claimed complete here.

## V11 Restore Journal structural and state validation

The journal reader now rejects duplicate JSON keys, unexpected envelope/document fields, unsupported or wrongly typed version values, malformed transaction IDs, empty generation IDs, invalid participant schemas, duplicate target paths, invalid role/action combinations, malformed SHA-256 values, and staging/backup paths that do not match the transaction-derived sibling names.

For SQLite restores, the declared database participant and both WAL/SHM sidecar participants must agree. Participant progress must also agree with the transaction state: PREPARED requires every participant READY; COMMITTING permits only ready/installed/removed progress; COMMITTED requires every replacement INSTALLED and every sidecar REMOVED. This prevents a syntactically valid but internally contradictory journal from being treated as committed.

Regression tests create valid-checksum tampered journals to exercise duplicate keys, duplicate participants, substituted staging paths, invalid hashes, and false PREPARED/COMMITTED states. These tests are isolated in temporary directories. The journal checksum is an integrity checksum, not a cryptographic signature or authenticity mechanism; filesystem access control remains part of the trust boundary.

## SQLite logical integrity regression

Manifest SQLite metadata already computes a schema fingerprint, table row counts and a deterministic logical row digest in addition to SQLite integrity and foreign-key checks. V11 adds a regression that changes a stored row while preserving payload byte length, then recomputes the member SHA-256 and Manifest fingerprints. Validation must still reject the archive because the recomputed logical metadata no longer matches the Manifest. This demonstrates that the SQLite logical digest contributes an independent semantic check rather than merely repeating the file hash.


## Recovery hardening follow-up — trusted target set and rollback restart

The production recovery entry point now supplies the configured runtime destination set to journal recovery. Recovery rejects any journal participant target outside that allowlist before it can unlink, replace or restore a file. The transaction writer derives the same allowlist from its destination mapping and includes only the configured database WAL/SHM sidecars. This is an exact destination allowlist, not a broad directory-prefix check, because configured artifacts may legitimately live in more than one directory.

A second crash-window review found that recovery initiated from COMMITTING could begin restoring backups without first durably changing the journal state. If the recovery process itself died after replacing one target but before recording per-entry progress, the next reader could encounter ROLLED_BACK progress under COMMITTING and reject the journal. Recovery now persists ROLLBACK_REQUIRED before the first rollback mutation and accepts the explicit rollback progress state. A regression test kills recovery after the first backup replacement and verifies a subsequent recovery completes idempotently.

The journal SHA-256 remains non-authenticating. The allowlist protects production targets from path substitution in a modified journal, but it does not replace filesystem permissions, process isolation, or protection against an attacker who can modify both runtime configuration and the running process.


## SQLite schema-version and metadata compatibility

New Manifest v2 SQLite logical metadata includes `PRAGMA user_version` alongside integrity, foreign-key, schema fingerprint, table counts and logical row digest. Validation rejects a changed user_version even if the archive member SHA-256 and Manifest fingerprints are recomputed. The schema fingerprint covers `sqlite_master` definitions, including indexes and triggers; regression coverage changes an index and trigger and verifies semantic metadata mismatch.

The validator retains compatibility with early Manifest v2 SQLite entries that predate the user_version metadata field, but only when every previously defined logical metadata field matches exactly. New manifests always emit user_version. Runtime checkpoint validation independently rejects unsupported schema versions outside 0..SCHEMA_VERSION.

Regression evidence: early-v2 metadata compatibility, user_version tampering, index/trigger schema tampering, negative schema version and too-new schema version are covered by isolated tests.


## ZIP archive metadata and path validation

Runtime artifact handling now validates ZIP central-directory metadata before reading any member payload. The validator rejects absolute paths, backslashes, NULs, empty/dot/dot-dot path segments, Unicode/case-fold collisions, encrypted members, symlinks and other non-regular filesystem member types. The outer GitHub artifact wrapper may contain ordinary directory entries; the inner checkpoint ZIP must contain only regular file members. This check is applied to both remote runtime-artifact restore and local encrypted-artifact restore.

Regression tests cover Unix symlink metadata, traversal and backslash paths, forbidden inner directory entries, and a valid outer directory/file layout. ZIP has no portable hard-link representation; this check does not claim to detect non-standard hard-link encodings outside the ZIP metadata contract. Exact-head CI is pending.
