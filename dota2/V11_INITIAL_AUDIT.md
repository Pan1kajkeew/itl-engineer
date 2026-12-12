# DOTA2TY V11 Initial Audit

**Audit date:** 2026-12-12  
**Repository:** `Pan1kajkeew/itl-engineer`  
**Scope:** GitHub PR dependency chain and V10 checkpoint/restore implementation  
**V11 branch:** `fix/dota2ty-v11-manifest-generation-integrity-20261212`

## GitHub baseline (freshly queried)

| Ref | SHA |
|---|---|
| `main` | `7d56063ca1ac4f74eb7699c758f8c892cc43e118` |
| `integration/dota2ty-mainline-20261210` | `72e7ccab21db3d1c2ff8929fa98a21b155d0d552` |
| V8 / PR #110 | `7ddeff1e6464bb30aed03693a01aec394f0d4df3` |
| V9 / PR #111 | `29e3beb1f1984512577dfab5ffde72849bf7e1ac` |
| V10 / PR #112 | `308e227bc63300b1235a6c37e3ef3532d09efd5f` |

All three PRs are open, Draft, unmerged and mergeable. Their base/head chain is V8 -> V9 -> V10 as expected. No review submissions, inline review threads, or PR discussion comments were returned for #110, #111, or #112 at audit time. No merge or production operation was performed.

V10 exact-head workflow run `48892855097` tested SHA `308e227bc63300b1235a6c37e3ef3532d09efd5f`: python-tests SUCCESS, parquet-pyarrow SUCCESS, container-build SUCCESS; production-readonly-audit intentionally SKIPPED. This run is baseline evidence for V10, not V11 validation.

## Confirmed implementation findings

### F-11-01 — Manifest contract was not compared with trusted restore contract

`validate_checkpoint_manifest` checked missing files using caller-provided required members and compared archive names with file entries, but did not require the Manifest's own `required_members` and `optional_members` declarations to equal those trusted sets. A Manifest could therefore carry a self-consistent fingerprint while misrepresenting its completeness contract.

**Change:** V11 validator now requires sorted, unique declarations and exact equality with the trusted required/optional sets; builder rejects overlapping and unclassified members.

### F-11-02 — Manifest JSON duplicate object keys were accepted by the default parser

The default `json.loads` silently keeps the last value for duplicate object keys. This makes the byte representation ambiguous even when the parsed object has a valid fingerprint.

**Change:** V11 adds strict duplicate-key JSON parsing for the Manifest and JSON/JSON.GZ checkpoint members.

### F-11-03 — Inventory summary was not independently reconciled

The validator checked fingerprints and member payload metadata but did not recompute `inventory_summary` from the actual entries.

**Change:** V11 independently recomputes file count, total bytes and unknown-format count and rejects mismatch.

### F-11-04 — Restore Journal generation was independent from Manifest generation

The restore journal generated a fresh random generation ID even when restoring a checkpoint with an embedded Manifest generation ID. The journal transaction therefore did not prove that it was installing the exact generation authenticated by the Manifest.

**Change:** V11 allows the caller to supply the verified generation ID, carries it from Manifest validation into the restore journal, and checks the post-install Manifest generation against that ID.

## Additional semantic hardening

- Strictly validate required Manifest fields, supported integer versions, timezone-aware timestamp, SHA-256 shape, file sizes and file types.
- Reject required/optional overlap, unknown checkpoint members, case-fold and Unicode-normalization path collisions, non-NFC paths and Windows drive paths.
- Preserve V10 raw path-segment validation.
- Add regression tests for contract substitution, duplicate JSON keys, inventory summary mismatch, unknown members, boolean version values, path collisions and restore-generation binding.

## Status at report creation

- GitHub audit: PASS.
- V10 baseline CI: PASS on the exact V10 HEAD.
- V11 code changes: implemented on the isolated V11 branch.
- V11 regression CI: PENDING.
- Production data: NOT ACCESSED.
- Historical real AES-GCM artifact: PARTIAL — NO REAL HISTORICAL AES-GCM ARTIFACT AVAILABLE (previously audited evidence remains unchanged).
- Full V11 acceptance: NOT COMPLETE.

## V11 follow-up — Restore Journal and SQLite proof

The Restore Journal audit found that the reader previously verified the envelope checksum and a small set of fields but did not validate the full participant schema, duplicate JSON keys, unique target paths, transaction-derived staging/backup names, participant hashes, SQLite sidecar contract or consistency between state and participant progress.

V11 now performs those structural checks before recovery consumes journal paths. PREPARED requires all participants READY; COMMITTING accepts only ready/install progress; COMMITTED requires all replacements INSTALLED and SQLite sidecars REMOVED. Tests use temporary directories and deliberately recomputed valid journal checksums to prove that ambiguous keys, duplicate participants, substituted staging paths, invalid hashes and false terminal states are rejected.

SQLite semantic coverage was also extended: the test changes a row while preserving database payload length, recomputes the member hash and Manifest fingerprints, and verifies that the independently recomputed logical metadata still rejects the altered database.

Latest validation evidence at the time of this update:
- V11 CI run `48949723320`, HEAD `a5cc7ba61c78854ff06ca11bc2221abbf9c1f094`: Python tests 430 PASS (1 expected skip), PyArrow tests 430 PASS, container build PASS; production read-only audit SKIPPED.
- Additional SQLite logical-digest regression was added after that run; exact-head CI for the subsequent commit is required and remains pending.


## V11 follow-up — recovery target binding and crash during rollback

A deeper threat-model review identified that a valid journal checksum alone does not authenticate participant target paths. Production recovery now receives an exact allowlist of configured runtime destinations plus the configured SQLite WAL/SHM sidecars; an otherwise structurally valid journal that substitutes an outside target is rejected before recovery mutation. A valid-checksum tampering regression covers this path.

A separate crash-injection review found a restart gap when recovery itself was interrupted while rolling back a transaction still marked COMMITTING. Recovery now durably transitions to ROLLBACK_REQUIRED before changing targets. A test interrupts after the first backup replacement and proves the next recovery completes the rollback without losing the previous generation.

These changes are implemented on the V11 branch. Exact-head CI for the new commits is pending; no acceptance claim is made until it completes.
