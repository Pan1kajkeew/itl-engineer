# DOTA2TY V11 — Engineering Execution Contract

**Purpose:** Continue implementation, not produce recommendations only.  
**Repository:** Pan1kajkeew/itl-engineer  
**Scope:** `dota2/`  
**Working branch:** `fix/dota2ty-v11-manifest-generation-integrity-20261212`  
**Stacked base:** V10 PR #112 branch `fix/dota2ty-v10-checkpoint-path-validation-20261212`

## Mission and priority order

1. Preserve all historical and production data.
2. Prove checkpoint, Manifest, archive, journal and installed files belong to one generation.
3. Prove crash-safe rollback and idempotent recovery.
4. Prove SQLite physical and logical integrity on isolated copies.
5. Preserve encryption compatibility and accurately distinguish synthetic tests from real historical artifacts.
6. Verify collector deadlines and analytics auditability after P0 reliability gates.

## Mandatory operating rules

- Refresh branch, PR, base SHA, HEAD SHA, CI and review state before each significant change.
- Read current implementation and call sites before editing.
- Confirm each suspected defect with a minimal regression test or explain why it is not a defect.
- Implement only on the dedicated V11 branch. Never push to main or integration.
- Keep PR #113 Draft and unmerged. Do not modify or retarget PRs #110–#112 without explicit approval.
- Never run destructive operations against production data or live runtime paths.
- Use temporary directories and copied fixtures for recovery, SQLite and fault-injection tests.
- Do not delete historical data, change retention, fabricate historical backup artifacts, or describe synthetic fixtures as production evidence.
- Every change must have a regression test, documentation update where material, and CI on the exact resulting HEAD.
- Do not claim a test, CI, audit, artifact, or compatibility result without tool evidence.

## Engineering sequence

### Gate 0 — Baseline
Verify the exact V11 HEAD, PR #113 base/head, all upstream stacked PRs, latest CI and review threads. Preserve the baseline SHA in the report.

### Gate 1 — Manifest and generation
Audit Manifest schema, canonical serialization, duplicate JSON keys, required/optional contract, archive/member equality, fingerprints, path normalization, archive metadata, generation and transaction binding. Ensure the builder and restore validator use one trusted contract.

### Gate 2 — Restore Journal
Audit journal envelope checksum, transaction/generation identity, participant paths, participant hashes, state transitions, staging, durable backups, fsync, partial progress, rollback and recovery. Reject unsafe/duplicate participants and impossible state transitions. COMMITTED must require complete installation plus post-install semantic validation.

### Gate 3 — Crash proof
Exercise each documented crash boundary in temporary roots. For each case assert previous generation remains recoverable, no mixed generation is accepted, journal state is truthful, backup remains valid, recovery is repeatable and COMMITTED is never premature.

### Gate 4 — SQLite
Use isolated copies only. Verify integrity_check, foreign_key_check, user_version, schema fingerprint, table/index/trigger/FK inventory, WAL/SHM handling, logical identity and stable digest. Exercise backup/restore and migration compatibility without production access.

### Gate 5 — Encryption and history
Test Fernet and AES-GCM code paths. Report separately: synthetic AES-GCM tests; AES-GCM rewrap of a real decrypted legacy payload; real historical AES-GCM artifact. If the third is unavailable, state exactly: `PARTIAL — NO REAL HISTORICAL AES-GCM ARTIFACT AVAILABLE`. Inventory only the explicitly accessible scope.

### Gate 6 — Collector and analytics
Verify one monotonic collector deadline propagates through nested providers, HTTP, retries, cancellation and scheduler. Audit prediction snapshots, model versions, temporal separation, leakage, calibration and reproducibility without bookmaker-derived features.

### Gate 7 — Delivery
Run all required tests, compile checks, dashboard validation, PyArrow-enabled tests and container build. Confirm CI on exact HEAD. Update evidence-based reports. Keep PR #113 Draft and do not merge.

## Per-defect proof record

For each defect record:
- identifier and severity;
- file/function and exact call path;
- reproducing scenario and failing test;
- root cause and impact;
- minimal fix;
- regression test;
- adjacent compatibility checks;
- exact commit/HEAD and CI run;
- residual limitations.

## Required status vocabulary

Use only: PASS, FAIL, PARTIAL, NOT VERIFIED, BLOCKED, NOT APPLICABLE. Never use COMPLETE while any mandatory criterion is unresolved.

## Current baseline at continuation

- V10 base: `308e227bc63300b1235a6c37e3ef3532d09efd5f`.
- V11 HEAD: `acef7aff273b1bdb2cf84dcf960cdb103039cf9b`.
- PR #113: open, Draft, unmerged.
- CI run #48946554269: Python, PyArrow and container jobs PASS; production read-only audit SKIPPED.
- No production data was accessed or modified by this V11 work.

**Execution instruction:** Continue from the current branch and immediately inspect the next highest-risk unverified P0 path. Do not stop after writing this contract.

## Progress update

- Manifest semantic contract and generation binding implemented.
- Restore Journal schema, participant and state-progress validation implemented.
- SQLite logical-digest tampering regression added.
- The latest completed full CI run before the newest SQLite regression passed 430 tests in both standard and PyArrow-enabled jobs, with one expected skip in the standard job; container build passed. A new exact-head CI run is required after the latest commit.


## Continuation update — exact-head recovery hardening

- Latest validated HEAD: `04bd0e397a63bbabd4af4c42f831c1930f263613`.
- Exact-head GitHub Actions run: `48950502406` — Python tests PASS (433; 1 expected skip), PyArrow-enabled tests PASS (433), Python compile PASS, dashboard JavaScript validation PASS, container build PASS. Production read-only audit was SKIPPED.
- Added an exact trusted-destination allowlist to production journal recovery. The journal's checksum is not treated as authentication.
- Added a valid-checksum target-substitution regression proving an out-of-contract path is rejected before recovery changes files.
- Fixed recovery restart semantics: COMMITTING is durably advanced to ROLLBACK_REQUIRED before rollback mutates targets. Added crash injection after the first backup replacement and verified idempotent second recovery.
- Strengthened isolated Manifest/ZIP/encryption/SQLite E2E to pass the Manifest generation ID into the journal and require the post-install Manifest generation to match.
- Updated V11 audit and semantic validation reports. No production data was accessed or modified.

### Current gate status

- Gate 0 baseline / branch isolation: PASS (PR #113 remains open, Draft, unmerged).
- Gate 1 Manifest semantic contract / generation binding: PASS for implemented unit and E2E coverage; broader compatibility audit remains open.
- Gate 2 Restore Journal schema, target allowlist and rollback state transitions: PASS for current regression coverage; filesystem race/hardlink threat review remains NOT VERIFIED.
- Gate 3 crash proof: PARTIAL — documented fault-injection cases and isolated E2E exist, but power-loss/filesystem-level guarantees and all matrix cases still require audit.
- Gate 4 SQLite: PARTIAL — integrity, foreign keys and logical digest covered; full schema/index/trigger/user_version/WAL migration inventory and production compatibility remain open.
- Gate 5 encryption/history: PARTIAL — synthetic encryption path tested; no real historical AES-GCM artifact available.
- Gates 6–7: NOT VERIFIED beyond existing baseline CI; collector/analytics audit and final exact-head acceptance review remain open.

**Do not mark V11 complete.** Continue with the remaining SQLite and crash-proof gates; do not touch production data.


## SQLite semantic schema gate and current CI

- Manifest v2 SQLite metadata now records `PRAGMA user_version`; early-v2 entries without that additive field remain readable only if all prior metadata fields match exactly.
- Runtime checkpoint validation rejects negative and newer-than-supported SQLite schema versions before installation; supported older versions remain eligible for forward migration.
- Regression coverage verifies user_version tampering after recomputing file/Manifest fingerprints, schema fingerprint changes from index/trigger modifications, legacy metadata compatibility, and unsupported schema-version rejection.
- Exact-head CI run `48950694120`, HEAD `dfc923ef4b6cc23dc55174d37b059963c7b7d0f6`: Python tests 437 PASS, PyArrow-enabled tests 437 PASS, compile/dashboard validation/container build PASS; production read-only audit SKIPPED.
- No production data was accessed or modified. V11 remains NOT COMPLETE pending the remaining recovery, SQLite and collector/analytics gates.


## Explicit operating boundary — GitHub-only

The user has explicitly ruled out VDS access. This is a hard project constraint, not a temporary limitation.

- All future research, implementation, audits and verification must use GitHub repository data, Git history, pull requests, code review metadata, GitHub Actions logs, workflow artifacts and isolated GitHub Actions CI environments.
- Do not request, configure or attempt SSH, shell access, remote filesystem access, VDS inventory, server credentials or production host access.
- Do not run deployment or production-mutating workflows. Read-only inspection of already published GitHub artifacts is permitted; creating new CI artifacts is permitted only through existing/test workflows that do not alter production runtime state.
- Historical inventory must be labelled by its actual GitHub scope (for example, "accessible Actions artifacts", "repository-tracked history", or "CI-generated fixtures"). Never call this a complete production filesystem inventory.
- A claim that no AES-GCM artifact exists is limited to the inspected GitHub artifact set and inspected repository history. Do not extrapolate it to unobserved server storage.
- If an evidence question cannot be answered from GitHub, mark it NOT VERIFIED / BLOCKED under this GitHub-only boundary. Do not ask the user to enable VDS access.
- Keep secrets out of logs, reports and downloaded plaintext. Do not attempt to retrieve secret values.

This boundary supersedes any earlier references in V11 documents to live VDS scans or server-side inventory.


## Continuation update — rollback backup integrity and cleanup restartability

- Added isolated fault-injection tests for a corrupted database rollback backup and a missing database rollback backup. Both cases must fail closed, leave the installed target untouched, and preserve the recovery journal rather than reporting rollback success.
- Added a partial COMMITTED cleanup crash test that deletes one backup, terminates, then resumes cleanup through `recover_pending_restore`; the committed generation must remain intact and all residual stage/backup files must be removed.
- Test commit: `9badbfd4561a4694f5ae6dada896fe1ea84164e2`.
- Exact-head CI run `48982607590` is queued/pending for that test commit; no PASS claim until its jobs complete.
- These tests use temporary directories and synthetic bytes only. No production runtime or production artifact was modified.
- Gate 3 remains PARTIAL until the complete fault-injection matrix and exact-head CI evidence are reviewed.
