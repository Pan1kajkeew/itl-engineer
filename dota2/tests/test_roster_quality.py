from __future__ import annotations

import unittest

from dota2.roster_quality import build_roster_quality_report


def _player(account_id, team, **extra):
    row = {
        "account_id": account_id,
        "team_name": team,
        "position": None,
        "position_source": "UNKNOWN",
        "rank_tier": None,
        "mmr": None,
        "gold_per_min": None,
        "xp_per_min": None,
        "kills": None,
        "deaths": None,
        "assists": None,
        "last_hits": None,
        "net_worth": None,
        "hero_id": None,
    }
    row.update(extra)
    return row


class RosterQualityTests(unittest.TestCase):
    def test_reports_lineup_identity_role_rating_and_field_provenance_separately(self):
        full_lineup = []
        for index in range(5):
            full_lineup.append(_player(
                str(index + 1), "Team Alpha",
                position=index + 1,
                position_source="DIRECT",
                rank_tier=75,
                mmr=7200 if index == 0 else None,
                gold_per_min=600,
                field_provenance={
                    "account_id": "OpenDotaMatchDetails.players.account_id",
                    "position": "OpenDotaMatchDetails.players.position",
                    "rank_tier": "OpenDotaMatchDetails.players.rank_tier",
                    "mmr": "OpenDotaMatchDetails.players.computed_mmr" if index == 0 else None,
                    "gold_per_min": "OpenDotaMatchDetails.players.gold_per_min",
                },
            ))
            full_lineup.append(_player(
                str(index + 6), "Team Beta",
                position=index + 1,
                position_source="DIRECT",
                rank_tier=70,
                gold_per_min=500,
                field_provenance={
                    "account_id": "OpenDotaMatchDetails.players.account_id",
                    "position": "OpenDotaMatchDetails.players.position",
                    "rank_tier": "OpenDotaMatchDetails.players.rank_tier",
                    "gold_per_min": "OpenDotaMatchDetails.players.gold_per_min",
                },
            ))

        partial_lineup = [
            _player("21", "Team Alpha", position=1, position_source="INFERRED_LANE_GPM", rank_tier=75),
            _player("21", "Team Alpha", position=None, position_source="UNKNOWN", rank_tier=75),
            _player("22", "Team Alpha", position=None, position_source="UNKNOWN", rank_tier=75),
            _player("23", "Team Alpha"),
            _player("24", "Team Alpha"),
            _player("25", "Team Beta", position=5, position_source="DIRECT", rank_tier=70),
            _player("26", "Team Beta"),
            _player("27", "Team Beta"),
            _player("28", "Team Beta"),
        ]
        observations = [
            {
                "match_id": "map-1",
                "start_time": 1000,
                "captured_at_utc": "2026-12-07T10:00:00Z",
                "source": "OpenDotaMatchDetails",
                "source_endpoint": "OpenDota /matches/{match_id}",
                "players": full_lineup,
            },
            {
                "match_id": "map-2",
                "start_time": 2000,
                "captured_at_utc": "2026-12-07T10:10:00Z",
                "source": "OpenDotaMatchDetails",
                "players": partial_lineup,
            },
        ]
        expected = [
            {"first_match_id": "map-1"},
            {"first_match_id": "map-2"},
            {"first_match_id": "missing-map"},
        ]

        report = build_roster_quality_report(
            observations,
            expected_series=expected,
            generated_at_utc="2026-12-08T00:00:00Z",
        )

        self.assertEqual(report["quality_status"], "MIXED_IDENTITY_COVERAGE")
        self.assertEqual(report["observation_count"], 2)
        self.assertEqual(report["distinct_map_id_count"], 2)
        self.assertEqual(report["lineup_identity"]["full_10_identity_lineups"], 1)
        self.assertEqual(report["lineup_identity"]["at_least_8_identity_lineups"], 2)
        self.assertEqual(report["lineup_identity"]["duplicate_account_id_rows"], 1)
        self.assertEqual(report["lineup_identity"]["first_map_rosters_found"], 2)
        self.assertEqual(report["lineup_identity"]["first_map_rosters_expected"], 3)
        self.assertEqual(report["lineup_identity"]["first_map_full_10_identity_lineups"], 1)
        self.assertEqual(report["rating_evidence"]["exact_numeric_mmr_rows"], 1)
        self.assertEqual(report["rating_evidence"]["rank_tier_rows"], 14)
        self.assertTrue(report["rating_evidence"]["mmr_and_rank_tier_are_separate_fields"])
        self.assertEqual(report["role_evidence"]["direct_position_rows"], 11)
        self.assertEqual(report["role_evidence"]["inferred_position_rows"], 1)
        self.assertEqual(report["role_evidence"]["unknown_position_rows"], 7)
        self.assertEqual(
            report["field_provenance"]["mmr"]["source_counts"],
            {"OpenDotaMatchDetails.players.computed_mmr": 1},
        )
        self.assertTrue(
            report["timestamp_integrity"]["capture_timestamp_is_collection_time_not_provider_update_time"]
        )
        self.assertFalse(report["timestamp_integrity"]["provider_updated_at_available"])
        self.assertTrue(
            report["interpretation"]["team_changes_are_observed_lineup_changes_not_official_transfer_records"]
        )

    def test_duplicate_map_ids_and_missing_source_provenance_are_visible(self):
        observations = [{
            "match_id": "same-map",
            "start_time": "not-a-timestamp",
            "captured_at_utc": None,
            "players": [_player("1", "Team Alpha"), _player("2", "Team Beta")],
        }, {
            "match_id": "same-map",
            "start_time": 1000,
            "source": "legacy-import",
            "players": [],
        }]
        report = build_roster_quality_report(observations)
        self.assertEqual(report["duplicate_map_observation_count"], 1)
        self.assertEqual(report["duplicate_map_ids_sample"], ["same-map"])
        self.assertEqual(report["timestamp_integrity"]["missing_capture_timestamp"], 2)
        self.assertEqual(report["timestamp_integrity"]["invalid_start_time"], 1)
        self.assertEqual(report["source_endpoint_counts"], {"NOT_RECORDED": 2})
        self.assertEqual(report["field_provenance"]["account_id"]["attributed_rows"], 0)
        self.assertTrue(
            report["interpretation"]["legacy_observations_without_field_provenance_are_not_retroactively_attributed"]
        )

    def test_empty_history_is_not_mislabeled_as_low_or_healthy(self):
        report = build_roster_quality_report([])
        self.assertEqual(report["quality_status"], "NO_OBSERVATIONS")
        self.assertEqual(report["lineup_identity"]["identity_coverage_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
