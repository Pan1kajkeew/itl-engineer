# DOTA2TY V12 dataset quality report

Audit date: 2026-12-13. This report covers one GitHub Actions historical calibration artifact, not every dataset described by the project owner.

## Artifact provenance

| Field | Verified value |
|---|---|
| Workflow run | `48403978178` |
| Artifact ID | `16338389715` |
| Producing source SHA | `60ebba7dfe860325dabe4cefe5e9416a5bb7b649` |
| File | `historical/top10_map_history.json.gz` |
| SHA-256 | `6a0dfd750e1c25aedc63c839ad8dd6b6384eeb3c63500849c6c6156694d81228` |
| Rows / unique match IDs | 230,180 / 230,180 |
| Time span | 2012-06-05 through 2026-12-09 |
| Current-code accepted examples | 201,181 |
| Current temporal split | 140,794 train / 30,198 calibration / 30,189 test |

The source report recorded 201,182 accepted examples (140,795 train / 30,198 calibration / 30,189 test). The current rerun differs by one row in the training partition. The cause has not been isolated, so exact reproducibility is NOT VERIFIED.

## Checks and boundaries

- Unique match IDs and the compressed file fingerprint were verified.
- Chronological splitting keeps equal timestamps together; future-after-cutoff state and duplicate identity regressions are covered by tests.
- Current code reports history complete for the artifact and passed its configured map-model quality gates.
- This artifact's automatically selected Top-10 is not interchangeable with the owner's cohort or the owner-confirmed ~250K baseline.
- Full raw-source provenance, roster validity, player IDs, patch/tournament distributions, provider conflicts, and all missing-field rates were not independently revalidated in this task.
- No SQLite, JSON/GZIP, CSV, Parquet inventory of production data was performed. The downloaded artifact was temporary under `/tmp`; it was not copied into the repository.

## Decision

**Historical artifact quality: PARTIAL / scoped.** The artifact is sufficient to reproduce the reported map-model evaluation with one unresolved accepted-row discrepancy. It does not satisfy a complete lineage or production-dataset audit. The protected owner baseline must remain untouched until located, checksummed and independently reconciled.
