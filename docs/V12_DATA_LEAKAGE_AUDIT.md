# DOTA2TY V12 data leakage audit

Audit date: 2026-12-13. This is a scoped audit of the existing map/series temporal paths, not a proof that every stored feature is historically valid.

## Confirmed protections

- `historical_calibration.split_by_timestamp()` creates chronological 70/15/15 partitions and keeps equal timestamps in the same partition.
- Walk-forward map features are built from prior state; matches after `training_end` are excluded from both training rows and latest inference state. Regression: `test_matches_after_training_end_do_not_change_latest_prediction_state`.
- Same-timestamp map observations use pre-timestamp state. Regression: `test_simultaneous_maps_use_pre_timestamp_state`.
- Duplicate map observations are reconciled; conflicting map identity is dropped.
- Series observations are normalized and deduplicated by match ID. Conflicting series/time/player evidence excludes every copy from examples and player history. Regression: `test_build_series_examples_rejects_conflicting_duplicate_match_observations`.
- Calibration regularization is selected with expanding chronological folds inside the calibration window; the test split is evaluated after fitting and is not used to select the Platt penalty.
- Forecast observation persistence now rejects conflicting rewrites at the same `(map_id, captured_at_utc)` key.

## Remaining NOT VERIFIED items

- Every underlying provider field's true publication/availability time, especially player MMR/rank, roster membership, patch and role history.
- Duplicate or overlapping underlying source records beyond the tested match/map keys.
- Live snapshot leakage across neighboring frames; a live dataset and match-grouped train/test experiment are absent.
- Series model quality on a verified, current, independent series holdout and its actual production inference caller.
- Artifact and feature-schema provenance for the owner-confirmed baseline.

Do not treat passing the listed regressions as a global “leakage-free” certification. Keep numeric live and series output gated until their evidence exists.
