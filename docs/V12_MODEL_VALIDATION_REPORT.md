# DOTA2TY V12 model validation report

Holdout: 30,189 later map observations in the historical artifact. All values below are from the current-code rerun and rounded to six decimals.

| Metric | Calibrated map model | Constant 0.5 baseline |
|---|---:|---:|
| Accuracy at 0.5 | 0.560767 | 0.513697 |
| Precision at 0.5 | 0.574103 | 0.513697 |
| Recall at 0.5 | 0.561517 | 1.000000 |
| F1 at 0.5 | 0.567740 | 0.678732 |
| ROC-AUC | 0.595970 | 0.500000 |
| Log loss | 0.676355 | 0.693147 |
| Brier score | 0.241835 | 0.250000 |
| ECE, 10 bins | 0.015290 | 0.013697 |

Calibrated holdout confusion matrix at threshold 0.5: TP 8,708; FP 6,460; TN 8,221; FN 6,800. The constant baseline predicts every row positive at the 0.5 threshold; its accuracy is the observed positive frequency.

The model improves holdout log loss, Brier score, ROC-AUC and accuracy relative to the constant baseline, but ranking power is modest (ROC-AUC 0.596). Accuracy alone is not evidence of betting value. Configured gates passed: history complete, Brier 0.245 max, log loss 0.69 max, ECE 0.10 max, calibration slope 0.5–1.5 and absolute intercept 0.35 max. Observed holdout calibration slope/intercept were 1.081830 / 0.053463.

These are historical offline metrics for one map-level artifact, not evidence for the owner baseline, a series model, live-state predictions, ROI, future performance or current production.
