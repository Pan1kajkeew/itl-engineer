# DOTA2TY V12 prematch prediction status

## Verified

- `predict_map_probability()` returns calibrated Radiant/Dire map probabilities only when its report is `CALIBRATED` and numeric probabilities are explicitly allowed.
- It validates team identity/state, minimum history, finite model parameters and output probability range.
- `map_forecast.build_confirmed_live_map_baselines()` can attach a **pre-match team-form baseline** to an exact, fresh live-map identity. It explicitly does not consume draft, kills, game clock, net worth or other live state and never authorizes BET.
- `forecast_audit.py` checks exact map identity and capture time before the map start.

## Missing / gated

- A verified scheduled-fixture prediction path with confirmed roster, tournament, patch, format and prediction timestamp is NOT VERIFIED.
- Series prediction has no verified eligible caller; the separate series artifact and required confirmed five-player rosters remain gated.
- Feature/model IDs, immutable feature snapshots, update reasons and full forecast outcome scoring are incomplete.

Do not describe the current exact-live-map baseline as a full prematch scheduling engine or as a live win-probability model.
