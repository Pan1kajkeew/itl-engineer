from __future__ import annotations

import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dota2.providers.opendota import fetch_recent_target_details
from dota2.identity import tracked_team_names


class RecentDetailCoverageTests(unittest.TestCase):
    def test_selects_one_recent_map_per_tracked_team_before_filling_remaining_slots(self):
        rows = []
        for index, team in enumerate(tracked_team_names()):
            rows.append({
                "match_id": 1000 + index,
                "radiant_name": team,
                "dire_name": f"Opponent {index}",
                "start_time": 1796000000 + index,
            })
            rows.append({
                "match_id": 2000 + index,
                "radiant_name": team,
                "dire_name": f"Opponent {index}",
                "start_time": 1795000000 + index,
            })

        fetched = []
        def fake_detail(match_id):
            fetched.append(str(match_id))
            return {"status": "OK", "match": {"match_id": match_id}}

        with patch("dota2.providers.opendota.fetch_match_details", side_effect=fake_detail), \
             patch("dota2.providers.opendota.time.sleep"):
            result = fetch_recent_target_details(rows, limit=8)

        self.assertEqual(len(result), 8)
        self.assertEqual(len(set(fetched)), 8)
        self.assertEqual(set(fetched), {str(1000 + i) for i in range(8)})

    def test_zero_limit_performs_no_detail_requests(self):
        with patch("dota2.providers.opendota.fetch_match_details") as fetch:
            self.assertEqual(fetch_recent_target_details([], limit=0), [])
            fetch.assert_not_called()


    def test_failed_detail_response_keeps_the_requested_exact_match_id(self):
        team = tracked_team_names()[0]
        rows = [{
            "match_id": 987654,
            "radiant_name": team,
            "dire_name": "Opponent",
            "start_time": 1796000000,
        }]
        failure = {
            "status": "ERROR",
            "match": None,
            "meta": {"http_status": 429, "retry_after_seconds": 30},
        }
        with patch("dota2.providers.opendota.fetch_match_details", return_value=failure), \
             patch("dota2.providers.opendota.time.sleep"):
            result = fetch_recent_target_details(rows, limit=1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["status"], "ERROR")
        self.assertEqual(result[0]["requested_match_id"], "987654")
        self.assertEqual(result[0]["meta"]["http_status"], 429)


    def test_excludes_persisted_successful_ids_and_selects_next_unseen_maps(self):
        rows = [
            {"match_id": 100, "radiant_name": "Team Liquid", "dire_name": "A", "start_time": 30},
            {"match_id": 101, "radiant_name": "Team Liquid", "dire_name": "B", "start_time": 20},
            {"match_id": 102, "radiant_name": "Team Yandex", "dire_name": "C", "start_time": 10},
        ]
        fetched = []
        def fake_detail(match_id):
            fetched.append(str(match_id))
            return {"status": "OK", "match": {"match_id": match_id}}
        with patch("dota2.providers.opendota.fetch_match_details", side_effect=fake_detail), \
             patch("dota2.providers.opendota.time.sleep"):
            result = fetch_recent_target_details(
                rows, limit=2, priority_teams=["Team Liquid", "Team Yandex"],
                exclude_match_ids={"100"},
            )
        self.assertEqual(fetched, ["101", "102"])
        self.assertEqual([row["requested_match_id"] for row in result], ["101", "102"])

    def test_persisted_successful_detail_ids_survive_store_reopen(self):
        from dota2.store import Store
        with TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"DATA_DIR": tmp}):
                first = Store()
                self.assertTrue(first.mark_opendota_match_detail_fetched(
                    "12345", "2026-12-10T00:00:00+00:00", "abc"
                ))
                self.assertFalse(first.mark_opendota_match_detail_fetched(
                    "12345", "2026-12-10T00:01:00+00:00", "def"
                ))
                second = Store()
                self.assertEqual(second.opendota_match_detail_excluded_ids("2026-12-10T00:02:00+00:00"), {"12345"})
                self.assertTrue(second.mark_opendota_match_detail_failed(
                    "67890", "2026-12-10T00:00:00+00:00", "2026-12-10T00:10:00+00:00"
                ))
                self.assertEqual(
                    second.opendota_match_detail_excluded_ids("2026-12-10T00:05:00+00:00"),
                    {"12345", "67890"},
                )
                self.assertEqual(
                    second.opendota_match_detail_excluded_ids("2026-12-10T00:11:00+00:00"),
                    {"12345"},
                )


if __name__ == "__main__":
    unittest.main()
