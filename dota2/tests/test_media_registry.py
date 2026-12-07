import json
import unittest
from pathlib import Path

from dota2.media_registry import (
    PLAYER_PLACEHOLDER,
    player_photo_url,
    player_photo_urls,
    validate_media_registry,
)


def verified_photo(url, sha, phash):
    return {
        "url": url,
        "source_url": "https://liquipedia.net/dota2/Example",
        "source_name": "Liquipedia",
        "verified_at_utc": "2026-12-08T00:00:00Z",
        "verification_status": "VERIFIED",
        "sha256": sha,
        "perceptual_hash": phash,
    }


def player(player_id, nickname, photo):
    return {
        "player_id": player_id,
        "nickname": nickname,
        "real_name": {"first_name": "First", "last_name": "Last"},
        "photo": photo,
    }


def team(team_id, name, players):
    return {
        "team_id": team_id,
        "name": name,
        "logo": None,
        "banner": None,
        "players": players,
    }


class MediaRegistryTests(unittest.TestCase):
    def test_distinct_verified_player_photos_pass(self):
        payload = {
            "teams": [
                team("team-a", "Team A", [
                    player("steam:100", "player_a", verified_photo(
                        "https://cdn.example/a.jpg", "a" * 64, "a1b2c3"
                    )),
                    player("steam:200", "player_b", verified_photo(
                        "https://cdn.example/b.jpg", "b" * 64, "d4e5f6"
                    )),
                ])
            ]
        }

        result = validate_media_registry(payload)

        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["player_count"], 2)
        self.assertEqual(result["verified_player_photo_count"], 2)

    def test_same_photo_url_with_tracking_query_is_rejected(self):
        first = verified_photo("https://cdn.example/player.jpg?utm_source=one", "a" * 64, "a1b2")
        second = verified_photo("https://CDN.example/player.jpg?utm_source=two", "b" * 64, "b3c4")
        payload = {"teams": [team("team-a", "Team A", [
            player("steam:100", "player_a", first),
            player("steam:200", "player_b", second),
        ])]}

        result = validate_media_registry(payload)

        self.assertFalse(result["valid"])
        self.assertIn("DUPLICATE_PLAYER_PHOTO", {item["code"] for item in result["errors"]})

    def test_same_binary_hash_is_rejected_even_with_different_urls(self):
        first = verified_photo("https://cdn.example/one.jpg", "c" * 64, "111aaa")
        second = verified_photo("https://cdn.example/two.jpg", "c" * 64, "222bbb")
        payload = {"teams": [team("team-a", "Team A", [
            player("steam:100", "player_a", first),
            player("steam:200", "player_b", second),
        ])]}

        result = validate_media_registry(payload)

        duplicates = [item for item in result["errors"] if item["code"] == "DUPLICATE_PLAYER_PHOTO"]
        self.assertTrue(duplicates)

    def test_same_perceptual_hash_is_rejected_across_teams(self):
        first = verified_photo("https://cdn.example/one.jpg", "a" * 64, "same-image-hash")
        second = verified_photo("https://cdn.example/two.jpg", "b" * 64, "same-image-hash")
        payload = {"teams": [
            team("team-a", "Team A", [player("steam:100", "player_a", first)]),
            team("team-b", "Team B", [player("steam:200", "player_b", second)]),
        ]}

        result = validate_media_registry(payload)

        self.assertIn("DUPLICATE_PLAYER_PHOTO", {item["code"] for item in result["errors"]})

    def test_unverified_photo_always_uses_placeholder(self):
        item = player("steam:100", "player_a", {
            "url": "https://cdn.example/unverified.jpg",
            "verification_status": "PENDING",
        })

        self.assertEqual(player_photo_url(item), PLAYER_PLACEHOLDER)
        result = validate_media_registry({"teams": [team("team-a", "Team A", [item])]})
        self.assertTrue(result["valid"], result["errors"])
        self.assertIn("PLAYER_PHOTO_NOT_VERIFIED", {warning["code"] for warning in result["warnings"]})

    def test_verified_photo_requires_source_and_timestamp(self):
        photo = {
            "url": "https://cdn.example/player.jpg",
            "verification_status": "VERIFIED",
            "sha256": "a" * 64,
        }
        payload = {"teams": [team("team-a", "Team A", [player("steam:100", "player_a", photo)])]}

        result = validate_media_registry(payload)

        error_codes = {item["code"] for item in result["errors"]}
        self.assertIn("MISSING_PHOTO_SOURCE", error_codes)
        self.assertIn("INVALID_PHOTO_VERIFIED_AT", error_codes)


    def test_near_identical_perceptual_hash_is_rejected(self):
        first = verified_photo("https://cdn.example/one.jpg", "a" * 64, "0000000000000000")
        second = verified_photo("https://cdn.example/two.jpg", "b" * 64, "000000000000000f")
        payload = {"teams": [team("team-a", "Team A", [
            player("steam:100", "player_a", first),
            player("steam:200", "player_b", second),
        ])]}

        result = validate_media_registry(payload)

        self.assertIn("DUPLICATE_PLAYER_PHOTO", {item["code"] for item in result["errors"]})

    def test_verified_flag_without_source_is_not_displayable(self):
        item = player("steam:100", "player_a", {
            "url": "https://cdn.example/player.jpg",
            "verification_status": "VERIFIED",
        })

        self.assertEqual(player_photo_url(item), PLAYER_PLACEHOLDER)


    def test_duplicate_photo_is_placeholder_for_later_player_in_render_map(self):
        first = verified_photo("https://cdn.example/shared.jpg", "a" * 64, "aaaaaaaa")
        second = verified_photo("https://cdn.example/shared.jpg?utm_source=duplicate", "b" * 64, "bbbbbbbb")
        payload = {"teams": [team("team-a", "Team A", [
            player("steam:100", "player_a", first),
            player("steam:200", "player_b", second),
        ])]}

        rendered = player_photo_urls(payload)

        self.assertEqual(rendered["steam:100"], "https://cdn.example/shared.jpg")
        self.assertEqual(rendered["steam:200"], PLAYER_PLACEHOLDER)


    def test_duplicate_photo_between_current_and_legacy_rosters_is_rejected(self):
        current = verified_photo("https://cdn.example/current.jpg", "a" * 64, "11112222")
        legacy = verified_photo("https://cdn.example/legacy.jpg", "b" * 64, "33334444")
        # Same binary content, different URLs, different roster collections.
        legacy["sha256"] = current["sha256"]
        payload = {"teams": [
            team("team-a", "Team A", [player("steam:100", "current_player", current)]),
            {
                **team("team-b", "Team B", []),
                "legacy_players": [player("steam:200", "legacy_player", legacy)],
            },
        ]}

        result = validate_media_registry(payload)

        self.assertIn("DUPLICATE_PLAYER_PHOTO", {item["code"] for item in result["errors"]})
        self.assertEqual(result["player_count"], 2)


    def test_seeded_top10_registry_has_unique_player_ids_and_media(self):
        registry_path = Path(__file__).parents[1] / "config" / "media_registry.json"
        payload = json.loads(registry_path.read_text(encoding="utf-8"))

        result = validate_media_registry(payload)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["team_count"], 10)
        self.assertEqual(result["player_count"], 47)
        self.assertEqual(result["verified_player_photo_count"], 47)

        photo_urls = player_photo_urls(payload)
        self.assertEqual(len(photo_urls), 47)
        self.assertEqual(sum(url != PLAYER_PLACEHOLDER for url in photo_urls.values()), 47)
        self.assertEqual(len({url for url in photo_urls.values() if url != PLAYER_PLACEHOLDER}), 47)

        team_ids = {team["team_id"] for team in payload["teams"]}
        self.assertEqual(len(team_ids), 10)
        statuses = {team["team_id"]: team["team_status"] for team in payload["teams"]}
        self.assertEqual(statuses["tundra-esports"], "EXITED_DOTA")
        self.assertEqual(statuses["team-falcons"], "EXITED_DOTA")
        self.assertEqual(statuses["betboom-team"], "PAUSED")
        betboom = next(team for team in payload["teams"] if team["team_id"] == "betboom-team")
        self.assertEqual(betboom["players"], [])
        self.assertEqual(len(betboom["legacy_players"]), 5)
        self.assertEqual(betboom["related_current_stack"]["name"], "DO KONCA")
        self.assertEqual(sum(bool(team.get("banner")) for team in payload["teams"]), 9)


    def test_active_top10_rosters_have_five_players_and_paused_teams_are_not_active(self):
        registry_path = Path(__file__).parents[1] / "config" / "media_registry.json"
        payload = json.loads(registry_path.read_text(encoding="utf-8"))

        active = [team for team in payload["teams"] if team["team_status"] == "ACTIVE"]
        paused_or_exited = [
            team for team in payload["teams"]
            if team["team_status"] in {"PAUSED", "EXITED_DOTA"}
        ]
        self.assertEqual(len(active), 7)
        self.assertTrue(all(len(team["players"]) == 5 for team in active))
        self.assertTrue(all(team["players"] == [] for team in paused_or_exited))
        self.assertTrue(all(team.get("legacy_players") for team in paused_or_exited))

    def test_duplicate_player_id_is_rejected(self):
        payload = {"teams": [
            team("team-a", "Team A", [player("steam:100", "player_a", None)]),
            team("team-b", "Team B", [player("steam:100", "player_b", None)]),
        ]}

        result = validate_media_registry(payload)

        self.assertIn("DUPLICATE_PLAYER_ID", {item["code"] for item in result["errors"]})


if __name__ == "__main__":
    unittest.main()
