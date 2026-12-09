# Dota2ty — Dota 2 Analytics

Dota2ty is the Dota 2 analytics system maintained in this repository. This repository remains the single working source of truth; no separate repository is being created.

The system covers professional-match ingestion, team and player identity, historical form, pre-match map analysis, live evidence collection, series-history research, quality gates, SQLite runtime state, and Telegram delivery.

## Start here

| Need | Document |
|---|---|
| System overview, commands, integrations and operations | [Dota2ty operations guide](dota2/README.md) |
| Owner-selected Top-10, protected ~250K baseline and verified Actions run | [Project baseline and data lineage](dota2/PROJECT_BASELINE.md) |
| Series-level model, roster history and release gates | [Series model](dota2/SERIES_MODEL.md) |
| Analysis instructions | [Analysis prompt](dota2/ANALYSIS_PROMPT.md) |
| Team/player media sources | [Media registry](dota2/MEDIA_REGISTRY.md) |
| Repository structure and code map | [Repository guide](docs/README.md) |

## Scope and model boundaries

- **Owner-selected Top-10:** the ten teams and supplied IDs in the uploaded seed workbook are recorded in [PROJECT_BASELINE.md](dota2/PROJECT_BASELINE.md). Preserve source ranks and IDs until identity reconciliation is complete.
- **Runtime static team aliases:** `dota2/config/teams.json` currently contains eight configured team groups. This is not the owner-selected Top-10.
- **Dynamic operational directory:** the collector can refresh the OpenDota active Top-150 directory. This is not the same as either Top-10 cohort.
- **Historical calibration cohort:** the verified 7 December 2026 Actions run selected its own automatically ranked Top-10 from the professional-match history. It differs from the owner-selected cohort.

The owner-confirmed pre-trained baseline of approximately **250,000 pre-match observations** is a protected asset. Its original dataset/model files and lineage have not yet been identified in this repository. Do not overwrite, delete, retrain over, or substitute another artifact for it without first recording its location, hashes, feature schema, target definition and split boundaries.

The separate verified Actions run reported 253,599 raw OpenDota rows, 230,155 unique map records and 201,165 accepted modelling observations. Its fitted model is one pooled **single-map** baseline, not ten independent team models and not a BO3/BO5 series model. These counts do not redefine the owner-confirmed ~250K baseline. See [the full baseline record](dota2/PROJECT_BASELINE.md).

## Architecture at a glance

| Layer | Location |
|---|---|
| Main Python package | `dota2/` |
| Provider adapters | `dota2/providers/` |
| Team/player identity and roster quality | `dota2/identity.py`, `team_universe.py`, `reconcile.py`, `roster_quality.py` |
| Historical data and calibration | `dota2/collector.py`, `historical_calibration.py`, `series_model.py` |
| Map, series and decision logic | `dota2/map_forecast.py`, `analysis.py`, `decision_engine.py`, `forecast_audit.py` |
| Live monitoring | `dota2/live.py`, `live_engine.py`, `live_worker.py` |
| Persistence and delivery | `dota2/store.py`, `checkpoints.py`, `telegram_bot.py`, `bridge_delivery.py` |
| Automated checks and schedules | `.github/workflows/` |
| Runtime configuration and deployment | `dota2/config/`, `.env.example`, `Dockerfile.dota2`, `docker-compose.yml`, `site/`, `deploy/`, `scripts/` |

A more detailed code and documentation map is in [docs/README.md](docs/README.md).

## Local checks

Python 3.12 is the supported runtime for CI.

```bash
python -m pip install -r requirements-dota2.txt
python -m compileall -q dota2
python -m unittest discover -s dota2/tests -v
docker build -f Dockerfile.dota2 -t dota2ty-intelligence .
```

## GitHub Actions

- `dota2-ci.yml` — compile, unit tests and container build.
- `dota2-five-minute.yml` — collector and evidence delivery workflow.
- `dota2-historical-backfill.yml` — long-running historical pagination and calibration.
- `chatgpt-bridge-delivery.yml` — approved report delivery.

Do not confuse the five-minute collector with a five-minute GPT analysis loop. See the [operations guide](dota2/README.md) for workflow behavior and Telegram commands.

## Data integrity and security

- Keep pre-match, map-level, series-level and live-state targets separate.
- Prevent target leakage: only features available before the prediction cutoff may enter a pre-match row.
- Preserve canonical IDs, roster validity intervals, player transfers/stand-ins, MMR/rank snapshots, patch metadata, timestamps and source provenance.
- Keep raw rows, deduplicated maps, accepted observations and train/calibration/holdout counts separate.
- Bookmaker odds, lines, market probabilities and bookmaker benchmarks are prohibited from collection, features, training, calibration and reporting.
- Store secrets only in environment variables or host-side `.env`. Never commit bot tokens, API keys, Telegram chat IDs or private user data.
- Runtime databases, generated output, caches and historical artifacts must be retained according to the data-preservation policy; do not casually add them to Git or delete them.

## Deployment

Production uses GitHub Actions for collection, a versioned static JSON API on the public bridge branch, and GitHub Pages for the dashboard. No Render service or paid hosting is required. See [the free architecture and API contract](dota2/README.md#бесплатная-архитектура-api-и-dashboard).
