# Dota2ty project baseline — 8 December 2026

This document records project-owner requirements and the evidence found during repository review. Owner-supplied project facts are explicitly separated from repository-verified evidence.

## 1. Selected Top-10 cohort

The uploaded workbook `Dota2_Historical_Base_Seed_2026-12-08.xlsx`, sheet `Top10_Teams`, contains these ten teams and source identifiers:

| Source rank | Team | Team ID |
|---:|---|---:|
| 1 | Team Yandex | 56702 |
| 2 | PARIVISION | 54707 |
| 3 | Team Spirit | 14009 |
| 4 | Team Liquid | 4517 |
| 5 | Natus Vincere | 2590 |
| 6 | Aurora Gaming | 51604 |
| 7 | BetBoom Team | 44755 |
| 7 | Team Falcons | 51572 |
| 8 | 1W Team | 52570 |
| 9 | LGD Gaming | 2933 |

Preserve the source ranks exactly as supplied: the seed has two rank-7 entries and no rank-10 entry. Do not silently renumber the list or interpret the source rank as a canonical global ranking.

The repository currently has three different team layers that must not be conflated:
- static name/alias resolution in `dota2/config/teams.json` (8 configured teams);
- the OpenDota live directory (the current collector uses a Top-150 provider directory);
- the separate historical model cohort loaded as `historical_top10`.

The model's historical Top-10 cohort is the intended model-training scope. Any future synchronization of the static alias list must preserve the identity-resolution tests and must not broaden the model cohort accidentally.

## 2. Owner-confirmed pre-trained baseline

The project owner confirms that a model has already been pre-trained on **250,000 pre-match observations**. This is a protected asset and a first-class migration dependency.

Before replacing, retraining, or moving that model, capture:
- exact dataset and model artifact locations;
- SHA-256 checksums and artifact versions;
- row count after deduplication (separate from raw records);
- target definition and prediction horizon;
- feature schema and feature availability timestamp;
- chronological training/validation/holdout boundaries;
- team/player canonical IDs and roster-validity intervals;
- patch/version metadata and source provenance;
- training code version and reproducible evaluation metrics.

All features must be available before the prediction cutoff. No post-match fields, target-map outcomes, or later roster/MMR information may leak into pre-match features.

**Repository verification status:** a file or manifest proving the 250,000-row baseline was not found in the current tracked `main` tree or by repository code search. Its external or Actions-artifact location remains to be identified. Do not treat the small seed workbook or the calibration artifact below as a substitute.

## 3. Separate verified Top-10 historical calibration run

GitHub Actions run [47904242971](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/47904242971), “Dota 2 Top-10 full-history calibration”, completed successfully on 7 December 2026.

It uploaded artifact `dota2-historical-calibration` (artifact ID `16104808299`, approximately 6.5 MB), containing:
- `historical/top10_map_history.json.gz`;
- `calibration/model.json`;
- `calibration/report.json`.

The run log reports a holdout count of 30,186, Brier score 0.24184, log loss 0.676365, ECE (10 bins) 0.015161, and accuracy at a 50% threshold of 56.08%. It reports no failed quality gates or blockers. These are metrics for that run's calibration report; they are not the total 250,000 pre-match observation count and must not be merged into the owner-confirmed baseline without checking the report's complete sample-count and lineage fields.

Keep this Actions artifact intact during cleanup and migration. Record its checksum and source run before using it as a migration input.

## 4. Uploaded seed workbook is not the 250,000-row training set

The workbook contains:
- 10 team aggregate rows;
- 24 selected series/matches;
- 10 sample player-game rows;
- data-quality notes and a target schema.

It is an ingestion seed and schema reference, not a complete training set. It records unresolved identity, roster-history, MMR-history, and pagination issues. Do not train or claim full calibration from this workbook alone.

## 5. Required modelling policy

- Keep series-level and map-level targets separate.
- Keep pre-match and live model outputs separate.
- Use chronological evaluation and prevent target leakage.
- Preserve roster intervals, player transfers/stand-ins, MMR/rank snapshots, patch versions, and source provenance when available.
- Bookmaker odds, lines, market probabilities, CLV, and bookmaker benchmarks are excluded from all model inputs and reporting.
