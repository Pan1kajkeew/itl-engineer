# Historical Player & Series Winner Model

## Purpose

This is a separate series-level model. It does not reuse map outcomes as independent series samples. Every training row represents one completed BO3/BO5 series with an explicit provider series ID, a verified pair of teams, a completed result, and the first map's player identities.

## Evidence collected

The pipeline reads the existing historical OpenDota `/proMatches` archive and incrementally backfills the first map of each completed series using `/matches/{match_id}`. The worker fetches at most four additional first-map details per five-minute collector cycle by default. The current snapshot's already-fetched details are reused where they match the first map.

The encrypted Actions runtime artifact persists:

- `historical/player_series_observations.json.gz` — first-map lineups and time-stamped player observations;
- `calibration/series_model.json` — model weights when a model has been fitted;
- `calibration/series_report.json` — data coverage, skipped rows, quality gates and holdout diagnostics.

The same files are restored on the next scheduled cycle. They are not published to the public bridge branch.

## Player and roster features

For each series, features are assembled strictly from observations with timestamps earlier than the series start:

- recent player form: GPM, XPM, KDA, map win rate and prior professional-map count;
- historical OpenDota medal/rank snapshot (`rank_tier`);
- exact numeric MMR only when a source explicitly supplies an MMR field;
- five-player identity coverage, lineup continuity and observed tenure;
- player changes between teams as observed in prior lineups;
- observed role/position history, role switches over 90 days and unique role coverage;
- prior teammate co-appearance/synergy.

A first-map player identity is used to establish the series lineup, but statistics and the role played in that same map are excluded from that series' pre-match features. The map can contribute to the player's history only for later series.

## MMR and role semantics

`rank_tier` is a medal/rank proxy, not numeric MMR. It is never converted into an invented MMR value. Missing MMR is null and has a separate coverage indicator.

A direct position field in the source is tagged `DIRECT`. If it is absent, the pipeline cautiously infers position from lane and team GPM ordering and records the inference source. OpenDota lane role is not silently treated as an official 1–5 role label. Unknown positions remain unknown.

Team changes are reconstructed from observed player lineups; they are not labelled official transfer announcements. Confirmed transfer dates and role announcements can be merged later from an attributed roster-history source, without overwriting match-observed evidence.

## Training and release gates

- One record per completed series, grouped by explicit series ID, league and the same two teams.
- BO3/BO5 result and winner must be internally consistent.
- Chronological 70/15/15 train/calibration/test split.
- Minimum 600 usable series, 90 calibration series and 90 holdout test series.
- Calibration gates: ECE ≤ 0.12, Brier ≤ 0.25, log loss ≤ 0.70, slope 0.5–1.5, absolute intercept ≤ 0.35, and complete match-history gate.
- No numeric probability is enabled unless every gate passes.
- Current prediction additionally requires exactly five confirmed player IDs per team and sufficient pre-series player history.

## Explicitly excluded

Bookmaker feeds, odds, market probabilities and market benchmarks are prohibited from collection, features, training, calibration and output. A model that has insufficient roster history remains `COLLECTING_PLAYER_HISTORY`; it does not turn a candidate into a BET signal.
