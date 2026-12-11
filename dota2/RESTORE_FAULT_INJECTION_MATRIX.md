# DOTA2TY V9 — Restore Fault Injection Matrix

Scope: isolated temporary directories only. All scenarios use synthetic file generations; no production paths or databases are involved.

## Scenario matrix

| ID | Injected failure point | Test evidence | Expected recovery | Status |
|---|---|---|---|---|
| FI-01 | Before PREPARING journal | `test_crash_before_preparing_journal_leaves_no_transaction` | No journal; original generation unchanged | Implemented; CI pending exact HEAD |
| FI-02 | After PREPARING / during staging | `test_crash_during_preparation_discards_staging_without_touching_live_files`; `test_crash_after_staging_file_keeps_live_generation_unchanged` | Discard staging and backups; originals remain | Implemented; CI pending |
| FI-03 | After PREPARED | `test_crash_after_prepared_state_discards_uncommitted_staging` | Discard uncommitted transaction | Implemented; CI pending |
| FI-04 | After COMMITTING, before first replacement | `test_crash_after_committing_record_before_first_replace_rolls_back` | Roll back/confirm previous generation | Implemented; CI pending |
| FI-05 | After durable backup copy | `test_crash_after_durable_backup_copy_discards_staging_and_preserves_originals` | Preserve originals; discard preparation artifacts | Implemented; CI pending |
| FI-06 | After first runtime-file replacement | `test_process_crash_after_first_non_database_replace_rolls_back_all_files` | Restore every previous participant | Existing test; baseline CI passed |
| FI-07 | After multiple runtime-file replacements | `test_crash_after_multiple_runtime_replacements_rolls_back_whole_generation` | Roll back the entire set | Implemented; CI pending |
| FI-08 | After SQLite installation | `test_process_crash_after_database_replace_rolls_back_database_and_sidecars` | Restore old DB and WAL/SHM | Existing test; baseline CI passed |
| FI-09 | Before/during post-install validation | `test_crash_during_post_install_validation_rolls_back`; `test_post_install_validator_failure_rolls_back_before_committed` | No COMMITTED state; rollback | Implemented/existing; CI pending for latest |
| FI-10 | After validation, before COMMITTED write | `test_crash_before_committed_journal_write_rolls_back` | Disk journal remains COMMITTING; rollback | Implemented; CI pending |
| FI-11 | After durable COMMITTED, before cleanup | `test_crash_after_durable_commit_finishes_cleanup_without_rollback` | Keep new generation; finish cleanup only | Existing test; baseline CI passed |
| FI-12 | During rollback | `test_recovery_is_idempotent_when_process_crashes_mid_rollback` | Repeat recovery using backups or already-restored hashes | Implemented; CI pending |
| FI-13 | After rollback, before cleanup | `test_crash_after_rollback_before_cleanup_is_idempotently_finalized` | Re-run rollback finalization and cleanup | Implemented; CI pending |
| FI-14 | Repeated recovery after interrupted restore | FI-02 through FI-13 plus second recovery assertions | Idempotent; no partial accepted generation | Implemented; CI pending |

## Acceptance notes

- The tests deliberately raise `SystemExit` at selected boundaries to emulate abrupt process termination; ordinary exception handling does not intercept these injected crashes.
- Recovery is evaluated only in fresh temporary directories.
- Synthetic byte fixtures validate journal transaction mechanics, not real production database compatibility.
- The E2E recovery test separately validates a real temporary SQLite database, embedded Manifest v2, encryption/decryption, and post-install semantic validation.
- Production crash behavior, filesystem power-loss guarantees, and uncontrolled external SQLite connections remain unverified.

## Status

Matrix implementation is present in the V9 branch. The exact current HEAD must pass the full GitHub Actions workflow before any scenario is marked CI-verified.


## CI verification

All fault-injection tests in this matrix passed as part of the full 403-test suite in GitHub Actions run `48755637938` at source SHA `4df4400495e256b37239a7856a67ecf3abf08de4`. The workflow also passed Python compilation, dashboard JavaScript validation, and container build. Run: https://github.com/Pan1kajkeew/itl-engineer/actions/runs/48755637938.
