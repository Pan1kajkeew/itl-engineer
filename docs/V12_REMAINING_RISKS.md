# DOTA2TY V12 remaining prediction risks

| Risk | Status | Required evidence / next action |
|---|---|---|
| Protected owner-described ~250K baseline not located in checkout | BLOCKED | Locate through authorized GitHub artifacts, verify checksum/schema/lineage; do not overwrite. |
| Current historical rerun accepts one fewer row than the saved report | OPEN | Identify the exact excluded row and cause before claiming reproducibility. |
| Historical dataset quality is only partially audited | OPEN | Reconcile source provenance, player/team identities, rosters, patch/tournament metadata and missingness. |
| Series model production caller and current artifact quality | NOT VERIFIED | Trace actual inference caller, validate real five-player roster evidence and independent temporal holdout. |
| Live ML model and snapshot dataset | NOT IMPLEMENTED / GATED | Collect genuine timestamped snapshots; split by match, not rows/frames; calibrate by game phase only if data supports it. |
| Betting market odds, EV and risk controls | NOT VERIFIED | Establish permitted source, freshness, margin, uncertainty and fail-closed controls before enabling signals. |
| Append-only outcome ledger and score reconciliation | PARTIAL | Preserve each prediction and reconcile outcomes without overwriting events. |
| Telegram prediction E2E | NOT VERIFIED | Test rendered payload and duplicate behavior with mocked transport; no real messages in offline checks. |
| Model registry and lifecycle | NOT VERIFIED | Persist dataset fingerprint, feature schema, code/model checksums, validation report and approval status. |
| Exact-head GitHub Actions CI | BLOCKED | Prior run `49146280085` ended `action_required` with no test jobs; require an authorized successful run before CI PASS. |

Scope remains GitHub-only. No production data was changed and no VDS or deployment access is permitted.
