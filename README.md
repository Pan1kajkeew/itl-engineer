# Dota2ty — Dota 2 Analytics System

This repository contains the Dota2ty analytics pipeline: historical match ingestion, team/player identity resolution, pre-match and map-level analysis, live monitoring, data-quality gates, SQLite runtime state, and Telegram delivery.

## System boundaries

- Core implementation: `dota2/`.
- Data providers: OpenDota for professional matches, live feed and match details; PandaScore for fixtures and series status.
- Automation: GitHub Actions collector, historical backfill/calibration workflow, and CI.
- Runtime: SQLite state, persistent worker deployment, and Telegram Bot API.
- Betting-market data is prohibited: no bookmaker odds, market probabilities, or bookmaker benchmarks are permitted in collection, features, training, calibration, or reports.

## Historical model and training baseline

The project owner has confirmed an existing pre-trained baseline built from **250,000 pre-match observations**. Treat its raw dataset, model weights, feature schema, temporal split, roster snapshots, patch metadata, and provenance as protected project assets. Do not overwrite or discard them during repository cleanup or migration.

The current Git tree does not yet expose a verifiable manifest or tracked file for the 250,000-observation dataset. Its storage location and checksum must be reconciled with the owner-provided baseline before any model replacement. The Top-10 calibration artifact produced by GitHub Actions on 7 December 2026 is preserved separately; it must not be assumed to be identical to the 250,000-row pre-trained baseline until lineage is confirmed. See `dota2/PROJECT_BASELINE.md`.

## Engineering checks

```bash
python -m pip install -r requirements-dota2.txt
python -m compileall -q dota2
python -m unittest discover -s dota2/tests -v
docker build -f Dockerfile.dota2 -t dota2ty-intelligence .
```

Deployment configuration is maintained in `render.yaml`, `docker-compose.yml`, and `deploy/systemd/`. Store runtime credentials only in environment variables or the host-side `.env`; never commit tokens, chat IDs, or private user data.
