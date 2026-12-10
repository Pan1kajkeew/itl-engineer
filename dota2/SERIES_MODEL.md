# Historical Player & Series Winner Model

## Purpose

This is a separate series-level model. A BO3/BO5 is one training observation, never three or five supposedly independent observations. A sample is admitted only when OpenDota supplies an explicit series ID, league context, consistent team pair, completed result, and enough player-identity evidence on map one.

## Historical collection

The pipeline reads the existing historical OpenDota `/proMatches` archive. It selects completed BO3/BO5 series from the last 1,095 days, then incrementally requests `/matches/{match_id}` details for maps in each series. It reuses any relevant details already fetched by the main collector and makes at most four additional detail requests per five-minute collector cycle by default. Failed or unparseable map details are persisted with exponential retry backoff, so one unavailable old match cannot consume every subsequent collection slot.

Map one provides the roster snapshot used to build the pre-series training row. Every successfully collected map in that series may contribute individual player performance history for later series. A map from the target series is never included in the target series' own pre-match features. The first chronological series with no earlier player observations is counted as a normal history warm-up (`NO_PRIOR_PLAYER_HISTORY_WARMUP`), separately from later candidates that have some but insufficient prior player history (`INSUFFICIENT_PRE_SERIES_PLAYER_HISTORY`).

The encrypted Actions runtime artifact persists:

- `historical/player_series_observations.json.gz` — time-stamped map and player observations;
- `calibration/series_model.json` — fitted model weights;
- `calibration/series_report.json` — sample coverage, skipped rows, quality gates and holdout diagnostics.

The same files are restored on the next scheduled cycle. They are not published to the public bridge branch.

## Player and roster features

For each candidate series, only observations with timestamps earlier than its start are used:

- recent player form: GPM, XPM, KDA, map win rate and prior professional-map count;
- OpenDota medal/rank snapshot (`rank_tier`);
- exact numeric MMR only when an explicit numeric MMR field exists;
- five-player identity coverage, lineup continuity, teammate co-appearance and team tenure;
- player movements between teams as observed in historical lineups;
- observed role/position history, role switches over 90 days and unique role coverage;
- performance specifically on the player's most common historical role: GPM, XPM, KDA and win rate;
- change in GPM after a player appears for a new team, plus number of maps observed since joining;
- direct-versus-inferred role coverage, so weak lane/farm-based role evidence cannot silently look like confirmed position data.

This lets the model compare, for example, a player who historically performed as position 1 but has recently been fielded in position 5, while also measuring whether that role transition coincided with changes in personal output and team results.

## Roster evidence and data-quality diagnostics

Every newly normalized player observation carries field-level provenance for the player ID, display name, direct position, rank tier, exact numeric MMR (when supplied), and available match statistics. The map observation records the OpenDota match-detail endpoint pattern and the collector fetch timestamp. The fetch timestamp is not presented as an upstream provider update time; OpenDota match details do not expose a reliable update timestamp in this pipeline.

Each series-model report includes a `roster_data_quality` diagnostic with:
- map-observation and duplicate-map-ID counts;
- player-ID coverage and the number of complete 5-versus-5 lineups;
- first-map lineup coverage for candidate series;
- direct, inferred, and unknown role evidence separately;
- exact numeric MMR and `rank_tier` coverage as separate measures;
- per-field source attribution and player-stat coverage;
- missing/invalid timestamps and legacy observations without field-level provenance.

Older records are not retrospectively assigned field-level source claims. They remain visible as legacy/unattributed observations until they are naturally refreshed from the source. These diagnostics do not silently change the training sample, calibrate a model, or override the existing release gates.

## MMR and role semantics

`rank_tier` is a medal/rank proxy, not numeric MMR. It is never converted into invented MMR. Missing exact MMR remains null and has a separate coverage indicator. The OpenDota rank history endpoint reports timestamped rank-tier/medal changes, not a continuous numeric MMR history.

A direct position field in a source is tagged `DIRECT`. If it is absent, the current OpenDota fallback cautiously infers position from lane classification and team GPM ordering, with an explicit `INFERRED` provenance tag. OpenDota lane role is not silently treated as an official 1–5 position. Unknown positions remain unknown. STRATZ exposes match-level `position`, `lane` and `role` fields and is a potential higher-confidence role source, but this repository's current collector does not yet call STRATZ; no STRATZ data is claimed to be in this training set.

Team changes are reconstructed from observed player lineups; they are not labelled official transfer announcements. Confirmed transfer dates and official role-change records can be merged later from an attributed roster-history source without overwriting match-observed evidence.

## Training and release gates

- One record per completed series, grouped by explicit series ID, league and the same two teams.
- BO3/BO5 result and winner must be internally consistent.
- Chronological 70/15/15 train/calibration/test split.
- Minimum 1,500 usable series, 225 calibration series, 225 holdout test series.
- At least three chronological folds are required for Platt regularization selection.
- At least 50 holdout series must fall within the last 365 days; an old-only test set cannot enable current numeric probabilities.
- Calibration gates: ECE ≤ 0.12, Brier ≤ 0.25, log loss ≤ 0.70, slope 0.5–1.5, absolute intercept ≤ 0.35, and complete match-history gate.
- No numeric probability is enabled unless every gate passes.
- Current prediction additionally requires exactly five confirmed player IDs per team and sufficient pre-series player history.

## Explicitly excluded

Bookmaker feeds, odds, market probabilities and market benchmarks are prohibited from collection, features, training, calibration and output. A model with insufficient roster history remains `COLLECTING_PLAYER_HISTORY`; it does not turn a candidate into a BET signal.


## Owner-selected Top-10 queue priority

The incremental detail collector uses the versioned identity map in `config/owner_top10_identity_map.json` and exact per-match OpenDota team IDs. Its queue tiers are:

1. Team Yandex and Team Liquid first-map details;
2. first-map details for the remaining owner-selected Top-10;
3. first-map details for all other completed professional series;
4. additional map details, using the same focus → owner Top-10 → general tiers.

Within each tier, series remain chronologically ordered. This prioritizes the evidence needed to create one valid sample per series before spending the bounded detail budget on later maps. The default budget remains four direct detail requests per five-minute collector cycle; the interval between consecutive direct requests is at least 1.1 seconds by default. Existing details fetched by the main collector are reused and are not requested a second time.

The queue is reconstructed deterministically from the archived map history, exact observed match IDs and the persisted `fetch_attempts` checkpoint in `historical/player_series_observations.json.gz`. The checkpoint survives scheduled-run restarts through the encrypted runtime-state artifact. Duplicate match IDs are skipped. First-map identity is matched only by the explicit `first_match_id`; no fixture, team-name or approximate-time mapping is used to manufacture a link.

Retry policy distinguishes transient provider failures from permanent missing/unusable detail:
- HTTP 429 honours OpenDota's `Retry-After` value (bounded to one hour); without a usable header it uses a short exponential delay.
- HTTP 5xx and transport exceptions use a short exponential delay capped at one hour.
- Permanently unavailable or unparseable player details keep the longer exponential retry, capped at 30 days, so they cannot consume every five-minute slot.
- Failed responses retain the exact `requested_match_id`, even when no match payload was returned.

The queue order is used only for downloading map details. `build_series_examples()` still sorts completed series by start time, applies a strict pre-series cutoff, builds the target series' feature row before adding that series' player observations to future history, and retains all maps from earlier series for subsequent player/roster history. Thus the queue optimization does not relax chronological evaluation or permit current-series/future-map leakage.

The collector snapshot/report exposes progress and throughput:
- `owner_top10_series_in_window`, `owner_top10_first_map_details_collected`, `owner_top10_maps_waiting_for_details`;
- `focus_team_series_in_window`, `focus_team_first_map_details_collected`, `focus_team_series_waiting_for_details`;
- `first_map_queue_due`, `first_map_queue_backoff`, `additional_map_queue_due`, `additional_map_queue_backoff`;
- `first_map_details_added_this_cycle`, `additional_map_details_added_this_cycle`;
- `detail_fetches_this_cycle`, `detail_fetch_successes_this_cycle`, `detail_fetch_errors_this_cycle`, `next_queue_stage`.

The priority uses exact per-match OpenDota IDs. It does not rewrite team names, join historical organizations across unverified ID transitions, infer series identity, change model gates or create individual team calibrators.



## Owner-selected Top-10 diagnostics for the shared map model

The global map model now reports a second, separate holdout-coverage block for the owner-selected Top-10 from `config/owner_top10_identity_map.json`. This block is computed by exact OpenDota team ID, not display name, because provider display names and historical organization IDs can change.

For each selected team it records history appearances and split appearances (train/calibration/holdout), then evaluates the existing shared model's holdout predictions from that team's perspective. Metrics are shown only when the team has at least 30 holdout maps; otherwise the status is explicitly `NO_HOLDOUT_OBSERVATIONS`, `INSUFFICIENT_TEAM_HOLDOUT`, or `MODEL_NOT_FIT_OR_INCOMPLETE_HOLDOUT_OUTPUT` when no complete set of fitted holdout scores exists.

This is diagnostic reporting only:
- the global model still trains on the full accepted professional-map dataset;
- no per-team weights or calibrators are fitted;
- the existing global feature schema and weights are not changed by this report;
- exact current OpenDota IDs do not assert all-time historical organization continuity; transitions must be proven separately.

- each team row exposes `temporal_coverage_status`: a team with no train/calibration appearances is explicitly marked `HOLDOUT_ONLY_NO_TRAIN_OR_CALIBRATION_HISTORY`; it is not treated as temporally representative of the global model;
- team holdout metrics include Brier skill and log-loss improvement against the constant 50% baseline, plus a Wilson 95% interval for threshold accuracy; these are diagnostics, not separate team calibration gates or betting permissions.


## Refreshing owner diagnostics from persisted map-model weights

The incremental collector does not retrain the global map model on every five-minute cycle. When it opens a legacy report that predates owner-selected diagnostics, it reconstructs the original chronological train/calibration/holdout rows inside that report's saved training period, applies the saved base and Platt weights, and writes only the missing owner Top-10 diagnostic block.

This refresh does not fit weights, change model gates, move split boundaries, or use maps recorded after the saved training-period end. Subsequent collector snapshots expose the saved diagnostic block; a new model fit regenerates it from that fit's own split.


Each accepted series training row carries the first map's `match_id` as its stable example identifier. This is required by the shared chronological splitter, which orders rows by `(start_time, match_id)`; it does not change the target, feature vector, or pre-series cutoff.
