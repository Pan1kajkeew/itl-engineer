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
