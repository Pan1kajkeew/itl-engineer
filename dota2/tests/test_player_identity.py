from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from dota2.series_model import update_series_model
from dota2.player_identity import (
    IDENTITY_HISTORY_FILENAME,
    build_player_identity_history,
    enrich_observations_with_match_team_ids,
    read_player_identity_history,
    write_player_identity_history,
)


def observation(match_id, start, players, captured=None):
    return {
        "match_id": str(match_id),
        "series_id": "series-1",
        "series_key": "league:series-1:team yandex:team liquid",
        "start_time": start,
        "captured_at_utc": captured or "2026-12-08T12:05:00Z",
        "source": "OpenDotaMatchDetails",
        "source_endpoint": "OpenDota /matches/{match_id}",
        "players": players,
    }


def player(account_id, name, team, team_id, **extra):
    row = {
        "account_id": account_id,
        "player_name": name,
        "team_name": team,
        "team_id": str(team_id) if team_id is not None else None,
        "team_id_provenance": "OpenDotaProMatches.match.team_id" if team_id else None,
        "player_slot": 0,
        "position": None,
        "position_source": "UNKNOWN",
        "lane_role": None,
        "is_roaming": None,
        "rank_tier": None,
        "mmr": None,
        "field_provenance": {
            "account_id": "OpenDotaMatchDetails.players.account_id",
            "player_name": "OpenDotaMatchDetails.players.personaname",
            "position": None,
            "rank_tier": None,
            "mmr": None,
        },
    }
    row.update(extra)
    return row


class PlayerIdentityHistoryTests(unittest.TestCase):
    def setUp(self):
        self.owner_rows = [
            {
                "canonical_name": "Team Yandex",
                "opendota_display_name": "Team Yandex",
                "mapping_status": "MATCH_LINKED",
            },
            {
                "canonical_name": "Team Liquid",
                "opendota_display_name": "Team Liquid",
                "mapping_status": "MATCH_LINKED",
            },
            {
                "canonical_name": "Team Falcons",
                "opendota_display_name": "Team Falcons",
                "mapping_status": "DIRECTORY_NAME_MATCH_ONLY",
            },
        ]

    def test_same_nickname_with_different_account_ids_creates_separate_players(self):
        rows = [
            observation("100", 1000, [
                player(111, "Ace", "Team Yandex", 9823272),
                player(222, "Ace", "Team Liquid", 2163),
            ])
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        self.assertEqual(len(report["players"]), 2)
        self.assertEqual(
            {row["player_id"] for row in report["players"]},
            {"opendota-account:111", "opendota-account:222"},
        )
        self.assertTrue(report["identity_policy"]["nicknames_are_never_used_to_merge_players"])

    def test_same_account_id_preserves_nickname_alias_history(self):
        rows = [
            observation("100", "2026-12-01T10:00:00Z", [
                player(111, "Ace", "Team Yandex", 9823272)
            ]),
            observation("200", "2026-12-05T10:00:00Z", [
                player(111, "Ace New", "Team Yandex", 9823272)
            ]),
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        self.assertEqual(len(report["players"]), 1)
        aliases = report["players"][0]["aliases"]
        self.assertEqual(
            {value for alias in aliases for value in alias["observed_values"]},
            {"Ace", "Ace New"},
        )
        self.assertTrue(all(alias["valid_from_utc"] is None for alias in aliases))
        self.assertTrue(all(alias["valid_to_utc"] is None for alias in aliases))
        self.assertTrue(
            all(alias["validity_status"] == "OBSERVATION_BOUNDS_ONLY_NOT_OFFICIAL_ALIAS_INTERVAL"
                for alias in aliases)
        )

    def test_team_change_is_an_observation_boundary_not_an_official_transfer_date(self):
        rows = [
            observation("100", "2026-12-01T10:00:00Z", [
                player(111, "Ace", "Team Yandex", 9823272)
            ]),
            observation("200", "2026-12-05T10:00:00Z", [
                player(111, "Ace New", "Team Liquid", 2163)
            ]),
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        changes = report["observed_team_changes"]
        self.assertEqual(len(changes), 1)
        change = changes[0]
        self.assertEqual(change["event_type"], "OBSERVED_TEAM_CHANGE")
        self.assertEqual(change["from_team_observation"]["team_name"], "Team Yandex")
        self.assertEqual(change["to_team_observation"]["team_name"], "Team Liquid")
        self.assertIsNone(change["official_transfer_date_utc"])
        self.assertIsNone(change["valid_from_utc"])
        self.assertIsNone(change["valid_to_utc"])
        memberships = report["players"][0]["membership_intervals"]
        self.assertEqual({row["team_name"] for row in memberships}, {"Team Yandex", "Team Liquid"})
        self.assertTrue(all(row["valid_from_utc"] is None for row in memberships))
        self.assertTrue(all(row["valid_to_utc"] is None for row in memberships))
        self.assertEqual(report["coverage"]["official_transfer_event_count"], 0)

    def test_role_observations_keep_direct_and_inferred_evidence_separate(self):
        rows = [
            observation("100", "2026-12-01T10:00:00Z", [
                player(111, "Ace", "Team Yandex", 9823272,
                       position=1, position_source="DIRECT",
                       field_provenance={
                           "account_id": "OpenDotaMatchDetails.players.account_id",
                           "player_name": "OpenDotaMatchDetails.players.personaname",
                           "position": "OpenDotaMatchDetails.players.position",
                       })
            ]),
            observation("200", "2026-12-05T10:00:00Z", [
                player(111, "Ace", "Team Yandex", 9823272,
                       position=2, position_source="INFERRED_LANE_GPM",
                       lane_role=2,
                       field_provenance={
                           "account_id": "OpenDotaMatchDetails.players.account_id",
                           "player_name": "OpenDotaMatchDetails.players.personaname",
                           "position": "INFERRED_LANE_GPM",
                       })
            ]),
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        roles = report["players"][0]["role_observations"]
        self.assertEqual([row["position"] for row in roles], [1, 2])
        self.assertEqual(roles[0]["evidence_status"], "DIRECT_SOURCE_POSITION")
        self.assertEqual(roles[1]["evidence_status"], "INFERRED_ROLE")
        self.assertEqual(roles[0]["provenance"], "OpenDotaMatchDetails.players.position")
        self.assertEqual(roles[1]["provenance"], "INFERRED_LANE_GPM")

    def test_missing_account_id_is_unresolved_and_not_merged_by_nickname(self):
        rows = [
            observation("100", 1000, [
                player(None, "Ace", "Team Yandex", 9823272),
                player(111, "Ace", "Team Yandex", 9823272),
            ])
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        self.assertEqual(len(report["players"]), 1)
        self.assertEqual(report["coverage"]["unresolved_rows_without_stable_id"], 1)
        unresolved = report["unresolved_player_rows"][0]
        self.assertFalse(unresolved["nickname_used_as_identity"])
        self.assertEqual(unresolved["identity_status"], "UNRESOLVED_NO_STABLE_ACCOUNT_ID")

    def test_exact_team_ids_and_owner_top10_display_name_coverage_are_preserved(self):
        rows = [
            observation("100", 1000, [
                player(111, "Ace", "Team Yandex", 9823272),
                player(222, "Boxi", "Team Liquid", 2163),
                player(333, "Player", "Team Falcons", 9247354),
            ])
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        yandex = next(row for row in report["roster_observations"] if row["team_name"] == "Team Yandex")
        self.assertEqual(yandex["team_id"], "9823272")
        self.assertEqual(yandex["lineup_status"], "PARTIAL_LINEUP")
        self.assertEqual(yandex["team_id_status"], "EXACT_MATCH_SIDE_ID")
        self.assertEqual(yandex["team_id_provenance"], ["OpenDotaProMatches.match.team_id"])
        team_coverage = next(row for row in report["team_coverage"] if row["team_name"] == "Team Yandex")
        yandex_coverage = next(row for row in report["owner_top10_coverage"] if row["team_name"] == "Team Yandex")
        self.assertEqual(team_coverage["roster_observation_count"], 1)
        self.assertEqual(yandex_coverage["unique_player_count"], 1)
        self.assertEqual(
            yandex_coverage["evidence_status"],
            "EXACT_DISPLAY_NAME_MATCH_CANDIDATE_CURRENT_CROSSWALK_UNBOUNDED",
        )
        falcons_coverage = next(row for row in report["owner_top10_coverage"] if row["team_name"] == "Team Falcons")
        self.assertEqual(falcons_coverage["evidence_status"], "CROSS_PROVIDER_MAPPING_NOT_MATCH_LINKED")

    def test_duplicate_account_map_observations_are_deduplicated(self):
        rows = [
            observation("100", 1000, [
                player(111, "Ace", "Team Yandex", 9823272),
                player(111, "Ace Duplicate", "Team Yandex", 9823272),
            ])
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        self.assertEqual(report["coverage"]["duplicate_player_map_rows"], 1)
        self.assertEqual(report["coverage"]["players_with_stable_account_id"], 1)
        self.assertEqual(report["players"][0]["observed_match_count"], 1)

    def test_missing_match_timestamp_does_not_create_valid_interval(self):
        rows = [
            observation("100", None, [
                player(111, "Ace", "Team Yandex", 9823272)
            ])
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        membership = report["players"][0]["membership_intervals"][0]
        self.assertIsNone(membership["first_observed_at_utc"])
        self.assertIsNone(membership["valid_from_utc"])
        self.assertIsNone(membership["valid_to_utc"])
        self.assertEqual(report["coverage"]["observations_with_valid_match_time"], 0)

    def test_compressed_registry_round_trips_atomically(self):
        rows = [
            observation("100", "2026-12-01T10:00:00Z", [
                player(111, "Ace", "Team Yandex", 9823272)
            ])
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "historical" / "player_identity_history.json.gz"
            write_player_identity_history(path, report)
            restored = read_player_identity_history(path)
        self.assertEqual(restored["schema_version"], 1)
        self.assertEqual(restored["players"][0]["player_id"], "opendota-account:111")
        self.assertEqual(restored["coverage"], report["coverage"])


    def test_exact_match_id_and_player_slot_enrich_legacy_team_ids(self):
        observations = [
            observation("100", 1000, [
                player(111, "Ace", "Team Yandex", None, player_slot=0),
                player(222, "Boxi", "Team Liquid", None, player_slot=128),
                player(333, "Unknown", "Team Yandex", None, player_slot=None),
            ])
        ]
        historical = [{
            "match_id": 100,
            "radiant_team_id": 9823272,
            "dire_team_id": 2163,
        }]
        enriched, metrics = enrich_observations_with_match_team_ids(observations, historical)
        players = {row["account_id"]: row for row in enriched[0]["players"]}
        self.assertEqual(players[111]["team_id"], "9823272")
        self.assertEqual(players[222]["team_id"], "2163")
        self.assertEqual(players[111]["team_id_provenance"],
                         "OpenDotaProMatches.exact_match_id+player_slot.radiant_team_id")
        self.assertIsNone(players[333]["team_id"])
        self.assertEqual(metrics["player_team_ids_added"], 2)
        self.assertFalse(metrics["nickname_or_approximate_time_join_used"])

    def test_team_id_enrichment_is_exact_and_does_not_override_existing_ids(self):
        observations = [
            observation("100", 1000, [
                player(111, "Ace", "Team Yandex", 555, player_slot=0),
            ]),
            observation("101", 1100, [
                player(222, "Boxi", "Team Liquid", None, player_slot=128),
            ]),
        ]
        historical = [{
            "match_id": "different-map",
            "radiant_team_id": 9823272,
            "dire_team_id": 2163,
        }]
        enriched, metrics = enrich_observations_with_match_team_ids(observations, historical)
        self.assertEqual(enriched[0]["players"][0]["team_id"], "555")
        self.assertIsNone(enriched[1]["players"][0]["team_id"])
        self.assertEqual(metrics["player_team_ids_added"], 0)
        self.assertEqual(metrics["observations_without_exact_match_link"], 2)

    def test_membership_evidence_keeps_match_team_ids_and_change_edges(self):
        rows = [
            observation("100", "2026-12-01T10:00:00Z", [
                player(111, "Ace", "Team Yandex", "9823272")
            ]),
            observation("200", "2026-12-05T10:00:00Z", [
                player(111, "Ace", "Team Liquid", "2163")
            ]),
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        member = {row["team_name"]: row for row in report["players"][0]["membership_intervals"]}
        self.assertEqual(member["Team Yandex"]["team_ids_observed"], ["9823272"])
        self.assertEqual(member["Team Liquid"]["team_ids_observed"], ["2163"])
        edge = report["observed_team_changes"][0]
        self.assertEqual(edge["from_team_observation"]["team_id"], "9823272")
        self.assertEqual(edge["to_team_observation"]["team_id"], "2163")

    def test_legacy_name_without_field_provenance_is_not_attributed_to_a_provider(self):
        rows = [{
            "match_id": "100",
            "start_time": "2026-12-01T10:00:00Z",
            "source": "legacy-import",
            "players": [{
                "account_id": 111,
                "player_name": "Ace",
                "team_name": "Old Team",
                "position": None,
                "position_source": "UNKNOWN",
            }],
        }]
        report = build_player_identity_history(rows, owner_team_rows=[])
        alias = report["players"][0]["aliases"][0]
        self.assertEqual(alias["source_fields"], ["LEGACY_OR_UNSPECIFIED"])



    def test_series_model_update_writes_derived_identity_registry_from_real_details(self):
        maps = []
        detail_payloads = []
        for map_index in range(3):
            match_id = str(900 + map_index)
            radiant_is_yandex = map_index != 1
            radiant_name = "Team Yandex" if radiant_is_yandex else "Team Liquid"
            dire_name = "Team Liquid" if radiant_is_yandex else "Team Yandex"
            radiant_id = "9823272" if radiant_is_yandex else "2163"
            dire_id = "2163" if radiant_is_yandex else "9823272"
            maps.append({
                "match_id": match_id,
                "series_id": "77",
                "series_type": 1,
                "leagueid": 9,
                "start_time": 100 + map_index * 10,
                "radiant_name": radiant_name,
                "dire_name": dire_name,
                "radiant_team_id": radiant_id,
                "dire_team_id": dire_id,
                "radiant_win": True,
            })
            players = []
            for slot in range(10):
                players.append({
                    "account_id": slot + 1,
                    "personaname": f"Player {slot + 1}",
                    "player_slot": slot if slot < 5 else slot + 123,
                    "position": (slot % 5) + 1,
                    "rank_tier": 75,
                    "computed_mmr": None,
                    "gold_per_min": 600 - slot * 10,
                    "xp_per_min": 700 - slot * 10,
                    "kills": 4,
                    "deaths": 2,
                    "assists": 8,
                })
            detail_payloads.append({
                "status": "OK",
                "match": {
                    "match_id": int(match_id),
                    "radiant_win": True,
                    "players": players,
                },
                "meta": {"fetched_at_utc": "2026-12-08T12:05:00Z"},
            })

        with tempfile.TemporaryDirectory() as folder:
            report = update_series_model(
                folder,
                maps,
                existing_detail_payloads=detail_payloads,
                detail_budget=0,
                now=200,
            )
            registry_path = Path(folder) / IDENTITY_HISTORY_FILENAME
            self.assertTrue(registry_path.is_file())
            registry = read_player_identity_history(registry_path)
            self.assertEqual(registry["coverage"]["players_with_stable_account_id"], 10)
            self.assertEqual(registry["coverage"]["unique_player_map_observations"], 30)
            self.assertEqual(registry["coverage"]["roster_observation_count"], 6)
            self.assertEqual(
                report["player_identity_history"]["file"],
                IDENTITY_HISTORY_FILENAME,
            )
            self.assertEqual(
                report["player_identity_history"]["coverage"]["players_with_stable_account_id"],
                10,
            )
            self.assertTrue(all(
                row["team_ids_observed"]
                for player_row in registry["players"]
                for row in player_row["membership_intervals"]
            ))



    def test_conflicting_team_ids_for_same_match_side_are_not_silently_selected(self):
        rows = [
            observation("100", 1000, [
                player(111, "Ace", "Team Yandex", "9823272"),
                player(112, "Second", "Team Yandex", "999999"),
            ])
        ]
        report = build_player_identity_history(rows, owner_team_rows=self.owner_rows)
        roster = report["roster_observations"][0]
        self.assertIsNone(roster["team_id"])
        self.assertEqual(roster["team_id_status"], "CONFLICTING_TEAM_IDS")
        self.assertEqual(
            roster["team_id_provenance"],
            ["OpenDotaProMatches.match.team_id"],
        )


    def test_conflicting_pro_matches_team_ids_exclude_exact_match_enrichment(self):
        observations = [
            observation("100", 1000, [
                player(111, "Ace", "Team Yandex", None, player_slot=0),
            ])
        ]
        historical = [
            {"match_id": "100", "radiant_team_id": "9823272", "dire_team_id": "2163"},
            {"match_id": 100, "radiant_team_id": "999999", "dire_team_id": "2163"},
        ]
        enriched, metrics = enrich_observations_with_match_team_ids(observations, historical)
        self.assertIsNone(enriched[0]["players"][0]["team_id"])
        self.assertEqual(metrics["conflicting_match_ids_excluded"], 1)
        self.assertEqual(metrics["player_team_ids_added"], 0)



if __name__ == "__main__":
    unittest.main()
