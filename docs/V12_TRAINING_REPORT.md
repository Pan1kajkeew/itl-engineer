# DOTA2TY V12 historical map training report

Run date: 2026-12-13. Data: the GitHub Actions artifact identified in [dataset quality](V12_DATASET_QUALITY_REPORT.md). This is an offline reproduction using current repository code; it does not retrain or overwrite any production/owner artifact.

| Item | Result |
|---|---|
| Algorithm / target | In-repository logistic model; `radiant_map_win` |
| Features | `elo_diff_400`, `form_diff_20`, `activity_diff_90_log` |
| Split | Chronological 70/15/15; equal timestamps stay together |
| Accepted rows | 201,181 |
| Train / calibration / test | 140,794 / 30,198 / 30,189 |
| Date range used | 2006-12-14 configured lower bound; observations through 2026-12-09 |
| Calibration | Platt logistic transform fitted on the next chronological partition; regularization selected by expanding time folds in that calibration partition |
| Model status | `CALIBRATED`; numeric map probabilities allowed by this artifact's report |
| Artifact/checksum/registry | Temporary reproduction only; no versioned model registry or committed trained artifact created |

The accepted-row count is one below the saved source report's count. The discrepancy is unresolved; model-weight identity and exact deterministic reproduction are NOT VERIFIED. Dataset-specific warnings and exclusions are summarized in the dataset and leakage reports.
