# Dota2ty project baseline — 8 December 2026

This document separates owner-confirmed project facts, the uploaded seed workbook, and artifacts verified directly from GitHub Actions. These sources must not be silently treated as the same dataset or team cohort.

## 1. Owner-selected Top-10 cohort

The uploaded workbook Dota2_Historical_Base_Seed_2026-12-08.xlsx, sheet Top10_Teams, contains these ten teams and supplied identifiers:

| Source rank | Team | Workbook Team ID |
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

Preserve the ranks exactly as supplied: there are two rank-7 entries and no rank-10 entry. Do not silently renumber the cohort or treat the source rank as a canonical global rank.

## 2. Important distinction: the verified calibration run used a different Top-10

The successful Actions artifact described below does not use the exact ten-team cohort in the uploaded workbook. Its report lists this automatically selected Top-10:

| Model rank | Team | Model Team ID | Activity |
|---:|---|---:|---|
| 1 | Team Yandex | 9823272 | ACTIVE |
| 2 | TEAM VISION | 9572001 | ACTIVE |
| 3 | Team Liquid | 2163 | ACTIVE |
| 4 | Team Spirit | 7119388 | ACTIVE |
| 5 | PARIVISION | 9824702 | ACTIVE |
| 6 | Natus Vincere | 36 | ACTIVE |
| 7 | Team Falcons | 9247354 | ACTIVE |
| 8 | Tundra Esports | 8291895 | RECENT_365D |
| 9 | SouthAmericaRejects | 10108947 | RECENT_365D |
| 10 | Nigma Galaxy | 10136357 | ACTIVE |

The two cohorts differ materially: Aurora Gaming, BetBoom Team, 1W Team and LGD Gaming appear in the workbook cohort but not in the artifact's Top-10; TEAM VISION, Tundra Esports, SouthAmericaRejects and Nigma Galaxy appear in the artifact but not in the workbook. The team IDs also differ for several shared names (for example Team Yandex, Liquid, Spirit and PARIVISION).

**Do not claim that this calibration run trained the workbook's selected Top-10.** Before future training, resolve the intended cohort using canonical team identity and validity intervals. Do not overwrite the supplied team IDs with IDs from the calibration report without a source-backed identity reconciliation.

The repository has several separate team layers which must remain distinct:
- static name/alias resolution in dota2/config/teams.json (8 configured aliases/groups today);
- the dynamic OpenDota live directory (the runtime collector uses a Top-150 provider directory);
- the historical Top-10 chosen by the backfill workflow;
- the owner-selected Top-10 in the uploaded workbook.

The static alias list is currently relied upon by tests and must not be casually changed to make the layers appear identical.

## 3. Owner-confirmed 250,000 pre-match baseline

The project owner confirms an existing pre-trained baseline built from approximately **250,000 pre-match observations**. Treat its raw dataset, model weights, feature schema, temporal split, roster snapshots, patch metadata, and provenance as protected assets. Do not overwrite, delete, or retrain over it during cleanup or migration.

Before using or replacing that baseline, record:
- exact dataset and model artifact locations;
- SHA-256 checksums and artifact versions;
- raw row count and deduplicated/accepted sample count separately;
- target definition, unit of prediction (map or series), and prediction horizon;
- feature schema and feature availability cutoff;
- chronological train/calibration/holdout boundaries;
- canonical team/player IDs and roster-validity intervals;
- patch/version metadata and source provenance;
- training code version and reproducible evaluation metrics.

All features must be available before the prediction cutoff. No post-match fields, target-map outcomes, or later roster/MMR information may leak into pre-match features.

**Repository verification status:** the exact owner-described 250,000-row baseline (its original dataset and model artifacts) was not identifiable as a tracked file or manifest in the current repository. It must remain a separate protected dependency until its actual location and lineage are supplied or discovered. The verified calibration artifact below is a different, explicitly measured run and must not be substituted for it.

## 4. Verified historical calibration artifact from Actions

GitHub Actions run [47904242971](https://github.com/Pan1kajkeew/itl-engineer/actions/runs/47904242971), “Dota 2 Top-10 full-history calibration”, completed successfully on 7 December 2026.

Artifact:
- name: dota2-historical-calibration;
- artifact ID: 16104808299;
- size: 6,544,089 bytes;
- ZIP SHA-256: d72fe0dc20d14bd920be3dae74a250bb3f57005d6ecbb18c9dbba6687f0e3129;
- contents:
  - historical/top10_map_history.json.gz;
  - calibration/model.json;
  - calibration/report.json.

### Dataset accounting reported by the run

| Stage | Rows/maps |
|---|---:|
| Raw OpenDota /proMatches rows | 253,599 |
| Unique map records after deduplication | 230,155 |
| Accepted model observations | 201,165 |
| Training split | 140,783 |
| Calibration split | 30,196 |
| Test / holdout split | 30,186 |

The source history was fully paginated to provider exhaustion: 2,536 pages, 10 teams successfully fetched, zero team fetch failures, no conflicting match IDs dropped, history complete. The reported history spans 5,298.16 days, from 5 June 2012 through 7 December 2026.

This explains why a rounded “about 250,000” may describe the raw source rows, but it does **not** describe the accepted observations passed into the fitted model: the verified model report says 201,165 total observations. Keep all three counts visible and do not call them interchangeable.

### Model scope and method

- target: radiant_map_win (map-level result, not BO3/BO5 series winner);
- method: chronological 70/15/15 logistic model followed by Platt calibration;
- features: elo_diff_400, form_diff_20, activity_diff_90_log;
- scope: one shared global map model with Top-10 team holdout diagnostics;
- individual team models: 0;
- individual team calibrators: 0;
- numeric_probabilities_allowed: true in this artifact's quality-gated report.

### Holdout metrics

| Metric | Value |
|---|---:|
| Holdout rows | 30,186 |
| Brier score | 0.24184 |
| Log loss | 0.676365 |
| ECE, 10 bins | 0.015161 |
| Accuracy at 50% threshold | 56.0823% |
| Holdout calibration slope | 1.08028 |
| Holdout calibration intercept | 0.053308 |

All reported quality gates passed; failed_quality_gates and blockers are empty. These measurements belong only to this shared map-level calibration run. They are not validation evidence for the separate owner-described 250,000-observation baseline or for a series-winner model.

The GitHub Actions artifact is temporary storage with a 90-day retention period. Preserve an external durable copy and checksum during migration; do not rely on the Actions retention window as the only archive.

## 5. Uploaded seed workbook is not the 250,000-row training set

The workbook contains:
- 10 team aggregate rows;
- 24 selected series/matches;
- 10 sample player-game rows;
- data-quality notes and a target schema.

It is an ingestion seed and schema reference, not a complete training set. It records unresolved identity, roster-history, MMR-history, and pagination issues. Do not train or claim full calibration from this workbook alone.

## 6. Required modelling and migration policy

- Keep the owner-selected Top-10 separate from the auto-ranked Top-10 in the current calibration artifact until identities are reconciled.
- Keep map-level targets and series-level targets separate.
- Keep pre-match and live model outputs separate.
- Preserve the original 250K baseline and its checksums before any retraining.
- Use chronological evaluation and prevent target leakage.
- Preserve roster intervals, player transfers/stand-ins, MMR/rank snapshots, patch versions, and source provenance when available.
- Bookmaker odds, lines, market probabilities, CLV, and bookmaker benchmarks are excluded from all model inputs and reporting.


## 7. Owner-selected Top-10 cross-provider identity map

A versioned, source-backed crosswalk is stored in [config/owner_top10_identity_map.json](config/owner_top10_identity_map.json). It preserves the workbook's source ranks and Cito IDs and records the corresponding current OpenDota IDs.

The Cito IDs were checked with Cito team search and team statistics. Nine OpenDota mappings have direct Cito-series → OpenDota-map → OpenDota-match-detail evidence. Team Falcons currently has a Cito ID and an exact-name OpenDota directory match, but its match-level link remains unverified. The file records that distinction explicitly.

| Owner-selected team | Cito ID | OpenDota ID | Current evidence |
|---|---:|---:|---|
| Team Yandex | 56702 | 9823272 | Match-linked |
| PARIVISION | 54707 | 9824702 | Match-linked |
| Team Spirit | 14009 | 7119388 | Match-linked |
| Team Liquid | 4517 | 2163 | Match-linked |
| Natus Vincere | 2590 | 36 | Match-linked |
| Aurora Gaming | 51604 | 9467224 | Match-linked |
| BetBoom Team | 44755 | 8255888 | Match-linked |
| Team Falcons | 51572 | 9247354 | Directory-name match only |
| 1W Team | 52570 | 10182357 | Match-linked as OpenDota display name `1win` |
| LGD Gaming | 2933 | 15 | Match-linked |

### Identity safeguards

- Cito IDs and OpenDota IDs are provider-specific; they must never be treated as equal.
- The crosswalk reflects current/observed matches, not a proven all-time identity mapping. All `valid_from_utc` and `valid_to_utc` fields are deliberately null pending historical evidence.
- OpenDota has multiple similar identities: Aurora.1xBet (9255706), a second LGD Gaming entry (10150538), and BB Team (9131584) are not silently merged into the owner-selected Aurora, LGD Gaming, or BetBoom Team records.
- Cito displays the mapped 1W entity as `1W Team`; OpenDota displays it as `1win`. Only the supplied map-level crosswalk is established so far.
- Team Falcons is not yet match-linked across providers. Its current OpenDota ID is supported by the exact-name directory record and the historical calibration report, but that is weaker than a Cito map link.
- Current Cito team aggregates are snapshots and do not have a specified observation window in the provider contract. The workbook values differ by one loss from current Cito snapshots for Team Yandex, Team Liquid and LGD Gaming; treat this as snapshot drift, not as a source to backfill training labels.
- Do not use this crosswalk to rewrite all historical rows until provider-specific IDs, historical name transitions, and team-identity validity intervals have been checked against actual matches.


## 8. Series-model collection status and next action

The latest available runtime snapshot from `chatgpt-bridge-inbox:bridge/latest.json`, captured at `2026-12-07T23:54:00Z`, reported:
- `series_calibration_model.status = COLLECTING_PLAYER_HISTORY`;
- 0 usable series examples (0 train / 0 calibration / 0 test);
- 24,045 completed BO3/BO5 series candidates in the 1,095-day window;
- first-map details collected for 10 series; all-map details collected for 30 maps;
- 58,664 map-detail records still waiting;
- current detail budget: 4 map-detail requests per collector cycle;
- no bookmaker data used.

A local count over the verified historical archive, using the exact completed-series selection rules and the owner Top-10 OpenDota IDs, found **1,343** completed series involving the selected cohort, representing **3,374** map-detail records. Counts by team overlap are shown below and can overlap because a series may involve more than one selected team.

The detail-fetch queue is therefore updated to prioritize exact owner-Top-10 team-ID matches first, then continue with every other professional series. This does not restrict model fitting to the owner cohort: all series remain eligible for the shared series model, and every example is still constructed chronologically with a pre-series cutoff. The report exposes owner-cohort queue progress separately.

The series model must remain `COLLECTING_PLAYER_HISTORY` and numeric series probabilities must remain disabled until its minimum sample requirements, temporal calibration, recent holdout coverage, and all quality gates pass.

Per-team overlap counts in the verified archive (series / map-detail records; rows overlap when two selected teams meet in the same series):

| Owner-selected team | Series | Map-detail records |
|---|---:|---:|
| Team Yandex | 119 | 301 |
| PARIVISION | 51 | 125 |
| Team Spirit | 246 | 613 |
| Team Liquid | 263 | 674 |
| Natus Vincere | 196 | 501 |
| Aurora Gaming | 222 | 558 |
| BetBoom Team | 221 | 555 |
| Team Falcons | 224 | 572 |
| 1W Team | 37 | 90 |
| LGD Gaming | 65 | 151 |

These rows are per-team intersections and must not be summed to infer the unique 1,343 series or 3,374 map-detail records.


## 9. Owner-selected Top-10 holdout diagnostics

The map calibration report now includes `owner_team_coverage`, and the collector snapshot exposes it as `owner_top10_team_coverage`. Diagnostics are keyed by exact OpenDota ID from the source-backed owner identity map, with source rank, Cito ID and mapping status retained.

The block reports each team's appearances in the chronological train, calibration and holdout splits. Per-team metrics are emitted only after the minimum 30 holdout map threshold; smaller samples are explicitly marked insufficient. These are diagnostics of the single shared map model, not team-specific models. The complete global professional-map dataset remains eligible for training, and the existing model features and weights are unchanged by this reporting addition.
