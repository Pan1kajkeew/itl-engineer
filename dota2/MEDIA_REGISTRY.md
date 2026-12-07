# Dota2ty — Team and Player Media Registry

## Ranking snapshot

The catalog stores the E-Rankings Dota 2 team ranking snapshot dated **2026-12-01**. Its points use a rolling 12-month tournament-results window. It is not a real-time team-strength rating and does not guarantee that each organization still has an active Dota 2 division.

The ten entries in this snapshot are Team Yandex, PARIVISION, Team Spirit, Team Liquid, Aurora Gaming, Tundra Esports, BetBoom Team, Natus Vincere, Xtreme Gaming and Team Falcons.

Ranking source: https://www.e-rankings.com/dota-2/ranking/teams/

## Roster status handling

The media catalog is separate from the model's tracked-team configuration. It does not change match collection, model training, or bookmaker-source policy.

- `ACTIVE` — roster used in the latest available DreamLeague Season 30 / team roster records checked for this catalog.
- `PAUSED` — BetBoom Team's Dota 2 division was placed on hiatus on 2026-11-02. Its five listed players are marked inactive.
- `EXITED_DOTA` — Tundra Esports left the Dota 2 scene on 2026-06-01; its former five-player lineup moved to 1w Team. Team Falcons left the Dota 2 scene on 2026-09-06.
- Tundra and Falcons are retained because they appear in this historical ranking snapshot. They are not represented as active competitive teams.
- Falcons' former five-player roster links skiter, Malr1ne and ATF to the same player IDs used in Aurora Gaming, Team Liquid and Team Yandex. These people are not duplicated as separate identity records.
- `players` stores the team roster rows; `legacy_players` stores retired, transferred or former-roster-only profiles; `former_roster_player_ids` references shared player identities without creating duplicate player IDs.

Status sources:
- Tundra: https://dotesports.com/dota-2/news/tundra-esports-exits-dota-2
- Falcons: https://dotesports.com/dota-2/news/team-falcons-dota-2-exit
- BetBoom: https://www.gosugamers.net/dota2/news/79467-betboom-team-puts-its-dota-2-division-on-hiatus

## Identity rules

- A team uses a stable internal `team_id`; any provider team ID is a separate external identifier.
- A player uses a stable internal `player_id`; nickname is a display identity, not the database key.
- Store the game nickname separately from the player's real first and last names.
- Names, positions and memberships carry source/profile links. Do not infer identity from a nickname or from an unrelated image.
- A player transferred between teams keeps one `player_id`; historical team membership points to that ID.

## Photo acceptance and duplicate protection

A portrait is displayable only when `photo.verification_status` is `VERIFIED` and it includes:
- an HTTPS image URL;
- an HTTPS source page and a non-empty source name;
- a timezone-aware ISO-8601 `verified_at_utc` timestamp.

Every photo must remain attached to its own `player_id`. Do not reuse a shared team image as a player's portrait.

The validator checks portrait collisions across all current and legacy roster records:
- canonical image URL (scheme/host normalized and tracking parameters removed);
- identical SHA-256 content hash, when the image bytes are available;
- identical or near-identical perceptual hash (Hamming distance up to 4 bits for equal-length hexadecimal hashes), when a perceptual hash is supplied.

A duplicate is a validation error. Do not silently assign the same portrait to two players. The renderer must use `player_photo_urls(payload)` for the active roster so that later colliding portraits are replaced with a placeholder.

Pending, rejected, malformed, or source-less photos return `/assets/players/player-placeholder.svg`. Missing photos are intentional when a reliable portrait has not been confirmed.

## Logos and banners

Team logos and banners have their own source metadata. The catalog currently has ten sourced logos and one sourced official banner; other team banners remain pending. A legacy roster photo or a logo must never be treated as a current team banner.

## Current collection status

As of 2026-12-08:
- 10 team ranking entries;
- 47 unique player records, including legacy roster records;
- 34 player portraits with a recorded individual source;
- 13 player records use the placeholder because no reliable image was confirmed;
- 10 team logos;
- 1 official banner.

The counts describe the registry data; they do not mean that every asset has been visually audited at the byte level. The current duplicate check can detect URL collisions and can use SHA-256/perceptual hashes when those fingerprints are available. Hashes have not been fabricated for images that were not downloaded.

## Validation

From the repository root:

```bash
python -m unittest dota2.tests.test_media_registry
```

The validator is exposed as `dota2.media_registry.validate_media_registry(payload)`. It returns `valid`, `errors`, `warnings`, team/player counts and the number of verified portraits.
