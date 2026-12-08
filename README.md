# Dota2ty — Dota 2 Analytics System

This repository contains the Dota2ty analytics pipeline: historical match ingestion, team/player identity resolution, pre-match and map-level analysis, live monitoring, data-quality gates, SQLite runtime state, and Telegram delivery.

## System boundaries

- Core implementation: dota2/.
- Data providers: OpenDota for professional matches, live feed and match details; PandaScore for fixtures and series status.
- Automation: GitHub Actions collector, historical backfill/calibration workflow, and CI.
- Runtime: SQLite state, persistent worker deployment, and Telegram Bot API.
- Betting-market data is prohibited: no bookmaker odds, market probabilities, or bookmaker benchmarks are permitted in collection, features, training, calibration, or reports.

## Team cohort and training assets

The owner-selected Top-10 cohort is recorded in dota2/PROJECT_BASELINE.md. The current verified Actions calibration artifact used a different, automatically ranked Top-10 cohort, so the two must not be conflated.

The project owner has also confirmed a protected pre-trained baseline of approximately **250,000 pre-match observations**. Do not overwrite or discard it. The verified 7 December 2026 historical calibration run reports 253,599 raw OpenDota rows, 230,155 unique map records and 201,165 accepted modelling observations; these counts describe that run and are not interchangeable with the owner-described baseline. Exact cohort, dataset, and model lineage are documented in dota2/PROJECT_BASELINE.md.

## Engineering checks

```bash
python -m pip install -r requirements-dota2.txt
python -m compileall -q dota2
python -m unittest discover -s dota2/tests -v
docker build -f Dockerfile.dota2 -t dota2ty-intelligence .
```

Deployment configuration is maintained in render.yaml, docker-compose.yml, and deploy/systemd/. Store runtime credentials only in environment variables or the host-side .env; never commit tokens, chat IDs, or private user data.
