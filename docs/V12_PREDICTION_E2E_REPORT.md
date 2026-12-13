# DOTA2TY V12 prediction E2E status

**Status: NOT VERIFIED.** The repository has unit and component integration tests, but no evidence was established for a complete real-data path that:

1. ingests a source-backed scheduled/live record;
2. snapshots cutoff-safe features and model identity;
3. emits a calibrated map/series/live prediction;
4. applies an independently validated BET/NO BET decision;
5. persists an immutable prediction event;
6. delivers the corresponding Telegram message; and
7. resolves the match and scores that exact event.

The historical map artifact supports offline model evaluation only. No production provider, Telegram delivery, deployment or VDS access was used. E2E should first be implemented as deterministic offline tests with mocked provider and messaging boundaries, without fabricated live state or real sends.
