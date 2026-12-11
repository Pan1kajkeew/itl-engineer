# DOTA2TY V9 — Acceptance Report

## Current disposition

**Status: PARTIAL — implementation and evidence gathering in progress.**

V9 is not Production Ready and has not been production-verified.

## Evidence-backed progress

| Workstream | Current status | Evidence / limitation |
|---|---|---|
| Live GitHub baseline | Implemented | `V9_INITIAL_AUDIT.md`; exact refs and PR states recorded |
| Collector-wide monotonic deadline | Implemented; exact-head CI PASS | `collector_deadline.py`; run `48757672263` at `3f06fe60d12dba8ff12036a354d47d2b26a47e11` |
| Isolated recovery E2E | Implemented; exact-head CI PASS | Synthetic temporary SQLite/JSON/GZIP/CSV + Manifest v2 + AES-GCM + restore; run `48757672263` |
| Crash injection | Expanded; exact-head CI PASS | `RESTORE_FAULT_INJECTION_MATRIX.md`; run `48757672263` |
| Fernet legacy real-fixture compatibility | PARTIAL / NOT VERIFIED | Synthetic/unit fixtures are not real historical artifacts |
| AES-GCM real historical fixture compatibility | PARTIAL / NOT VERIFIED | Production AES-GCM code path tested with generated key; no real historical artifact supplied |
| Parquet with PyArrow installed | PASS — synthetic fixture | PyArrow 26.0.1; full row-batch decode, metadata row-count reconciliation, schema fingerprint, valid/corrupt fixtures; run `48757672263` job `parquet-pyarrow` |
| Parquet without PyArrow | PASS — HASH_ONLY behavior | `test_parquet_without_optional_dependency_is_hash_only`; run `48757672263` standard job and PyArrow job's mocked no-dependency test |
| Historical production inventory | NOT VERIFIED in V9 | Existing V8 inventory retained; no production data accessed |
| Restore safety | PARTIAL | Journal mechanics tested in temporary directories; no production restore |
| Observability | Implemented for deadline events; other metrics partial | No secrets or URLs in new deadline diagnostics |
| Full CI exact final HEAD | PASS | Run `48757672263`, SHA `3f06fe60d12dba8ff12036a354d47d2b26a47e11`; all 3 jobs passed, 404 tests in both Python environments |
| Production acceptance | NOT PERFORMED | Explicitly out of scope |

## Git safety

- V9 working branch: `fix/dota2ty-v9-recovery-proof-deadline`.
- V9 PR: https://github.com/Pan1kajkeew/itl-engineer/pull/111 (Draft).
- V9 PR base is the V8 PR #110 head branch because the V9 implementation depends on V8 manifest/restore changes.
- PR #110 remains open and unchanged.
- No merge, deployment, production restore, retention-policy change, or historical data deletion was performed.
- `main` and integration were not directly modified.

## Required before V9 can be COMPLETE

1. Full CI passes on the exact final V9 HEAD.
2. Verify all crash injection tests and isolated recovery E2E pass in CI.
3. Keep production Parquet inventory explicitly separate from fixture validation; scan permitted historical artifacts before claiming production-format coverage.
4. Supply permitted real historical Fernet and AES-GCM fixtures or retain explicit PARTIAL compatibility status.
5. Update inventory/acceptance documentation with verified artifact-level findings.
6. Reconcile V9 PR base dependency after PR #110 is accepted; do not merge automatically.


## Latest exact-head CI evidence

- Workflow: Dota 2 Intelligence CI
- Run ID: `48757672263`
- Tested source SHA: `3f06fe60d12dba8ff12036a354d47d2b26a47e11`
- `python-tests`: SUCCESS; **404 tests passed**
- `parquet-pyarrow`: SUCCESS; PyArrow `26.0.1`; **404 tests passed**
- The PyArrow job log explicitly records:
  - `test_parquet_with_pyarrow_decodes_rows_and_validates_metadata ... ok`
  - `test_parquet_without_optional_dependency_is_hash_only ... ok`
  - corrupt Parquet fixture detected as `FAILED` as expected by its test
- `container-build`: SUCCESS
- Compileall and dashboard JavaScript validation: PASS
- All three job timeouts: 20 minutes
- Overall workflow result: SUCCESS
- URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48757672263

Parquet FULL_VALIDATION is verified for generated fixtures with PyArrow installed. HASH_ONLY behavior is verified when PyArrow is absent. This does not establish that production historical archives contain Parquet or that unknown production Parquet bytes are valid.

The overall V9 status remains PARTIAL because real historical encrypted fixtures, production artifact inventory, and production acceptance are still not established.
