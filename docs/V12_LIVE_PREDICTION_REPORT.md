# DOTA2TY V12 live prediction status

**Result: NOT IMPLEMENTED as a calibrated live-state probability model.**

`collector.py` explicitly reports `live_probability_model_status=NOT_CALIBRATED`. `live_engine.py` is a rule-based candidate screen; it forces `decision=WAIT`, `bet_allowed=false`, and no recommended team. The map baseline available for a confirmed fresh game is prematch team-form context only, with live-state inputs disabled.

No verified time-stamped training snapshots, match-grouped temporal holdout, early/mid/late model evaluation, live probability calibration, uncertainty estimate or prediction-to-result scoring was found. Do not generate or report synthetic live probabilities. Continue candidate-only monitoring until real source data and whole-match leakage-safe validation exist.
