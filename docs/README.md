# Dota2ty repository guide

This page is the navigation map for the current single-repository implementation. The root [README](../README.md) is the project entry point; this guide maps responsibilities to code without changing runtime behavior.

## Canonical project documents

| Document | Purpose |
|---|---|
| [Dota2ty operations guide](../dota2/README.md) | Runtime behavior, data providers, Telegram commands, workflows and operational limits |
| [Project baseline](../dota2/PROJECT_BASELINE.md) | Owner-selected Top-10, protected ~250K baseline, verified Actions dataset accounting and lineage gaps |
| [Series model](../dota2/SERIES_MODEL.md) | BO3/BO5 training-unit definition, player history, roster evidence and release gates |
| [Analysis prompt](../dota2/ANALYSIS_PROMPT.md) | Instructions and output requirements for external analysis |
| [Media registry](../dota2/MEDIA_REGISTRY.md) | Sourced team/player media references |
| [V12 prediction audit](V12_PREDICTION_ARCHITECTURE_AUDIT.md) | Verified map/series/live/decision pipeline status and next actions |
| [V12 dataset quality](V12_DATASET_QUALITY_REPORT.md) | Historical artifact provenance, checks and unresolved count discrepancy |
| [V12 acceptance](V12_ACCEPTANCE_REPORT.md) | Current prediction-intelligence evidence and acceptance blockers |

## Source-code map

| Responsibility | Main files |
|---|---|
| Collection and normalization | `dota2/collector.py`, `dota2/fixtures.py`, `dota2/schedule.py` |
| External data providers | `dota2/providers/http.py`, `opendota.py`, `pandascore.py` |
| Team/player identity | `dota2/identity.py`, `dota2/team_universe.py`, `dota2/reconcile.py` |
| Roster evidence and quality | `dota2/roster_quality.py`, `dota2/quality.py` |
| Historical map history and calibration | `dota2/historical_calibration.py` |
| Series winner research | `dota2/series_model.py` and [SERIES_MODEL.md](../dota2/SERIES_MODEL.md) |
| Map forecasting and decisions | `dota2/map_forecast.py`, `dota2/analysis.py`, `dota2/decision_engine.py`, `dota2/forecast_audit.py` |
| Live monitoring | `dota2/live.py`, `dota2/live_engine.py`, `dota2/live_worker.py` |
| State and checkpoints | `dota2/store.py`, `dota2/checkpoints.py` |
| Telegram and report bridge | `dota2/telegram_bot.py`, `dota2/bridge_delivery.py`, `dota2/export.py` |
| GitHub runner orchestration | `dota2/github_runner.py` |
| Runtime team aliases and monitoring config | `dota2/config/teams.json`, `monitor.json`, `media_registry.json` |
| Regression tests | `dota2/tests/` |

## Repository layout

```text
.
├── .github/workflows/       # CI, collector, history backfill, report delivery
├── docs/                    # Repository navigation and engineering notes
├── dota2/
│   ├── config/              # Runtime configuration and media registry
│   ├── providers/           # OpenDota / PandaScore / HTTP adapters
│   ├── tests/               # Unit and regression tests
│   └── output/              # Runtime output location (generated files ignored)
├── deploy/systemd/          # systemd service unit
├── scripts/                 # VPS/systemd launch helpers
├── Dockerfile.dota2         # Dota2ty container
├── docker-compose.yml       # Local/container deployment
├── render.yaml              # Render worker deployment
└── requirements-dota2.txt   # Python runtime dependencies
```

The repository still contains a small number of historical root-level compatibility or placeholder files. They are intentionally not listed as active Dota2ty components. Files subject to the project’s age-preservation rule are left untouched rather than being moved or deleted during documentation cleanup.

## CI and local verification

The canonical local checks are:

```bash
python -m pip install -r requirements-dota2.txt
python -m compileall -q dota2
python -m unittest discover -s dota2/tests -v
docker build -f Dockerfile.dota2 -t dota2ty-intelligence .
```

GitHub Actions runs the same compile/test/container checks through `.github/workflows/dota2-ci.yml`. Historical backfill is a separate, longer-running workflow and should not be confused with the five-minute collector.

## Cohort and artifact rules

There are several distinct team universes. Never silently merge them:

1. Owner-selected Top-10 from the seed workbook.
2. Eight static runtime alias groups in `dota2/config/teams.json`.
3. Dynamic OpenDota operational Top-150 directory.
4. Automatically selected historical Top-10 from the verified Actions backfill.

The verified map-calibration artifact is not evidence that the separate owner-confirmed ~250K baseline was loaded. Preserve its dataset, model weights, feature schema and provenance until that protected baseline is located and checksummed. See [PROJECT_BASELINE.md](../dota2/PROJECT_BASELINE.md).

## Safety and change policy

- Do not use bookmaker data in collection, features, calibration or reporting.
- Do not infer missing MMR, player identity, role, series ID or timestamps.
- Do not delete or rewrite historical datasets and model artifacts before verifying their source, hashes and lineage.
- Files last modified more than two months before the task date remain untouched under the preservation rule.
