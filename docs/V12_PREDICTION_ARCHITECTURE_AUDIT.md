# DOTA2TY V12 prediction architecture audit

Audit date: 2026-12-13. Statuses describe evidence checked in this repository and the identified historical artifact; file existence alone is not considered verification.

## Existing data and inference flow

`OpenDota/history → historical_calibration.py normalization and walk-forward features → chronological train/calibration/test → logistic map model + Platt calibration → quality gates → map_forecast.py → store.py forecast observations → forecast_audit.py`.

Series training is separate: `series_model.py` builds completed-series examples from player and roster observations, fits and calibrates a BO3/BO5 model, and persists its report. The live path is `collector.py → live.py/live_engine.py`; it emits rule-based candidate screens with `WAIT`, not live model probabilities. Telegram/report delivery consumes collector outputs, but the complete prediction-to-outcome E2E path is not verified.

## Status matrix

| Area | Status | Evidence / limitation | Next action |
|---|---|---|---|
| Historical map ingestion and time-safe features | PASS (scoped) | `historical_calibration.py`: `build_walk_forward_features`, `split_by_timestamp`; regressions cover future cutoff, duplicate identity and timestamp boundaries. | Keep temporal and identity regressions in CI. |
| Map model training and calibration | PASS (scoped) | `fit_temporal_calibration`; rerun on the identified Actions artifact produced a calibrated report and passed current quality gates. Not the protected owner baseline. | Resolve the one-row difference; locate and fingerprint the protected baseline. |
| Map inference | PASS (scoped) | `predict_map_probability` validates calibrated model, team history, finite outputs and complementary probabilities. | Add a full production caller + prediction snapshot integration test. |
| Prematch schedule prediction | PARTIAL | `map_forecast.py` builds a team-form baseline only for exact, fresh confirmed live maps; no verified scheduled-fixture E2E caller. | Separate scheduled prematch inference and persist immutable snapshots. |
| Series model training | PARTIAL | `series_model.py` has temporal fitting, Platt calibration, roster quality and release gates; no verified eligible production inference caller was found. | Verify real series artifact, caller, roster provenance and holdout quality. |
| Live-state prediction | NOT VERIFIED | `collector.py` reports `live_probability_model_status=NOT_CALIBRATED`; `live_engine.py` uses a rule-based candidate screen and forces `WAIT` / `bet_allowed=false`. | Acquire legitimate time-stamped live training snapshots and validate by match-level split. |
| Betting decision | NOT VERIFIED | No complete model probability + fresh market odds + uncertainty + risk-limit path was verified. | Keep all signals non-actionable until an audited EV/risk gate is implemented. |
| Forecast persistence and audit | PARTIAL | `store.py` stores map observations; `forecast_audit.py` checks exact map identity and pre-match timing. Outcome scoring and a complete append-only prediction ledger remain absent. | Add outcome resolution and immutable model/feature provenance records. |
| Telegram/report delivery | NOT VERIFIED (prediction E2E) | Delivery infrastructure exists, but no end-to-end assertion ties a calibrated prediction, audited decision, sent message and result reconciliation together. | Add offline E2E coverage without sending real messages. |
| End-to-end system | NOT VERIFIED | No verified historical/live-to-outcome pipeline spanning data, inference, decision, notification and scoring. | Build offline integration first; do not synthesize live predictions. |

## Model and artifact inventory

- Map model: deterministic in-repository logistic regression, three team-history features, chronological 70/15/15 split, Platt calibration; artifact path is runtime `calibration/model.json`.
- Series model: separate logistic/Platt model with player/roster features; runtime artifact paths are `calibration/series_model.json` and `calibration/series_report.json`. A validated, consumed production model was not demonstrated.
- Live model: none verified; explicitly `NOT_CALIBRATED`.
- No versioned model registry with validated dataset fingerprint, artifact checksum, approval lifecycle and rollback was verified.
- The owner-described ~250K dataset/model lineage is protected but absent from this checkout; the Actions history artifact is a distinct dataset.

## Confirmed defects and risk

- Map forecast observations previously used `INSERT OR REPLACE`, allowing a later same-key prediction to erase the first stored observation. The write now ignores an identical duplicate and raises on conflicting content; regression coverage verifies the original prediction remains auditable.
- The metric report previously omitted ROC-AUC, precision, recall, F1 and a confusion matrix. These are now included with a fixed 0.5 classification threshold; this is a reporting gap, not evidence of improved predictive quality.
- Two existing prediction integrity defects are fixed on the parent PR: post-cutoff matches no longer alter map inference state; conflicting duplicate series observations are excluded.
- Major open risks: missing owner baseline provenance, one accepted-row discrepancy, series deployment/caller and artifacts, absent live ML, no validated betting/market data path, incomplete outcome ledger, and no prediction-to-Telegram E2E proof.

## Recommended implementation order

1. Verify and preserve the owner baseline and dataset lineage; resolve count discrepancies.
2. Complete prediction snapshots and outcome reconciliation without overwrites.
3. Verify scheduled prematch and series inference against temporal holdouts.
4. Collect genuine time-indexed live snapshots; train and evaluate by whole match.
5. Implement a calibrated, risk-gated decision layer only after validated odds provenance exists.
6. Add offline E2E Telegram payload tests and drift monitoring; keep delivery and betting disabled unless gates pass.
