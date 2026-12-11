# DOTA2TY V9 — Parquet Validation Report

## Scope

V9 separates byte-level integrity from semantic Parquet verification.

- With PyArrow installed, the integrity inventory opens Parquet metadata, streams every record batch, counts decoded rows, reconciles the decoded row count with the file metadata, fingerprints the schema, and records FULL_VALIDATION.
- Without PyArrow, the file remains byte-hashable but semantic decoding is not claimed. The result is HASH_ONLY with an explicit pyarrow_not_installed reason.
- A Parquet decode or metadata failure is reported as FAILED, including a bounded error type.

## Tests

- test_parquet_with_pyarrow_decodes_rows_and_validates_metadata
  - Creates a real Parquet file with two rows and two row groups.
  - Verifies complete batch decoding, row-count reconciliation, row-group count, schema fingerprint, and FULL_VALIDATION.
  - Creates a corrupt Parquet file and verifies that parsing is marked FAILED.
- test_parquet_without_optional_dependency_is_hash_only
  - Simulates PyArrow being unavailable.
  - Verifies HASH_ONLY and not_verified semantic status rather than false success.

## Exact-head CI evidence

- Workflow run: 48762024697
- Tested SHA: ad0d15ae18e7361307a050ca21e5dad0ec4849f2
- PyArrow version installed by CI: 26.0.1
- Job parquet-pyarrow: SUCCESS; 413 tests passed
- Standard python-tests job: SUCCESS; 413 tests ran, 1 PyArrow-dependent test skipped as expected
- container-build: SUCCESS
- production-readonly-audit: SUCCESS
- Compileall and dashboard JavaScript checks: PASS
- Run URL: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48762024697

## Evidence boundary

This verifies the implementation against generated Parquet fixtures and both dependency modes. The pinned production runtime artifact audited in the same workflow contained no Parquet member. This does not claim that all production historical archives were scanned or certify any Parquet artifact outside the pinned Actions artifacts.
