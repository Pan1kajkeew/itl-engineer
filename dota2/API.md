# Dota2ty API v1

The Dota2ty API is a separate, read-only Python process. It reads the canonical latest snapshot from the existing SQLite `Store` and falls back to `OUTPUT_DIR/latest.json`. It does not import the ITL Engineer root UI, start a second collector, or recompute prediction/business logic.

## Run locally

From the repository root:

```bash
DOTA2_API_HOST=127.0.0.1 DOTA2_API_PORT=8765 python -m dota2.api
```

The default bind is loopback-only at `127.0.0.1:8765`. For a network bind, configure a bearer token first:

```bash
export DOTA2_API_HOST=0.0.0.0
export DOTA2_API_PORT=8765
export DOTA2_API_TOKEN='use-a-secret-from-your-deployment-secret-store'
python -m dota2.api
```

The process refuses a non-loopback bind when `DOTA2_API_TOKEN` is missing. Do not store the token in Git or include it in a URL/query string. The API is read-only and accepts GET/OPTIONS only.

For a separate API process to serve the current data, its `DATA_DIR` and `OUTPUT_DIR` must point to the same storage view used by the collector. The supplied Render persistent disk is currently attached to the worker service; it cannot be assumed to be simultaneously mounted by a separately deployed Render service. A remote API deployment therefore needs an explicitly shared/network storage design or a secure snapshot transport. Do not deploy a second API container with an empty private disk and treat it as connected to the collector.

## Authentication and browser access

- When `DOTA2_API_TOKEN` is configured, versioned data routes and `/openapi.json` require `Authorization: Bearer <token>`.
- `/healthz` and `/readyz` are unauthenticated probes; they expose only service/snapshot availability metadata.
- Browser CORS is disabled unless `DOTA2_API_CORS_ORIGINS` contains an explicit comma-separated allowlist. Avoid `*` in production.
- No write or mutation endpoints are provided.

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /healthz` | Process/store liveness |
| `GET /readyz` | Readiness; requires a latest snapshot |
| `GET /openapi.json` | OpenAPI 3.1 specification |
| `GET /v1/snapshot` | Complete latest canonical snapshot |
| `GET /v1/freshness` | Snapshot, per-source and scheduler freshness diagnostics |
| `GET /v1/teams` | Runtime tracked cohort, dynamic OpenDota directory and historical Top-10 diagnostics |
| `GET /v1/players` | Observed player details from successful match-detail records |
| `GET /v1/rosters` | Roster evidence present in the snapshot; explicit coverage status when absent |
| `GET /v1/series` | Series fixtures; optional `team`, `limit`, `offset` query parameters |
| `GET /v1/series/{series_id}` | Fixture by exact fixture ID |
| `GET /v1/matches` | Completed map records; optional `team`, `limit`, `offset` |
| `GET /v1/matches/{match_id}` | Map by exact OpenDota match ID |
| `GET /v1/live` | Current normalized live observations |
| `GET /v1/forecast` | Model statuses and eligible calibrated map pre-match baselines |
| `GET /v1/decision` | Categorical decision and reason fields |
| `GET /v1/quality` | Data-quality counts, source health, team universe and roster coverage |

List endpoints use `limit` (default 50, maximum 200) and `offset` (default 0). Invalid values return HTTP 400.

## Response contract

Every versioned data endpoint uses an envelope:

```json
{
  "api_version": "v1",
  "schema_version": 1,
  "data": {},
  "meta": {
    "snapshot_schema_version": 3,
    "snapshot_id": "exact-snapshot-id",
    "captured_at_utc": "timestamp from the canonical snapshot",
    "generated_at_utc": "response generation time"
  }
}
```

The API preserves existing snapshot identifiers, team IDs, fixture IDs, OpenDota match IDs, provenance and quality statuses. It does not create IDs for players whose account ID is missing. Such player rows are marked `MATCH_LOCAL_ONLY`.

Cohorts remain separate:
- `tracked`: runtime/owner-tracked team aliases.
- `directory`: dynamic OpenDota team directory.
- `historical_top10`: historical calibration diagnostics, not ten individual models.

The roster endpoint does not infer a historical five-player lineup from the current roster. If no roster records exist in the snapshot it returns `coverage_status=NOT_AVAILABLE_IN_CURRENT_SNAPSHOT`.

## Freshness and model safeguards

- Snapshot freshness defaults to a 600-second threshold (`DOTA2_SNAPSHOT_STALE_SECONDS`).
- OpenDota live freshness uses a 60-second threshold; sources without a usable observation timestamp are `UNKNOWN`, even when the provider request status is `OK`.
- Scheduler health is recalculated at each API request through the shared `fetch_authoritative_scheduler_health` helper used by Telegram `/status`. It queries the GitHub Actions workflow-runs API for completed successful `event=schedule` runs, applies the same 300-second cadence / 900-second stale threshold, and recomputes age against the request time. The frozen `status` from the snapshot is retained as `snapshot_recorded_status` for diagnostics. If GitHub cannot be queried or its response is invalid, current status is `UNKNOWN`, never a stale snapshot's old `FRESH`.
- Map pre-match probabilities are returned only when the map model is `CALIBRATED`, numeric probabilities are explicitly allowed and the individual forecast row is also marked `CALIBRATED`.
- Map pre-match baseline is explicitly labeled `PREMATCH_MAP_BASELINE_ONLY`; it is not a series forecast or in-game live probability.
- Series numeric probability is withheld from this API response; the series status, sample counts and blockers remain visible.
- Live numeric probability is always `null` while the live model is not separately calibrated.
- `WAIT`, `NOT_CALIBRATED`, `STALE` and `UNKNOWN` are first-class results, not errors to hide.
- Bookmaker sources, odds and market-derived values are not accepted as inputs or returned as benchmarks.

## Health semantics

- `/healthz` answers whether the process can read the Store.
- `/readyz` answers whether a latest snapshot is available.
- `/v1/freshness` evaluates whether that snapshot and its sources are current.
- A healthy API process does not imply fresh game data, a healthy Telegram poller, a calibrated model or a deployed Render service.
