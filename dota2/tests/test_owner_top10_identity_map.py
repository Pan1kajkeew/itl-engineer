from __future__ import annotations

import json
import unittest
from pathlib import Path


CONFIG_PATH = Path(__file__).parents[1] / "config" / "owner_top10_identity_map.json"
EXPECTED_SOURCE_RANKS = [1, 2, 3, 4, 5, 6, 7, 7, 8, 9]


class OwnerTop10IdentityMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cls.teams = cls.payload["teams"]

    def test_owner_top10_size_and_source_ranks_are_preserved(self):
        self.assertEqual(len(self.teams), 10)
        self.assertEqual(
            [team["source_rank"] for team in self.teams],
            EXPECTED_SOURCE_RANKS,
        )

    def test_provider_ids_are_unique_and_not_missing(self):
        cito_ids = [team["cito_team_id"] for team in self.teams]
        opendota_ids = [team["opendota_team_id"] for team in self.teams]
        canonical_keys = [team["dota2ty_team_key"] for team in self.teams]
        self.assertEqual(len(set(cito_ids)), 10)
        self.assertEqual(len(set(opendota_ids)), 10)
        self.assertEqual(len(set(canonical_keys)), 10)
        self.assertTrue(all(cito_ids))
        self.assertTrue(all(opendota_ids))

    def test_unverified_falcons_mapping_stays_explicit(self):
        falcons = next(team for team in self.teams if team["dota2ty_team_key"] == "team-falcons")
        self.assertEqual(falcons["mapping_status"], "DIRECTORY_NAME_MATCH_ONLY")
        self.assertEqual(falcons["historical_mapping_status"], "NOT_MATCH_LINKED")

    def test_current_crosswalk_does_not_claim_historical_validity(self):
        for team in self.teams:
            self.assertIsNone(team["valid_from_utc"])
            self.assertIsNone(team["valid_to_utc"])
            self.assertIn("historical_mapping_status", team)


if __name__ == "__main__":
    unittest.main()
