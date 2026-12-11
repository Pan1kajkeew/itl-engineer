# DOTA2TY V9 Initial Live GitHub Audit

- Audit timestamp: 2026-12-11 12:23 UTC+03:00
- Repository: Pan1kajkeew/itl-engineer
- Scope: dota2/
- Audit mode: read-only GitHub inspection before implementation
- V9 branch: fix/dota2ty-v9-recovery-proof-deadline
- V9 branch parent: 7ddeff1e6464bb30aed03693a01aec394f0d4df3 (PR #110 head)

## 1. Repository and refs

Repository is public, default branch is `main`, and the connected GitHub account has admin/push permissions.

| Ref | Exact SHA |
|---|---|
| main | `7d56063ca1ac4f74eb7699c758f8c892cc43e118` |
| integration/dota2ty-mainline-20261210 | `72e7ccab21db3d1c2ff8929fa98a21b155d0d552` |
| fix/dota2ty-p0-10-historical-manifest-checkpoint | `7ddeff1e6464bb30aed03693a01aec394f0d4df3` |
| fix/dota2ty-v9-recovery-proof-deadline | created from V8 head above | 

The integration branch is 159 commits ahead of main and 0 behind. PR #109 targets main and is open, not merged. The V8 branch is 22 commits ahead of integration and 0 behind. V9 is deliberately based on the V8 head because V9 depends on the unmerged manifest-v2/restore-gate implementation in PR #110. This dependency is explicit; no merge was performed.

## 2. Pull requests

### PR #109
- URL: https://github.com/Pan1kajkeew/itl-engineer/pull/109
- State: OPEN; merged=false; draft=false; mergeable=true
- Base: main at `7d56063ca1ac4f74eb7699c758f8c892cc43e118`
- Head: integration/dota2ty-mainline-20261210 at `72e7ccab21db3d1c2ff8929fa98a21b155d0d552`
- Two unresolved, non-outdated review threads were returned:
  1. `dota2/providers/http.py:54` — retry sleeps are not bounded by the actual remaining collector job deadline.
  2. `dota2/historical_integrity.py:437` — directory symlinks may be skipped because directory detection precedes symlink handling.
- These are the exact V9 engineering drivers. PR #110 contains fixes for the symlink issue and a per-request retry budget, but its own description explicitly says the collector-wide execution deadline remains PARTIAL.

### PR #110
- URL: https://github.com/Pan1kajkeew/itl-engineer/pull/110
- State: OPEN; merged=false; draft=true; mergeable=true
- Base: integration/dota2ty-mainline-20261210 at `72e7ccab21db3d1c2ff8929fa98a21b155d0d552`
- Head: fix/dota2ty-p0-10-historical-manifest-checkpoint at `7ddeff1e6464bb30aed03693a01aec394f0d4df3`
- Review threads: none returned; review submissions: none returned.
- PR #110 remains open and untouched.

## 3. Exact-head CI evidence

PR #110 head `7ddeff1e6464bb30aed03693a01aec394f0d4df3` has a successful push-triggered workflow run:

- Workflow: Dota 2 Intelligence CI
- Run ID: 48752286960
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48752286960
- Conclusion: SUCCESS
- Jobs:
  - python-tests — SUCCESS
  - container-build — SUCCESS
- Python job steps include package compilation, static dashboard JavaScript validation, and unit tests.
- Retrieved job log confirms: 383 tests ran; result OK.
- No pull_request-event run was returned for this SHA at audit time; the successful exact-head push run is the available evidence.
- This is baseline CI evidence, not V9 CI evidence.

## 4. Baseline findings and constraints

1. F-01 remains open: PR #110 explicitly states retry sleep is bounded per request, not against the collector's actual remaining execution deadline.
2. PR #109 still has two unresolved review threads; do not mark them resolved merely because descendant code may address them. Re-evaluate the exact integrated diff and preserve review history.
3. Full isolated end-to-end backup/data-loss/restore identity proof and the crash-injection matrix are explicitly outstanding in PR #110.
4. Real historical Fernet fixture compatibility is not established by synthetic unit fixtures; report PARTIAL if no permitted real fixture is available.
5. The exact-head CI run passes 383 tests, compilation, JavaScript validation, and container build. This does not establish recovery E2E, crash safety, or production acceptance.
6. No production data or directories were accessed. No production restore, deployment, merge, retention change, or historical data deletion was performed.

## 5. Git safety and V9 dependency decision

- main was inspected and remains at `7d56063ca1ac4f74eb7699c758f8c892cc43e118`.
- Integration was inspected and remains at `72e7ccab21db3d1c2ff8929fa98a21b155d0d552`.
- PR #110 was not merged, closed, retargeted, or edited.
- V9 branch was created as `fix/dota2ty-v9-recovery-proof-deadline` from PR #110 head `7ddeff1e6464bb30aed03693a01aec394f0d4df3`.
- This branch point is intentional: it carries V8's manifest-v2 and restore gate while keeping PR #110 open. The dependency must be documented in the eventual V9 PR.
- No V9 code changes or tests have been made at this audit checkpoint.

## 6. Baseline disposition

Audit status: BASELINE RECORDED.

V9 implementation may proceed on the new branch. No item is declared COMPLETE based on this audit alone. The exact tested V9 SHA and its own CI evidence must be recorded in the final acceptance report.
