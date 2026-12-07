# Dota2ty — Team and Player Media Registry

## Purpose

This registry is separate from the model's tracked-team configuration. It stores visual identity data for the E-Rankings Top 10 snapshot and does not change match collection, model training, or bookmaker-source policy.

## Seeded ranking snapshot

The initial ten teams and their ranking points come from the E-Rankings Dota 2 Team World Ranking snapshot dated **2026-12-01**:

1. Team Yandex
2. PARIVISION
3. Team Spirit
4. Team Liquid
5. Aurora Gaming
6. Tundra Esports
7. BetBoom Team
8. Natus Vincere
9. Xtreme Gaming
10. Team Falcons

Source: https://www.e-rankings.com/dota-2/ranking/teams/

The ranking is a rolling 12-month tournament-results ranking and is not a forecast of current match strength. Refresh the snapshot and its date when the source publishes a new monthly edition. Do not silently overwrite the historical snapshot used for previously generated reports.

## Identity rules

- A team uses a stable internal `team_id`; `opendota_team_id` is a separate external identifier.
- A player uses a stable `player_id`, preferably `steam:<account_id>` or another verified provider ID. Never use a display nickname as the only durable key.
- Store nickname separately from the player's real first and last name.
- Do not infer a real name from a nickname, Steam persona name, or an unverified profile.
- Retain the source URL and verification timestamp for every verified identity and image.

## Player portrait acceptance

A portrait may be shown only when its `photo.verification_status` is `VERIFIED` and it has:
- an HTTPS image URL;
- an HTTPS source page and a non-empty source name;
- a timezone-aware ISO-8601 `verified_at_utc` timestamp;
- a URL fingerprint, and SHA-256/perceptual hash where the image bytes are available.

The renderer must call `player_photo_url(player)`. Pending, rejected, malformed, or source-less photos return `/assets/players/player-placeholder.svg`.

The renderer must use `player_photo_urls(payload)` for the whole catalog rather than resolve portraits independently. It validates the complete catalog and returns a `player_id -> photo URL` map; when a collision is found, the later colliding portrait is replaced with the placeholder.

The validator checks portrait collisions across the complete registry, not merely inside one team:
- canonical image URL (scheme/host normalized; tracking parameters removed);
- identical SHA-256 content hash;
- identical or near-identical perceptual hash (Hamming distance up to 4 bits for equal-length hexadecimal hashes).

A duplicate is a validation error. Do not resolve a collision by silently assigning the same portrait to both players. Re-check the identity, replace the wrong asset, or leave one/both players on the placeholder.

## Team logo and banner

Logos and banners have their own `logo` and `banner` objects. They must carry their own source and verification metadata before being displayed. A team banner must never be copied into a player portrait field.

## Current collection state

The initial JSON deliberately contains the ten ranked teams only. Player rosters, logos, banners, and portraits remain pending until collected and verified. Empty fields are intentional: no roster names or photographs have been fabricated to make the registry look complete.

## Validation

From the repository root:

```bash
python -m unittest dota2.tests.test_media_registry
```

The media registry validator is exposed as `dota2.media_registry.validate_media_registry(payload)`. It returns `valid`, `errors`, `warnings`, team/player counts, and verified portrait count.
