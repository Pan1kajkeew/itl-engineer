# DOTA2TY V12 prediction-intelligence acceptance

Audit date: 2026-12-13. Overall result: **IN PROGRESS**.

## Completed in this prediction branch

- Protected the original map forecast observation from same-key overwrite. Identical retries are idempotent; conflicting retries fail explicitly.
- Added tie-aware ROC-AUC, precision, recall, F1, classification threshold and confusion-matrix fields to historical calibration metrics.
- Reproduced historical map training on the identified Actions artifact with current code; recorded provenance, full metrics and the one-row accepted-count discrepancy.
- Documented the actual architecture and explicitly gated series/live/betting/Telegram E2E claims.

## Local verification

Local verification passed: 525 tests without PyArrow (one expected optional-dependency skip), 525 tests with PyArrow, Python compilation, `git diff --check`, quality-lock registry JSON parsing, the repository dashboard JavaScript/contract checks, and Docker image build. These checks cover the current local working tree, not a pushed commit SHA.

## Acceptance is not complete

- The prior exact-head Actions workflow for PR #115 concluded `action_required` without jobs; no CI PASS is claimed for this branch.
- The repository does not contain the protected owner-described ~250K dataset/model.
- Current history rerun differs from its stored report by one accepted training row.
- No validated production series caller, calibrated live-state model, authorized betting path, prediction-to-Telegram E2E or complete outcome ledger was demonstrated.
- No production/VDS access or changes occurred.

See [initial audit](V12_INITIAL_AUDIT.md), [architecture audit](V12_PREDICTION_ARCHITECTURE_AUDIT.md), [validation report](V12_MODEL_VALIDATION_REPORT.md), and [remaining risks](V12_REMAINING_RISKS.md).
