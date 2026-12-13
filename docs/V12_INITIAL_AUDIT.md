# DOTA2TY V12 initial audit

Audit date: 2026-12-13. Scope: repository and GitHub evidence only. No VDS, production filesystem, deployment, secrets, or production data were accessed or changed.

## Repository and GitHub baseline

- Repository: `Pan1kajkeew/itl-engineer`; default branch: `main`; observed main HEAD: `7d56063ca1ac4f74eb7699c758f8c892cc43e118`.
- The existing prediction-fix PR #115 is open and draft, based on PR #114's branch, at `19880d9511fbb8567390ea568e9c22275a318ede`. PR #114 is also open/draft and based on PR #113. No PR was merged or retargeted during this audit.
- Working branch: `fix/dota2ty-v12-prediction-intelligence-20261213`, based on the exact PR #115 head above. Changes remain isolated from `main`.
- Native stack lookup for PR #115 returned an empty membership. The PR dependency chain exists through base refs, but it is not registered as a native GitHub stack.
- Exact-head Actions run `49146280085` for PR #115 concluded `action_required`; it had no test jobs and is not CI PASS. The main-branch collector workflow is separate and was not triggered or modified by this work.

## Prediction evidence

The checkout does not contain the owner-described protected ~250,000-row pre-match baseline or its original model artifacts. A separate public GitHub Actions calibration artifact was downloaded to temporary local storage for offline reproduction only:

- Run: `48403978178`; artifact ID: `16338389715`; source SHA: `60ebba7dfe860325dabe4cefe5e9416a5bb7b649`.
- Compressed history SHA-256: `6a0dfd750e1c25aedc63c839ad8dd6b6384eeb3c63500849c6c6156694d81228`.
- The artifact has 230,180 records with unique match IDs, spanning 2012-06-05 through 2026-12-09.
- Current-code rerun accepts 201,181 map examples (140,794 train / 30,198 calibration / 30,189 test), one fewer than the saved report's 201,182 total and 140,795 train. The difference is unresolved; exact reproduction is not claimed.
- The run is historical map-level validation, not evidence that the protected owner baseline is loaded or that live, series, betting, or production inference works.

## Work priorities

1. Preserve and make forecast observations immutable; report standard classification and ranking metrics alongside probability metrics.
2. Keep the existing chronological feature construction and quality gates; document their scope and limitations.
3. Keep series, live-state, betting and Telegram claims gated until their full data-to-outcome path is verified.
4. Run exact local tests and CI where available; do not treat an `action_required` run as a pass.

Detailed evidence and statuses: [prediction architecture audit](V12_PREDICTION_ARCHITECTURE_AUDIT.md), [dataset quality report](V12_DATASET_QUALITY_REPORT.md), and [acceptance report](V12_ACCEPTANCE_REPORT.md).
