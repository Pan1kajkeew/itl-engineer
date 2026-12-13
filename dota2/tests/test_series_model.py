from __future__ import annotations

import unittest
import gzip
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dota2.series_model import (
    _read_observation_state,
    _retry_after_utc,
    _is_retryable_detail_meta,
    _write_observations,
    HISTORY_FILENAME,
    update_series_model,
    build_series_detail_queue,
    focus_team_opendota_ids,
    _mean,
    _normalize_players,
    _player_summary,
    build_series_examples,
    normalize_series_match_detail,
    select_completed_series,
    owner_top10_opendota_ids,
    prioritize_owner_top10_series,
    opendota_series_detail_excluded_ids,
    _fit_series_model,
    _clean_series_model_observation,
    _number,
    _positive_id,
    _best_of,
    _direct_position,
    _direct_position_field,
    _lane_role,
    FEATURE_NAMES,
    predict_series_probability,
    _fit_series_model,
)


def parse_datetime(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class SeriesModelTests(unittest.TestCase):
    def test_series_detail_state_is_shared_with_main_collector_selector(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / HISTORY_FILENAME
            _write_observations(
                path,
                [{"match_id": "100", "start_time": 10}],
                {
                    "101": {"attempts": 1, "retry_after_utc": "2026-12-10T00:10:00+00:00"},
                    "102": {"attempts": 1, "retry_after_utc": "2026-12-10T00:00:00+00:00"},
                },
            )
            excluded = opendota_series_detail_excluded_ids(
                tmp, "2026-12-10T00:05:00+00:00"
            )
        self.assertEqual(excluded, {"100", "101"})

    def _series_maps(self):
        return [
            {"match_id": "101", "series_id": "77", "series_type": 1, "leagueid": 9,
             "start_time": 100, "radiant_name": "Team Alpha", "dire_name": "Team Beta",
             "radiant_win": True},
            {"match_id": "102", "series_id": "77", "series_type": 1, "leagueid": 9,
             "start_time": 110, "radiant_name": "Team Beta", "dire_name": "Team Alpha",
             "radiant_win": True},
            {"match_id": "103", "series_id": "77", "series_type": 1, "leagueid": 9,
             "start_time": 120, "radiant_name": "Team Alpha", "dire_name": "Team Beta",
             "radiant_win": True},
        ]

    def _observation(self, match_id, series_key, start, alpha_gpm=600, beta_gpm=300):
        players = []
        for account_id in range(1, 11):
            is_alpha = account_id <= 5
            players.append({
                "account_id": str(account_id),
                "team_name": "Team Alpha" if is_alpha else "Team Beta",
                "position": ((account_id - 1) % 5) + 1,
                "position_source": "DIRECT",
                "rank_tier": 75,
                "mmr": None,
                "gold_per_min": alpha_gpm if is_alpha else beta_gpm,
                "xp_per_min": 600 if is_alpha else 400,
                "kills": 4,
                "deaths": 2,
                "assists": 8,
                "won_map": is_alpha,
            })
        return {
            "match_id": str(match_id),
            "series_key": series_key,
            "start_time": start,
            "players": players,
        }

    def test_owner_top10_queue_priority_uses_provider_ids_and_keeps_all_series(self):
        rows = [
            {
                "series_key": "non-owner-old", "start_time": 10,
                "map_rows": [{"radiant_team_id": "11", "dire_team_id": "12"}],
            },
            {
                "series_key": "owner-new", "start_time": 100,
                "map_rows": [{"radiant_team_id": "9823272", "dire_team_id": "12"}],
            },
            {
                "series_key": "non-owner-new", "start_time": 200,
                "map_rows": [{"radiant_team_id": "13", "dire_team_id": "14"}],
            },
            {
                "series_key": "owner-old", "start_time": 5,
                "map_rows": [{"radiant_team_id": "15", "dire_team_id": "9823272"}],
            },
        ]
        prioritized = prioritize_owner_top10_series(rows, {"9823272"})
        self.assertEqual(
            [row["series_key"] for row in prioritized],
            ["owner-old", "owner-new", "non-owner-old", "non-owner-new"],
        )
        self.assertEqual(prioritized[0]["owner_top10_team_ids"], ["9823272"])
        self.assertEqual(prioritized[1]["owner_top10_team_ids"], ["9823272"])
        self.assertEqual(len(prioritized), len(rows))

    def test_owner_top10_ids_load_from_the_versioned_identity_map(self):
        ids = owner_top10_opendota_ids()
        self.assertEqual(len(ids), 10)
        self.assertIn("9823272", ids)
        self.assertIn("10182357", ids)

    def test_selects_completed_bo3_as_one_series_and_preserves_every_map(self):
        rows = select_completed_series(self._series_maps(), now=200, lookback_days=365)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["first_match_id"], "101")
        self.assertEqual(rows[0]["winner_team"], "Team Alpha")
        self.assertEqual(rows[0]["map_count"], 3)
        self.assertEqual(
            [row["match_id"] for row in rows[0]["map_rows"]],
            ["101", "102", "103"],
        )

    def test_never_infers_missing_series_identity(self):
        rows = self._series_maps()
        for row in rows:
            row["series_id"] = None
        self.assertEqual(select_completed_series(rows, now=200, lookback_days=365), [])

    def test_incomplete_bo5_is_not_a_completed_series(self):
        rows = self._series_maps()
        for row in rows:
            row["series_type"] = 2
        self.assertEqual(select_completed_series(rows, now=200, lookback_days=365), [])

    def test_rank_tier_is_not_converted_to_mmr(self):
        players = []
        for slot in range(10):
            players.append({
                "account_id": slot + 1,
                "player_slot": slot if slot < 5 else slot + 123,
                "rank_tier": 75,
                "computed_mmr": 7100 if slot == 0 else None,
                "position": 2 if slot == 0 else None,
                "gold_per_min": 600 - slot * 10,
                "xp_per_min": 700,
                "lane_role": (slot % 5) + 1 if slot % 5 < 4 else 4,
            })
        parsed = _normalize_players(
            {"players": players},
            {"radiant_name": "Team Alpha", "dire_name": "Team Beta"},
        )
        self.assertEqual(len(parsed), 10)
        self.assertEqual(parsed[0]["mmr"], 7100.0)
        self.assertEqual(
            parsed[0]["field_provenance"]["mmr"],
            "OpenDotaMatchDetails.players.computed_mmr",
        )
        self.assertEqual(
            parsed[0]["field_provenance"]["position"],
            "OpenDotaMatchDetails.players.position",
        )
        self.assertTrue(all(row["rank_tier"] == 75 for row in parsed))
        self.assertTrue(all(
            row["field_provenance"]["rank_tier"] == "OpenDotaMatchDetails.players.rank_tier"
            for row in parsed
        ))
        self.assertTrue(all(row["mmr"] is None for row in parsed[1:]))
        self.assertTrue(all(row["field_provenance"]["mmr"] is None for row in parsed[1:]))

    def test_missing_means_remain_unknown(self):
        self.assertIsNone(_mean([None, None], None))
        self.assertEqual(_mean([None, 10], None), 10.0)

    def test_series_features_do_not_leak_current_series_map_performance(self):
        series_rows = []
        observations = []
        for sequence in range(3):
            start = 100 + sequence * 100
            key = f"1:{sequence + 1}:team alpha:team beta"
            match_id = str(sequence + 1)
            series_rows.append({
                "series_key": key, "series_id": str(sequence + 1),
                "start_time": start, "radiant_name": "Team Alpha",
                "dire_name": "Team Beta", "first_match_id": match_id,
                "winner_team": "Team Alpha",
            })
            if sequence == 2:
                alpha_gpm, beta_gpm = 10000, 10
            else:
                alpha_gpm, beta_gpm = 600 + sequence * 1000, 300 + sequence * 1000
            observations.append(
                self._observation(match_id, key, start, alpha_gpm, beta_gpm)
            )

        examples, skipped = build_series_examples(series_rows, observations)
        self.assertEqual(len(examples), 1)
        self.assertEqual(examples[0]["series_id"], "3")
        self.assertEqual(examples[0]["match_id"], "3")
        self.assertAlmostEqual(examples[0]["features"][2], 0.3, places=3)
        self.assertIn("INSUFFICIENT_PRE_SERIES_PLAYER_HISTORY", skipped)

        # The shared timestamp splitter requires both start_time and match_id.
        # Running the normal fit gate must not fail even while the series sample
        # count is far below the minimum needed for any series probabilities.
        report = _fit_series_model(examples, now="2026-12-08T00:00:00Z")
        self.assertEqual(report["model_status"], "COLLECTING_PLAYER_HISTORY")
        self.assertEqual(report["sample_counts"]["total"], 1)

    def test_all_maps_in_prior_series_contribute_to_future_player_history(self):
        first_key = "1:77:team alpha:team beta"
        next_key = "1:78:team alpha:team beta"
        series_rows = [
            {
                "series_key": first_key, "series_id": "77",
                "start_time": 100, "radiant_name": "Team Alpha",
                "dire_name": "Team Beta", "first_match_id": "101",
                "winner_team": "Team Alpha",
            },
            {
                "series_key": next_key, "series_id": "78",
                "start_time": 200, "radiant_name": "Team Alpha",
                "dire_name": "Team Beta", "first_match_id": "201",
                "winner_team": "Team Beta",
            },
        ]
        observations = [
            self._observation("101", first_key, 100),
            self._observation("102", first_key, 110),
            self._observation("201", next_key, 200, 9900, 10),
        ]
        examples, skipped = build_series_examples(series_rows, observations)
        self.assertEqual(len(examples), 1)
        self.assertEqual(examples[0]["series_id"], "78")
        self.assertAlmostEqual(examples[0]["features"][2], 0.3, places=3)
        self.assertEqual(skipped.get("NO_PRIOR_PLAYER_HISTORY_WARMUP"), 1)
        self.assertNotIn("INSUFFICIENT_PRE_SERIES_PLAYER_HISTORY", skipped)

    def test_partial_series_detail_history_still_updates_future_players(self):
        old_key = "1:77:team alpha:team beta"
        new_key = "1:78:team alpha:team beta"
        series_rows = [
            {
                "series_key": old_key, "series_id": "77",
                "start_time": 100, "radiant_name": "Team Alpha",
                "dire_name": "Team Beta", "first_match_id": "101",
                "winner_team": "Team Alpha",
            },
            {
                "series_key": new_key, "series_id": "78",
                "start_time": 200, "radiant_name": "Team Alpha",
                "dire_name": "Team Beta", "first_match_id": "201",
                "winner_team": "Team Beta",
            },
        ]
        observations = [
            self._observation("102", old_key, 110),
            self._observation("103", old_key, 120),
            self._observation("201", new_key, 200, 9900, 10),
        ]
        examples, skipped = build_series_examples(series_rows, observations)
        self.assertEqual(len(examples), 1)
        self.assertEqual(examples[0]["series_id"], "78")
        self.assertAlmostEqual(examples[0]["features"][2], 0.3, places=3)
        self.assertIn("FIRST_MAP_DETAILS_NOT_COLLECTED", skipped)

    def test_match_detail_uses_the_map_specific_radiant_and_dire_sides(self):
        match = {
            "match_id": "102",
            "radiant_win": True,
            "players": [
                {
                    "account_id": index + 1,
                    "player_slot": index if index < 5 else index + 123,
                    "rank_tier": 75,
                    "gold_per_min": 600 - index * 10,
                    "xp_per_min": 700,
                }
                for index in range(10)
            ],
        }
        series_row = {
            "series_key": "league:77:team alpha:team beta",
            "series_id": "77",
            "first_match_id": "101",
            "start_time": 110,
            "radiant_name": "Team Beta",
            "dire_name": "Team Alpha",
        }
        normalized = normalize_series_match_detail(match, series_row)
        self.assertIsNotNone(normalized)
        teams_by_id = {row["account_id"]: row for row in normalized["players"]}
        self.assertEqual(teams_by_id["1"]["team_name"], "Team Beta")
        self.assertTrue(teams_by_id["1"]["won_map"])
        self.assertEqual(teams_by_id["6"]["team_name"], "Team Alpha")
        self.assertFalse(teams_by_id["6"]["won_map"])

    def test_player_role_change_and_team_transfer_effects_are_separate(self):
        history = [
            {"start_time": 100, "team_name": "Old Team", "position": 1,
             "position_source": "DIRECT", "gold_per_min": 600, "xp_per_min": 650,
             "kills": 5, "deaths": 2, "assists": 8, "won_map": True},
            {"start_time": 200, "team_name": "Old Team", "position": 1,
             "position_source": "DIRECT", "gold_per_min": 600, "xp_per_min": 650,
             "kills": 5, "deaths": 2, "assists": 8, "won_map": True},
            {"start_time": 300, "team_name": "New Team", "position": 5,
             "position_source": "DIRECT", "gold_per_min": 450, "xp_per_min": 400,
             "kills": 1, "deaths": 3, "assists": 12, "won_map": False},
            {"start_time": 400, "team_name": "New Team", "position": 5,
             "position_source": "DIRECT", "gold_per_min": 500, "xp_per_min": 420,
             "kills": 1, "deaths": 2, "assists": 14, "won_map": True},
        ]
        summary = _player_summary(history, "New Team", cutoff=500)
        self.assertEqual(summary["primary_position"], 5)
        self.assertEqual(summary["role_switches_90d"], 1)
        self.assertEqual(summary["team_changes_180d"], 1)
        self.assertEqual(summary["post_transfer_games"], 2)
        self.assertAlmostEqual(summary["role_gpm"], 475.0)
        self.assertAlmostEqual(summary["post_transfer_gpm_delta"], -125.0)
        self.assertAlmostEqual(summary["post_transfer_xpm_delta"], -240.0)
        self.assertIsNotNone(summary["post_transfer_kda_delta"])
        self.assertAlmostEqual(summary["post_transfer_win_rate_delta"], -0.5)

    def test_model_never_emits_probability_with_small_dataset(self):
        report = _fit_series_model([], now="2026-12-08T00:00:00Z")
        self.assertEqual(report["model_status"], "COLLECTING_PLAYER_HISTORY")
        self.assertFalse(report["numeric_probabilities_allowed"])
        self.assertIsNone(report["model"])


    def test_focus_team_ids_are_resolved_from_versioned_identity_map(self):
        ids = focus_team_opendota_ids()
        self.assertEqual(ids, {"9823272", "2163"})

    def test_queue_prioritizes_focus_first_maps_then_owner_then_general_then_additional_maps(self):
        rows = [
            {
                "series_key": "general-old", "start_time": 10, "first_match_id": "301",
                "map_rows": [
                    {"match_id": "301"}, {"match_id": "302"},
                ],
            },
            {
                "series_key": "owner-middle", "start_time": 20, "first_match_id": "201",
                "map_rows": [
                    {"match_id": "201", "radiant_team_id": "7119388"}, {"match_id": "202"},
                ],
            },
            {
                "series_key": "liquid-focus", "start_time": 40, "first_match_id": "401",
                "map_rows": [
                    {"match_id": "401", "radiant_team_id": "2163"}, {"match_id": "402"},
                ],
            },
            {
                "series_key": "yandex-focus", "start_time": 30, "first_match_id": "101",
                "map_rows": [
                    {"match_id": "101", "dire_team_id": "9823272"}, {"match_id": "102"},
                ],
            },
        ]
        prioritized = prioritize_owner_top10_series(
            rows,
            owner_team_ids={"9823272", "2163", "7119388"},
        )
        self.assertEqual(
            [row["detail_priority_group"] for row in prioritized],
            ["FOCUS_TEAM", "FOCUS_TEAM", "OWNER_TOP10", "GENERAL"],
        )
        queue, metrics = build_series_detail_queue(
            prioritized,
            observed_match_ids=set(),
            fetch_attempts={},
            now_dt=datetime(2026, 12, 8, tzinfo=timezone.utc),
        )
        self.assertEqual(
            [(row["series_row"]["series_key"], row["stage"]) for row in queue],
            [
                ("yandex-focus", "FIRST_MAP"),
                ("liquid-focus", "FIRST_MAP"),
                ("owner-middle", "FIRST_MAP"),
                ("general-old", "FIRST_MAP"),
                ("yandex-focus", "ADDITIONAL_MAP"),
                ("liquid-focus", "ADDITIONAL_MAP"),
                ("owner-middle", "ADDITIONAL_MAP"),
                ("general-old", "ADDITIONAL_MAP"),
            ],
        )
        self.assertEqual(metrics["first_map_due"], 4)
        self.assertEqual(metrics["additional_map_due"], 4)
        self.assertEqual(metrics["focus_team_first_map_due"], 2)
        self.assertEqual(metrics["owner_top10_first_map_due"], 1)
        self.assertEqual(metrics["general_first_map_due"], 1)

    def test_queue_skips_observed_ids_and_respects_persisted_retry_backoff(self):
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        rows = prioritize_owner_top10_series([
            {
                "series_key": "focus", "start_time": 100, "first_match_id": "101",
                "map_rows": [{"match_id": "101"}, {"match_id": "102"}],
            },
        ], owner_team_ids={"9823272"})
        queue, metrics = build_series_detail_queue(
            rows,
            observed_match_ids={"102"},
            fetch_attempts={
                "101": {"attempts": 2, "retry_after_utc": (now + timedelta(minutes=5)).isoformat()}
            },
            now_dt=now,
        )
        self.assertEqual(queue, [])
        self.assertEqual(metrics["first_map_backoff"], 1)
        self.assertEqual(metrics["additional_map_candidates"], 0)

    def test_transient_meta_classifies_network_errors_without_http_status(self):
        self.assertTrue(_is_retryable_detail_meta({
            "status": "ERROR",
            "error": "URLError: temporary DNS resolution failure",
        }))
        self.assertTrue(_is_retryable_detail_meta({
            "http_status": 429,
            "retry_after_seconds": 30,
        }))
        self.assertFalse(_is_retryable_detail_meta({
            "http_status": 404,
            "error": "HTTP 404",
        }))
        self.assertFalse(_is_retryable_detail_meta({
            "status": "OK",
            "fetched_at_utc": "2026-12-08T12:00:00Z",
        }))

    def test_cloudflare_521_is_retryable_and_honors_retry_after(self):
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        self.assertTrue(_is_retryable_detail_meta({
            "http_status": 521,
            "retry_after_seconds": 120,
        }))
        retry_at = _retry_after_utc(
            3, now, response_meta={"http_status": 521, "retry_after_seconds": 120},
            retryable=True,
        )
        self.assertEqual(datetime.fromisoformat(retry_at), now + timedelta(seconds=120))

    def test_retry_after_honors_provider_429_and_shortens_transient_5xx_backoff(self):
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        throttled = _retry_after_utc(
            4, now, response_meta={"http_status": 429, "retry_after_seconds": 75}
        )
        transient = _retry_after_utc(
            2, now, response_meta={"http_status": 503}
        )
        permanent = _retry_after_utc(1, now)
        self.assertEqual(
            datetime.fromisoformat(throttled),
            now + timedelta(seconds=75),
        )
        self.assertEqual(
            datetime.fromisoformat(transient),
            now + timedelta(seconds=60),
        )
        self.assertEqual(
            datetime.fromisoformat(permanent),
            now + timedelta(days=2),
        )

    def test_observation_state_persists_retry_checkpoint_across_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "historical" / "player_series_observations.json.gz"
            observations = [{"match_id": "101", "series_key": "series-1", "start_time": 100}]
            attempts = {
                "102": {
                    "attempts": 3,
                    "last_attempted_at_utc": "2026-12-08T10:00:00+00:00",
                    "retry_after_utc": "2026-12-08T10:01:00+00:00",
                    "last_error": "HTTP 429",
                    "last_http_status": 429,
                }
            }
            _write_observations(path, observations, attempts)
            loaded_observations, loaded_attempts = _read_observation_state(path)
            self.assertEqual(loaded_observations, observations)
            self.assertEqual(loaded_attempts, attempts)
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                persisted = json.load(stream)
            self.assertEqual(persisted["schema_version"], 2)


    def test_existing_collector_429_is_not_retried_and_backoff_survives_next_cycle(self):
        with tempfile.TemporaryDirectory() as folder:
            now = "2026-12-08T12:00:00Z"
            start = 1796000100
            matches = [
                {
                    "match_id": str(101 + index),
                    "series_id": "7001",
                    "series_type": 1,
                    "leagueid": 9,
                    "start_time": start + index * 10,
                    "radiant_name": "Team Yandex",
                    "dire_name": "Opponent",
                    "radiant_team_id": "9823272",
                    "dire_team_id": "999",
                    "radiant_win": index < 2,
                }
                for index in range(3)
            ]
            existing_failure = {
                "status": "ERROR",
                "requested_match_id": "101",
                "match": None,
                "meta": {
                    "http_status": 429,
                    "retry_after_seconds": 45,
                    "fetched_at_utc": now,
                    "error": "HTTP 429",
                },
            }
            direct_calls = []

            def rate_limited_fetch(match_id):
                direct_calls.append(str(match_id))
                return {
                    "status": "ERROR",
                    "match": None,
                    "meta": {
                        "http_status": 429,
                        "retry_after_seconds": 45,
                        "fetched_at_utc": now,
                        "error": "HTTP 429",
                    },
                }

            first = update_series_model(
                folder,
                matches,
                existing_detail_payloads=[existing_failure],
                match_fetcher=rate_limited_fetch,
                detail_budget=1,
                now=now,
                request_interval_seconds=0,
            )
            self.assertEqual(direct_calls, ["102"])
            self.assertEqual(first["collection"]["existing_detail_attempts_for_series"], 1)
            self.assertEqual(first["collection"]["first_map_queue_backoff"], 1)
            self.assertEqual(first["collection"]["detail_fetches_this_cycle"], 2)

            observations, attempts = _read_observation_state(
                Path(folder) / HISTORY_FILENAME
            )
            self.assertEqual(observations, [])
            self.assertEqual(attempts["101"]["last_http_status"], 429)
            self.assertEqual(attempts["102"]["last_http_status"], 429)
            self.assertEqual(
                parse_datetime(attempts["101"]["retry_after_utc"]),
                parse_datetime(now) + timedelta(seconds=45),
            )

            direct_calls.clear()
            second = update_series_model(
                folder,
                matches,
                match_fetcher=rate_limited_fetch,
                detail_budget=3,
                now=now,
                request_interval_seconds=0,
            )
            # The first map remains blocked, but an additional map can still
            # add historical player observations for future series.
            self.assertEqual(direct_calls, ["103"])
            self.assertEqual(second["collection"]["detail_fetches_this_cycle"], 1)
            self.assertEqual(second["collection"]["first_map_queue_backoff"], 1)
            self.assertEqual(second["collection"]["additional_map_queue_backoff"], 1)

            direct_calls.clear()
            third = update_series_model(
                folder,
                matches,
                match_fetcher=rate_limited_fetch,
                detail_budget=3,
                now=now,
                request_interval_seconds=0,
            )
            self.assertEqual(direct_calls, [])
            self.assertEqual(third["collection"]["detail_fetches_this_cycle"], 0)
            self.assertEqual(third["collection"]["first_map_queue_backoff"], 1)
            self.assertEqual(third["collection"]["additional_map_queue_backoff"], 2)


    def test_boolean_and_infinite_values_are_not_numeric_series_features(self):
        self.assertIsNone(_number(True))
        self.assertIsNone(_number(False))
        self.assertIsNone(_positive_id(True))
        self.assertIsNone(_positive_id(float("inf")))
        self.assertIsNone(_best_of(True))
        self.assertIsNone(_best_of(float("inf")))
        self.assertIsNone(_direct_position({"position": True}))
        self.assertIsNone(_direct_position_field({"position": True}))
        self.assertIsNone(_lane_role({"lane_role": True}))

    def test_boolean_account_id_and_player_slot_are_rejected(self):
        rows = _normalize_players(
            {
                "players": [
                    {"account_id": True, "player_slot": 0},
                    {"account_id": 12, "player_slot": True},
                ]
            },
            {"radiant_name": "Team Alpha", "dire_name": "Team Beta"},
        )
        self.assertEqual(rows, [])

    def test_boolean_series_type_is_not_interpreted_as_bo3(self):
        rows = self._series_maps()
        for row in rows:
            row["series_type"] = True
        selected = select_completed_series(
            rows, now=datetime(2026, 12, 12, tzinfo=timezone.utc)
        )
        self.assertEqual(selected, [])


    def _prediction_report(self, base_weights=None, platt_weights=None):
        return {
            "model_status": "CALIBRATED",
            "numeric_probabilities_allowed": True,
            "model": {
                "base_weights": base_weights if base_weights is not None else [0.0] * (len(FEATURE_NAMES) + 1),
                "platt_weights": platt_weights if platt_weights is not None else [0.0, 1.0],
            },
        }

    def _prediction_observations(self):
        return [
            self._observation("prior-1", "prior-series-1", 100, alpha_gpm=600, beta_gpm=300),
            self._observation("prior-2", "prior-series-2", 200, alpha_gpm=620, beta_gpm=320),
        ]

    def test_series_predictor_requires_distinct_positive_five_player_rosters(self):
        observations = self._prediction_observations()
        valid = dict(
            report=self._prediction_report(),
            team_a_roster=["1", "2", "3", "4", "5"],
            team_b_roster=["6", "7", "8", "9", "10"],
            player_observations=observations,
            team_a="Team Alpha",
            team_b="Team Beta",
            start_time=1000,
        )
        overlap = dict(valid, team_b_roster=["5", "6", "7", "8", "9"])
        invalid_ids = dict(valid, team_a_roster=[True, 2, 3, 4, 5])
        duplicate_ids = dict(valid, team_a_roster=["1", "1", "3", "4", "5"])
        for args in (overlap, invalid_ids, duplicate_ids):
            with self.subTest(roster=args["team_a_roster"], opponent=args["team_b_roster"]):
                result = predict_series_probability(**args)
                self.assertEqual(result["status"], "WAIT_CONFIRMED_FIVE_PLAYER_ROSTERS")
                self.assertIsNone(result["probability"])

    def test_series_predictor_rejects_bad_team_names_and_non_finite_start_time(self):
        args = {
            "report": self._prediction_report(),
            "team_a_roster": ["1", "2", "3", "4", "5"],
            "team_b_roster": ["6", "7", "8", "9", "10"],
            "player_observations": self._prediction_observations(),
            "team_a": "Team Alpha",
            "team_b": "team alpha",
            "start_time": 1000,
        }
        same_team = predict_series_probability(**args)
        self.assertEqual(same_team["status"], "WAIT_INVALID_SERIES_INPUT")
        args["team_b"] = "Team Beta"
        args["start_time"] = float("inf")
        invalid_time = predict_series_probability(**args)
        self.assertEqual(invalid_time["status"], "WAIT_INVALID_SERIES_INPUT")
        self.assertIsNone(invalid_time["probability"])

    def test_series_predictor_ignores_malformed_history_rows_and_future_rows(self):
        observations = [
            None,
            "not-a-row",
            {"start_time": float("nan"), "players": self._observation("bad", "bad", 10)["players"]},
            {"start_time": "invalid", "players": []},
        ] + self._prediction_observations() + [
            self._observation("future", "future", 1100, alpha_gpm=9999, beta_gpm=1)
        ]
        result = predict_series_probability(
            self._prediction_report(),
            ["1", "2", "3", "4", "5"],
            ["6", "7", "8", "9", "10"],
            observations,
            "Team Alpha",
            "Team Beta",
            1000,
        )
        self.assertEqual(result["status"], "CALIBRATED")
        self.assertAlmostEqual(
            result["team_a_win_probability"] + result["team_b_win_probability"],
            1.0,
            places=5,
        )

    def test_series_predictor_rejects_non_finite_model_weights(self):
        observations = self._prediction_observations()
        base = [0.0] * (len(FEATURE_NAMES) + 1)
        base[1] = float("nan")
        result = predict_series_probability(
            self._prediction_report(base_weights=base),
            ["1", "2", "3", "4", "5"],
            ["6", "7", "8", "9", "10"],
            observations,
            "Team Alpha",
            "Team Beta",
            1000,
        )
        self.assertEqual(result["status"], "WAIT_INVALID_SERIES_MODEL")
        self.assertIsNone(result["probability"])


    def test_build_series_examples_ignores_malformed_persisted_observations(self):
        series = select_completed_series(self._series_maps(), now="1970-01-02T00:00:00Z")
        bad_rows = [
            None,
            "not-an-observation",
            {
                "match_id": "101",
                "series_key": series[0]["series_key"],
                "start_time": float("inf"),
                "players": [],
            },
        ]
        examples, skipped = build_series_examples(series, bad_rows)
        self.assertEqual(examples, [])
        self.assertGreaterEqual(skipped.get("FIRST_MAP_DETAILS_NOT_COLLECTED", 0), 1)

    def test_build_series_examples_rejects_conflicting_duplicate_match_observations(self):
        series_rows = []
        observations = []
        for sequence in range(3):
            start = 100 + sequence * 100
            key = f"1:{sequence + 1}:team alpha:team beta"
            match_id = str(sequence + 1)
            series_rows.append({
                "series_key": key,
                "series_id": str(sequence + 1),
                "start_time": start,
                "radiant_name": "Team Alpha",
                "dire_name": "Team Beta",
                "first_match_id": match_id,
                "winner_team": "Team Alpha",
            })
            observations.append(self._observation(match_id, key, start))

        conflicting_duplicate = self._observation(
            "3", "1:3:team alpha:team beta", 300
        )
        for player in conflicting_duplicate["players"]:
            player["team_name"] = (
                "Team Beta" if player["team_name"] == "Team Alpha" else "Team Alpha"
            )
        observations.append(conflicting_duplicate)

        examples, skipped = build_series_examples(series_rows, observations)

        self.assertEqual(examples, [])
        self.assertEqual(skipped.get("CONFLICTING_DUPLICATE_OBSERVATION_MATCH_ID"), 1)

        single_examples, _ = build_series_examples(series_rows, observations[:-1])
        duplicate_examples, duplicate_skipped = build_series_examples(
            series_rows,
            observations[:-1] + [self._observation(
                "3", "1:3:team alpha:team beta", 300
            )],
        )
        self.assertEqual(duplicate_examples, single_examples)
        self.assertNotIn(
            "CONFLICTING_DUPLICATE_OBSERVATION_MATCH_ID", duplicate_skipped
        )

    def test_build_series_examples_sanitizes_malformed_players_and_non_finite_stats(self):
        series = select_completed_series(self._series_maps(), now="1970-01-02T00:00:00Z")
        observation = self._observation(
            series[0]["first_match_id"], series[0]["series_key"], series[0]["start_time"]
        )
        observation["players"][0]["gold_per_min"] = float("nan")
        observation["players"][1]["kills"] = float("inf")
        observation["players"][2]["position_source"] = []
        observation["players"].extend([None, "bad-player", {"account_id": True, "team_name": "Team Alpha"}])
        examples, skipped = build_series_examples(series, [observation])
        self.assertEqual(examples, [])
        self.assertGreaterEqual(skipped.get("NO_PRIOR_PLAYER_HISTORY_WARMUP", 0), 1)

    def test_series_model_fit_rejects_malformed_or_non_finite_training_examples(self):
        good = {
            "start_time": 1000,
            "team_a_won": 1,
            "features": [0.0] * len(FEATURE_NAMES),
            "match_id": "100",
        }
        bad_examples = []
        bad_nan = dict(good, features=[float("nan")] + [0.0] * (len(FEATURE_NAMES) - 1))
        bad_label = dict(good, team_a_won=2)
        bad_time = dict(good, start_time=float("inf"))
        for bad in (bad_nan, bad_label, bad_time, None):
            report = _fit_series_model([good, bad], now="1970-01-02T00:00:00Z")
            self.assertEqual(report["model_status"], "INVALID_TRAINING_DATA")
            self.assertFalse(report["numeric_probabilities_allowed"])
            self.assertIsNone(report["model"])
            bad_examples.append(report["blockers"][0])
        self.assertEqual(len(bad_examples), 4)


    def test_completed_series_selection_excludes_future_dated_series(self):
        current = self._series_maps()
        future = []
        for index, row in enumerate(self._series_maps()):
            future.append({
                **row,
                "match_id": f"future-{index}",
                "series_id": "88",
                "start_time": 1000 + index * 10,
            })
        selected = select_completed_series(
            current + future, now=200, lookback_days=365
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["series_id"], "77")
        self.assertEqual([row["match_id"] for row in selected[0]["map_rows"]], ["101", "102", "103"])

    def test_completed_series_selection_rejects_invalid_lookback_policy(self):
        for value in (True, 0, -1, float("inf"), float("nan"), "invalid"):
            with self.subTest(lookback_days=value):
                self.assertEqual(
                    select_completed_series(self._series_maps(), now=200, lookback_days=value),
                    [],
                )

    def test_persisted_observation_deduplicates_player_ids_and_drops_cross_team_conflicts(self):
        observation = self._observation("101", "77", 100)
        duplicate_same_team = dict(observation["players"][0])
        conflicting_team = dict(observation["players"][5], team_name="Team Alpha")
        observation["players"].extend([duplicate_same_team, conflicting_team])
        cleaned = _clean_series_model_observation(observation)
        self.assertIsNotNone(cleaned)
        ids = [row["account_id"] for row in cleaned["players"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("1", ids)
        self.assertNotIn("6", ids)
        self.assertEqual(cleaned["duplicate_account_ids_removed"], 2)
        self.assertEqual(len(ids), 9)

    def test_series_model_fit_rejects_future_training_examples(self):
        now = "2026-12-10T00:00:00Z"
        now_dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
        future_example = {
            "start_time": int(now_dt.timestamp()) + 60,
            "team_a_won": 1,
            "features": [0.0] * len(FEATURE_NAMES),
            "match_id": "future-1",
        }
        report = _fit_series_model([future_example], now=now)
        self.assertEqual(report["model_status"], "INVALID_TRAINING_DATA")
        self.assertFalse(report["numeric_probabilities_allowed"])
        self.assertIsNone(report["model"])

if __name__ == "__main__":
    unittest.main()
