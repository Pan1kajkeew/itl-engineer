# DOTA2TY V12 — Autonomous Engineering Improvement Loop

## Operating contract
GitHub-only engineering. No VDS, SSH, production mutation, deployment, secret access, direct main changes, or automatic merges. Work in this V12 branch and its Draft PR. Existing PRs #110–#113 remain untouched.

## Core loop
DISCOVER → INVESTIGATE → REPRODUCE → FIX → REGRESSION TEST → TARGETED TEST → FULL CI → DOCUMENT → LOCK → CONTINUE.

A component is PASS_LOCKED only when its scope and contract are explicit, findings are resolved or formally accepted, regression and negative-path tests pass, compatibility is assessed, documentation matches code, and exact-HEAD CI evidence is recorded. PASS_LOCKED is scoped evidence, not a guarantee of zero defects.

## Lock semantics
- A lock is bound to source SHA, relevant dependency/contract SHAs, test names, CI run and conclusion.
- Skip repeated full audits only while those inputs remain unchanged and no regression evidence exists.
- Run required cross-component compatibility checks after dependency changes.
- Reopen on relevant code/contract/dependency changes, new failure evidence, or invalidated test evidence.
- Never mark a component locked from inherited history alone; establish V12 baseline evidence first.
- BLOCKED items do not stop independent work.

## Iteration policy
1. Inspect repository state, open PRs, branch heads and in-flight Actions.
2. Select highest-priority OPEN item with actionable evidence.
3. Confirm defect or test gap from source; avoid speculative fixes.
4. Add a failing deterministic test where practical.
5. Fix root cause with minimal change.
6. Run targeted tests, then applicable suite and static/build checks.
7. Verify all required jobs on exact HEAD; do not claim PASS while pending or skipped required jobs remain.
8. Update board, findings, matrix, registry and evidence.
9. Lock completed scope and move to next OPEN item.
10. If blocked, record exact reason and continue elsewhere.

## Priorities
P0: restore journal, SQLite reliability, manifest/checkpoint integrity, backup/restore, historical data safety.
P1: collector deadlines, providers/quota, scheduler/single-poller, normalization, prediction/calibration/live analytics.
P2: API, dashboard, Telegram, monitoring, operations/documentation.

## Evidence rules
Distinguish source-level review, synthetic tests, GitHub artifact metadata, inspected artifact headers, decrypted payload validation, and production filesystem evidence. Never claim that GitHub artifacts constitute a complete production filesystem inventory. No secrets are to be retrieved or displayed.

## V12 starting point
V11 head: 157177bec2fffbb2ffb5d170e9c8f7cc1c074938.
V11 CI run #1303 / 48982801911: success on exact SHA. python-tests, parquet-pyarrow and container-build succeeded; production-readonly-audit was skipped by workflow gating. This does not constitute a production audit.
V12 branch is based on the V11 head. The V11 Draft PR #113 remains separate and unmerged.
