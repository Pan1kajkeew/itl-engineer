# DOTA2TY V12 feature registry

Registry scope: features present in the current map and series model code. Availability times are the intended pre-match cutoff; actual source completeness and historical validity are not implied by a feature name.

| Name | Type / source | Calculation and availability | Missing-value / leakage risk |
|---|---|---|---|
| `elo_diff_400` | Numeric; `historical_calibration.py` | Difference of walk-forward team ratings, scaled by 400; uses results no later than the prediction cutoff. | Teams with insufficient history are gated; future-state contamination is a high risk and is regression-tested. |
| `form_diff_20` | Numeric; `historical_calibration.py` | Difference in recent form, scaled by 20; derived from prior maps. | Requires valid prior outcomes; recent-window boundary and same-time ordering matter. |
| `activity_diff_90_log` | Numeric; `historical_calibration.py` | Difference in recent map activity using a 90-day log transform. | Missing activity is not a substitute for known strength; timestamp and cutoff validation required. |
| `history_coverage_diff` | Numeric; `series_model.py` | Difference in historical player-evidence coverage. | Provider coverage may be biased; must be measured only before series start. |
| `player_history_depth_diff` | Numeric; `series_model.py` | Difference in player-history depth. | Sparse player identity/history can bias the feature; future player rows must be excluded. |
| `gpm_diff_1000`, `xpm_diff_1000`, `kda_diff_10` | Numeric; player observations | Team-side differences in player GPM, XPM and KDA with fixed scaling. | Match-detail snapshots must predate the series; stale or missing players are a roster-quality concern. |
| `player_win_rate_diff` | Numeric; player observations | Player historical win-rate difference. | Must exclude the target series and later games. |
| `rank_tier_diff_80`, `exact_mmr_diff_10000`, `exact_mmr_coverage_diff` | Numeric; player rank/MMR history | Scaled rank/MMR difference and coverage difference. | Historical rank timestamp/provenance may be missing; never backfill with present-day rank. |
| `roster_continuity_diff`, `team_tenure_years_diff`, `observed_team_changes_diff` | Numeric; roster history | Differences in continuity, tenure and observed team changes. | Validity intervals and transfers/stand-ins must be established at prediction time. |
| `role_switches_90d_diff`, `role_coverage_diff`, `role_fit_diff` | Numeric; player/role history | Differences in recent role changes, role evidence coverage and team role fit. | Role inference may be uncertain; do not treat inferred roles as confirmed. |
| `teammate_synergy_diff`, `new_players_diff` | Numeric; roster history | Differences in teammate synergy and newly observed players. | Requires pre-series roster evidence; new roster identity is especially uncertain. |
| `direct_role_coverage_diff`, `inferred_role_coverage_diff` | Numeric; player/role history | Differences in direct versus inferred role coverage. | Preserve source distinction and uncertainty; prevent later role updates leaking backward. |
| `primary_role_gpm_diff`, `primary_role_xpm_diff`, `primary_role_kda_diff`, `primary_role_winrate_diff` | Numeric; role-conditioned player history | Differences in performance for primary roles. | Role assignment and all player summaries must be cutoff-safe. |
| `post_transfer_gpm_delta_diff`, `post_transfer_xpm_delta_diff`, `post_transfer_kda_delta_diff`, `post_transfer_win_rate_delta_diff`, `post_transfer_games_diff` | Numeric; post-transfer player history | Differences in post-transfer performance and games, measured before the target series. | Transfer validity date and minimum post-transfer sample are essential; risk is high when roster history is incomplete. |

Map feature schema is declared by `historical_calibration.FEATURE_NAMES`; series schema by `series_model.FEATURE_NAMES`. Both are versioned implicitly in code today; a persisted feature registry/model-schema version is not yet demonstrated. Map inference currently surfaces its three feature values; equivalent complete series/live explanation and a feature snapshot ID are NOT VERIFIED.
