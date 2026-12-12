# V11 Production Artifact Format Audit

**Audit date:** 2026-12-12 UTC  
**Repository:** `Pan1kajkeew/itl-engineer`  
**Scope:** Read-only inspection of accessible GitHub Actions runtime-state artifacts and the production `main` implementation.  
**Production filesystem writes:** None.  
**Secrets:** No secret values were accessed, printed, or copied.

## Executive result

**REAL HISTORICAL AES-GCM RUNTIME BACKUP: NOT CONFIRMED.**

The accessible current runtime-state artifacts are produced by the production `main` code path that uses Fernet. The newest downloaded artifact contains `runtime-state.enc` whose Base64url-decoded version byte is `0x80`, matching the Fernet token format. The visible Base64url prefix is `gAAAA`.

This is positive evidence of a Fernet-encrypted runtime artifact, not an AES-GCM artifact.

## Direct artifact evidence

Newest runtime artifact inspected:

- Artifact ID: `16619444867`
- Name: `dota2-runtime-state`
- Created: `2026-12-12T13:48:25Z`
- ZIP size: `194,365,516` bytes
- Workflow run: `48981622685`
- Workflow branch / SHA: `main` / `7d56063ca1ac4f74eb7699c758f8c892cc43e118`
- Workflow conclusion: `success`
- Outer ZIP member: `runtime-state.enc`
- Encrypted member size: `194,365,368` bytes
- Header sample: Base64url prefix `gAAAA`; decoded version byte `0x80`.

The artifact ZIP was downloaded and inspected locally without decrypting or modifying it. No plaintext payload was emitted.

Five latest non-expired runtime-state artifacts were listed. Their associated workflow runs all completed successfully on the same production `main` SHA:

| Artifact ID | Created UTC | Workflow run |
|---|---|---|
| `16619444867` | 2026-12-12 13:48:25 | `48981622685` |
| `16619183755` | 2026-12-12 13:43:24 | `48981148725` |
| `16618424346` | 2026-12-12 13:38:15 | `48980650818` |
| `16618603112` | 2026-12-12 13:32:47 | `48980169058` |
| `16619117728` | 2026-12-12 13:27:51 | `48979675002` |

The five artifacts were not all individually downloaded; their workflow provenance and shared source SHA were verified from GitHub metadata. The token header was directly inspected on artifact `16619444867`.

## Production source evidence

At production `main` SHA `7d56063ca1ac4f74eb7699c758f8c892cc43e118`, `dota2/github_runner.py`:

- imports `Fernet` from `cryptography.fernet`;
- constructs `Fernet(STATE_KEY.encode("ascii"))`;
- decrypts runtime artifacts with `cipher.decrypt(encrypted)`;
- encrypts new runtime snapshots with `Fernet(STATE_KEY.encode("ascii")).encrypt(archive_bytes)`.

The inspected production runtime-state implementation therefore writes Fernet tokens. This does not prove that no AES-GCM file exists outside the accessible GitHub Actions artifact set.

## Prior production read-only audit report

Downloaded report artifact `16575608296` from workflow run `48889416390` and parsed `dota2ty-production-readonly-audit.json`.

Recorded findings:

- `actual_aesgcm_artifact_found: false`
- `aesgcm_rewrap_roundtrip_of_actual_payload: PASS`
- `aesgcm_tamper_rejected: PASS`
- Runtime artifact examined by that report: `16574269035`, from production `main` SHA `7d56063ca1ac4f74eb7699c758f8c892cc43e118`.
- Decrypted archive CRC: PASS.
- SQLite integrity and foreign-key checks: PASS.
- Manifest status: `LEGACY_UNVERIFIED`.

**Interpretation:** AES-GCM rewrap roundtrip proves that an actual decrypted legacy payload could be re-encrypted and decrypted using the AES-GCM implementation. It does not prove that the original production backup was stored in AES-GCM format.

## Limitations

1. The encrypted runtime artifact was not decrypted during this follow-up; the production secret was not accessed.
2. The audit covers only the accessible GitHub Actions artifact set and inspected repository source/history. No claim is made about files outside GitHub.
3. No claim is made about backups outside the inspected GitHub artifact set. Under the user's GitHub-only operating constraint, VDS/server access and filesystem scanning are out of scope.
4. No production file, GitHub artifact, secret, or historical record was changed or deleted.

## Final status

- Current accessible runtime artifact format: **FERNET CONFIRMED**.
- Real historical AES-GCM runtime artifact in inspected evidence: **NOT FOUND / NOT CONFIRMED**.
- AES-GCM implementation roundtrip on a real decrypted legacy payload: **PASS (rewrap test only)**.
- Complete production filesystem inventory: **OUT OF SCOPE (GitHub-only constraint)**.
- GitHub Actions artifact-set inventory: **PARTIAL** (latest five runtime artifact records enumerated; newest artifact directly downloaded and header-inspected).
- V11 full P0/P1 acceptance: **NOT COMPLETE**.
