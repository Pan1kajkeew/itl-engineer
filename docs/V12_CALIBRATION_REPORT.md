# DOTA2TY V12 calibration report

The historical map pipeline uses a chronological calibration partition separate from both the earlier training partition and the later test partition. Platt regularization is selected with expanding chronological folds in the calibration window; Platt weights are then fitted on that window. The newest test partition is used for reported metrics and an unregularized calibration slope/intercept diagnostic, not for selecting the Platt penalty.

For the identified artifact rerun, calibrated holdout ECE (10 bins) was 0.015290, Brier score 0.241835, log loss 0.676355, calibration slope 1.081830 and intercept 0.053463. The current report's configured gates all passed. Reliability bins are persisted in the report; individual high-probability bins have small sample counts and should not be read as precise guarantees.

The report now also includes threshold 0.5, precision, recall, F1, tie-aware ROC-AUC and confusion counts. ROC-AUC is explicitly `null` when the evaluation labels contain only one class. These additions improve diagnostic completeness; they do not change model fitting or calibrator selection.

Calibration is specific to this map dataset/model and historical period. Calibration of series, live-state or betting probabilities is NOT VERIFIED.
