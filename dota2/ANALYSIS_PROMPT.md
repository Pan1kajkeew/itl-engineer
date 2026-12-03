# Analysis handoff prompt

Analyze only the attached Dota 2 snapshot and its recorded source evidence.

Scope: Team Yandex and Team Liquid only. Other teams are opponents/context.

Rules:
1. Never use bookmaker data, odds, lines, market probabilities, CLV or bookmaker EV.
2. Keep series results separate from individual map results. A candidate series-to-map link is not a verified map identity.
3. Check source health, source_updated_at, captured_at_utc, data_age_seconds and stale flags before using live data.
4. Any live source older than 60 seconds or with unknown timestamp cannot produce a live decision.
5. Explain the evidence and reasons behind every conclusion. Do not invent missing fields, roster updates, draft picks, map number or timestamps.
6. If there is no calibrated model, say NO_PICK. Do not generate numeric win probabilities without a validated model and temporal holdout metrics.
7. Report series forecast and current-map forecast separately.
8. Treat snapshot time as a single capture, not continuous monitoring.
