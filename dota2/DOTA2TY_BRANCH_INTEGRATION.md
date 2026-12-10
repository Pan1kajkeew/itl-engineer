# Dota2ty — Branch Integration and Consolidation Audit

Audit date: 2026-12-10  
Repository: `Pan1kajkeew/itl-engineer`  
Integration branch: `integration/dota2ty-mainline-20261210`  
Base `main` SHA at audit start: `7d56063ca1ac4f74eb7699c758f8c892cc43e118`  
Status: staging only; no merge to `main`, no deployment, no branch deletion.

## 1. Repository inventory

The GitHub API reported 94 branch refs (including protected `main`) and 91 pull requests. At the audit snapshot, 11 PRs were open; seven were the current P0/P1-setup cluster #102–#108.

Branch names alone are not evidence that code is unique or useful. Each PR’s base/head, ahead/behind comparison, and changed-file list were used to distinguish integrated work from duplicate or stale branches. A branch marked behind with zero unique commits is not a candidate for another merge. Branches without a common ancestor, including `chatgpt-bridge-inbox`, are operational/data branches and are not merge candidates.

## 2. Integrated into this staging branch

| Source | Scope brought into integration | Integration treatment |
|---|---|---|
| PR #108 | SQLite reliability, backup, AES-GCM v2, durable restore journal, historical integrity tooling | Foundation parent; historical calibration restore bypass fixed and tested on the source branch |
| PR #103 | OpenDota request budget/quota reporting, persistent match-detail deduplication and retry backoff | Integrated provider/collector/API/tests; `store.py` manually reconciled with schema v1 and upgraded through a forward v2 migration |
| PR #106 | Native cron/fallback cadence diagnostics and scheduler health visibility | Integrated non-overlap files; reconciled `api.py`, `collector.py`, and static API test while retaining #103 provider budgets |
| PR #104 | Explicit Telegram standalone-poller ownership guard | Integrated Telegram bot, README and ownership regression test |
| PR #107 | Snapshot-level runtime checkpoint metrics | Ported metrics into the #108 AES-GCM/journal implementation rather than replacing `github_runner.py`; metrics expose counts/status only |
| PR #102 | Open-source adoption and provider API comparison | Retained as separate research documentation |
| PR #105 | Evidence-based full audit baseline | Retained as an audit source document; current acceptance matrix remains authoritative for this integration's verification state |

Integration commits preserve source PR heads as additional Git parents so provenance remains traceable. The integration branch is not a squash of unrelated snapshots and does not alter `main`.

## 3. Conflict resolutions

### SQLite store

PR #103 introduced `opendota_match_details`, but its `store.py` was based on pre-PR #108 SQLite setup and would have bypassed canonical connection policy and schema versioning if copied wholesale.

Resolution:
- Keep PR #108 `connect_sqlite`, transaction semantics and migration framework.
- Upgrade schema from version 1 to version 2.
- Add the OpenDota match-detail ledger and retry index through `_create_schema_v2`.
- Preserve all v1 rows; no DROP/TRUNCATE or data rewrite.
- Add tests for v1→v2 migration, preserved state, persistent backoff, success deduplication and idempotent repeat success.

### API and collector

PR #103 and #106 both changed `api.py` and `collector.py`. The integration retains #103 request-budget output and exact-ID backoff handling, while using #106's native schedule/fallback diagnostic resolution. The API quality response exposes `provider_budgets`; the static API test checks provider budgets and separate native/fallback scheduler fields.

### Runtime checkpoint

PR #107's `github_runner.py` changes overlapped with #108's security and restore changes. Instead of replacing the file, only the safe snapshot-count diagnostics and matching tests were ported into the current #108 implementation. AES-GCM v2, Fernet compatibility, SQLite validation and Durable Restore Journal were retained.

## 4. Deferred open work

| PR | Reason not integrated now | Next treatment |
|---|---|---|
| #74 Owner Top-10 holdout diagnostics | 7 unique commits but 43 commits behind current `main`; touches historical calibration, Telegram and series diagnostics | Rebase/review as a separate P1 model-quality change; prove temporal correctness and tests |
| #60 Player identity and roster history | 27 unique commits but 49 behind; overlaps collector, github_runner, series_model and history artifacts | Rebase and review as P1; define checkpoint/restore coverage for identity history before merging |
| #61 Master recovery checklist | 2 unique commits but 49 behind; historical checklist | Reconcile useful requirements into current acceptance docs; do not import unchanged |
| #30 Repository/operations audit | 2 unique commits but 63 behind; audit against older repository state | Keep as historical audit evidence; do not make it the current source of truth |

These PRs are not discarded. They remain open and unmodified by this integration.

## 5. Superseded or non-merge branch families

- Old runtime checkpoint PRs #98–#101 were already closed as merged; do not replay their commits.
- Earlier scheduler, watchdog, API/Render and Telegram branches were superseded by later fixes/merged PRs or now-contained history. Their zero-ahead branches are not to be merged again.
- Rebased variants (for example media registry and roster-evidence branches) are alternatives, not additive feature sets; preserve the later merged/current lineage.
- `chatgpt-bridge-inbox` is generated by the production workflow with an independent history and has no common ancestor with `main`; it is a data publication branch, not source code.
- `chatgpt-bridge-outbox` is a separate operational input branch. Do not merge either bridge branch into `main`.
- `archive/pre-dota2-cleanup-20261208` is a backup/archive ref; keep it until a separate repository retention decision.

No old branch has been deleted or force-updated as part of this audit.

## 6. Integration validation gates

Exact-head integration validation:
- PR #109 / run #1142: [GitHub Actions run 48559136622](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48559136622) — SUCCESS on `79b7da52eee7edb4ab3676f283ccc6a887b430f7`.
- Python: 364 tests ran, successful exit.
- Python compile: SUCCESS.
- Static dashboard JavaScript validation: SUCCESS.
- Container build: SUCCESS.

The acceptance document has since been updated to record run #1142; that documentation-only commit creates a new PR head, so a final exact-head CI rerun is still required. The merge gate remains exact-head CI success, changed-file review, and confirmation that the PR base is the unchanged protected `main` SHA.

Production gates are separate:
- Verify a quiesced production checkpoint with historical integrity manifest.
- Verify production AES-GCM restore and row-level/offset/dedup equality.
- Verify a full collector cycle, API/dashboard snapshot parity and Telegram delivery.
- Confirm scheduler cadence and owner after an approved merge.
- No production PASS is claimed by this document.

## 7. Safety record

- Protected `main` was not changed.
- No PR was merged.
- No deployment was triggered.
- No history/branches were deleted.
- No retention settings were changed.
- PR #109 is open as Draft against `main`; it is not merged.
- Run #1142 is a green full CI run for the integrated code (364 Python tests, compile, dashboard JS and container build). The latest docs-only commit still requires exact-head revalidation.
- This is a staging integration intended to produce one reviewed PR to `main`, not a production release.
