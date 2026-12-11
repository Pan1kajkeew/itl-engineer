from __future__ import annotations

import traceback

import hashlib
import json
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .analysis import analyze_fixtures
from .checkpoints import GAME_CHECKPOINT_MINUTES
from .fixtures import upcoming_fixtures
from .identity import canonical_team, set_model_top_teams, tracked_team_names
from .live import tracked_live_games
from .providers.opendota import fetch_live, fetch_pro_matches, fetch_recent_target_details
from .providers.quota import quota_report
from .reconcile import build_fixture_map_candidates, build_live_map_links, build_map_records
from .store import Store
from .scheduler_health import FALLBACK_DISPATCH_EVENT, build_scheduler_health
from .scheduler_remote import fetch_authoritative_scheduler_health
from .schedule import sync_pandascore_fixtures
from .team_universe import refresh_top_teams, select_rotating_detail_teams
from .historical_calibration import update_from_recent_pro_matches
from .series_model import update_series_model_from_history, opendota_series_detail_excluded_ids
from .map_forecast import build_confirmed_live_map_baselines
from .source_freshness import enrich_source_health
from .collector_deadline import (
    CollectorDeadline, emit_collector_event, reset_current_deadline,
    set_current_deadline,
)


def _build_runtime_scheduler_health(store, captured_at, environ=None):
    """Combine the local run identity with authoritative native/fallback Actions history."""
    env = os.environ if environ is None else environ
    event = str(env.get("GITHUB_EVENT_NAME") or "").strip().lower()
    action = str(env.get("GITHUB_EVENT_ACTION") or "").strip()
    local = build_scheduler_health(store, captured_at, environ=env)
    is_cadence_run = event == "schedule" or (
        event == "repository_dispatch" and action == FALLBACK_DISPATCH_EVENT
    )

    # GitHub Actions always supplies GITHUB_TOKEN in the production collector.
    # Avoid network calls in local/dev runs without credentials; keep effective
    # cadence from restored SQLite and mark the separate trigger diagnostics UNKNOWN.
    if is_cadence_run and not (
        str(env.get("DOTA2_SCHEDULER_GITHUB_TOKEN") or env.get("GITHUB_TOKEN") or "").strip()
    ):
        local.update({
            "native_schedule_status": "UNKNOWN",
            "fallback_dispatch_status": "UNKNOWN",
            "remote_lookup_status": "SKIPPED_NO_TOKEN",
            "scheduler_diagnostics_source": "LOCAL_ENCRYPTED_RUNTIME_STATE",
        })
        return local

    remote = fetch_authoritative_scheduler_health(now=captured_at, environ=env)
    if remote.get("remote_lookup_status") in {"OK", "CACHED"}:
        # Remote history provides separate native cron/fallback health. Current
        # run metadata still comes from this exact runner invocation.
        for key in (
            "observed_trigger", "observed_trigger_action",
            "current_run_is_schedule", "current_run_is_fallback",
            "current_run_id", "current_run_number",
            "expected_interval_seconds", "grace_intervals", "stale_after_seconds",
        ):
            if key in local:
                remote[key] = local[key]
        remote["last_successful_trigger_event"] = remote.get("last_successful_run_event")
        remote["last_successful_trigger_action"] = (
            FALLBACK_DISPATCH_EVENT
            if remote.get("last_successful_run_event") == "repository_dispatch"
            else None
        )
        remote["scheduler_diagnostics_source"] = "GITHUB_ACTIONS_WORKFLOW_RUNS"
        return remote

    # If GitHub's history API is unavailable, retain the last successful
    # encrypted-state heartbeat for effective cadence, but fail closed for the
    # native-vs-fallback split rather than fabricating either status.
    local.update({
        "native_schedule_status": remote.get("native_schedule_status", "UNKNOWN"),
        "fallback_dispatch_status": remote.get("fallback_dispatch_status", "UNKNOWN"),
        "remote_lookup_status": remote.get("remote_lookup_status", "ERROR"),
        "remote_error_type": remote.get("remote_error_type"),
        "scheduler_diagnostics_source": "LOCAL_ENCRYPTED_RUNTIME_STATE_FALLBACK",
    })
    return local




def _provider_response_health(response):
    payload = response if isinstance(response, dict) else {}
    records = payload.get("matches")
    try:
        record_count = len(records) if records is not None else 0
    except TypeError:
        record_count = 0
    return {
        "status": payload.get("status", "UNKNOWN"),
        "meta": payload.get("meta"),
        "records_received": record_count,
    }


def _build_collector_health(store, captured_at, environ, pro_response, live_response):
    """Build provider and scheduler health side by side from independent signals."""
    return {
        "scheduler": _build_runtime_scheduler_health(store, captured_at, environ),
        "providers": {
            "OpenDotaProMatches": _provider_response_health(pro_response),
            "OpenDotaLive": _provider_response_health(live_response),
        },
    }


def _series_collection_error(exc):
    """Expose a bounded exception detail so runtime failures can be diagnosed."""
    error_type = type(exc).__name__
    error_message = str(exc).strip() or repr(exc)
    return {
        "model_status": "COLLECTION_ERROR",
        "numeric_probabilities_allowed": False,
        "sample_counts": {},
        "collection": {},
        "blockers": [
            f"Series history cycle failed: {error_type}: {error_message[:160]}"
        ],
        "error": {
            "type": error_type,
            "message": error_message[:240],
        },
        "bookmaker_data_used": False,
    }


def _team_history(matches):
    result, seen = [], set()
    for match in matches:
        match_id = match.get("match_id")
        if match_id is None or str(match_id) in seen:
            continue
        seen.add(str(match_id))
        radiant = match.get("radiant_name") or match.get("radiant_team")
        dire = match.get("dire_name") or match.get("dire_team")
        if canonical_team(radiant) or canonical_team(dire):
            result.append(match)
    return result


def _historical_top10_rows(calibration_report):
    """Return compact, auditable diagnostics for the calibrated historical Top-10."""
    coverage = (
        calibration_report.get("team_coverage")
        if isinstance(calibration_report, dict) else None
    )
    source_rows = coverage.get("teams") if isinstance(coverage, dict) else []
    result = []
    for row in source_rows if isinstance(source_rows, list) else []:
        if not isinstance(row, dict) or not str(row.get("name") or "").strip():
            continue
        metrics = row.get("holdout_metrics") or {}
        result.append({
            "rank": row.get("rank"),
            "team_id": str(row.get("team_id")) if row.get("team_id") is not None else None,
            "name": str(row.get("name")).strip(),
            "activity_status": row.get("activity_status"),
            "history_maps_lookback": row.get("history_maps_lookback"),
            "holdout_maps": row.get("holdout_maps"),
            "diagnostic_status": row.get("status"),
            "individual_calibrator_trained": bool(row.get("individual_calibrator_trained", False)),
            "holdout_metrics": {
                key: metrics.get(key)
                for key in ("accuracy_at_50pct", "brier_score", "log_loss", "ece_5_bins")
                if metrics.get(key) is not None
            },
        })
    return result


def _load_saved_historical_top10(data_dir=None):
    """Restore the previous calibrated Top-10 aliases before live-map matching."""
    root = Path(data_dir or os.getenv("DATA_DIR", "data/runtime"))
    report_path = root / "calibration" / "report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if (
        report.get("model_status") != "CALIBRATED"
        or report.get("numeric_probabilities_allowed") is not True
    ):
        return []
    return _historical_top10_rows(report)


def _compact_match_detail(payload):
    if not isinstance(payload, dict):
        return None
    player_keys = (
        "account_id", "personaname", "name", "hero_id", "player_slot",
        "kills", "deaths", "assists", "gold_per_min", "xp_per_min",
        "last_hits", "denies", "net_worth", "hero_damage", "tower_damage",
        "gold_spent", "item_0", "item_1", "item_2", "item_3", "item_4",
        "item_5", "lane_role", "is_roaming", "purchase_log",
    )
    players = []
    for player in payload.get("players") or []:
        if isinstance(player, dict):
            players.append({k: player.get(k) for k in player_keys if k in player})
    return {
        "match_id": str(payload.get("match_id")) if payload.get("match_id") is not None else None,
        "start_time": payload.get("start_time"),
        "duration": payload.get("duration"),
        "patch": payload.get("patch"),
        "leagueid": payload.get("leagueid"),
        "league_name": payload.get("league_name"),
        "radiant_name": payload.get("radiant_name"),
        "dire_name": payload.get("dire_name"),
        "radiant_win": payload.get("radiant_win"),
        "radiant_score": payload.get("radiant_score"),
        "dire_score": payload.get("dire_score"),
        "series_id": payload.get("series_id"),
        "series_type": payload.get("series_type"),
        "picks_bans": payload.get("picks_bans"),
        "players": players,
    }


class SnapshotCollector:
    def __init__(self):
        self.output_dir = Path(os.getenv("OUTPUT_DIR", "dota2/output"))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.stale_after = int(os.getenv("SOURCE_STALE_SECONDS", "60"))
        self.detail_limit = min(max(int(os.getenv("POSTMATCH_DETAIL_LIMIT", "8")), 0), 8)
        self.store = Store()

    def build(self):
        """Run one snapshot under a single monotonic execution deadline."""
        deadline = CollectorDeadline.create()
        token = set_current_deadline(deadline)
        emit_collector_event(
            "deadline_created",
            budget_seconds=round(deadline.remaining, 3),
        )
        outcome = "completed"
        try:
            result = self._build_with_deadline()
            if deadline.exhausted:
                outcome = "completed_after_deadline"
            return result
        except BaseException:
            outcome = "cancelled_or_failed"
            raise
        finally:
            emit_collector_event(
                "collector_completed",
                outcome=outcome,
                duration_seconds=round(deadline.elapsed, 3),
                deadline_remaining_seconds=round(deadline.remaining, 3),
            )
            reset_current_deadline(token)

    def _build_with_deadline(self):
        # Refresh the OpenDota Top 150 directory before resolving match identities.
        # The cached directory avoids calling /teams on every five-minute snapshot.
        team_universe = refresh_top_teams(self.store)
        top_teams = team_universe.get("teams") or []
        # Restore the historical Top-10 aliases from the calibrated report. This
        # roster is separate from the current OpenDota Top-150 directory.
        stored_historical_top10 = _load_saved_historical_top10(
            os.getenv("DATA_DIR", "data/runtime")
        )
        if stored_historical_top10:
            set_model_top_teams(stored_historical_top10)
        pro = fetch_pro_matches(limit=1000)
        live_source = fetch_live()
        # Capture the wall-clock timestamp after the live response has arrived.
        # This prevents valid upstream update_time values being classified as future.
        captured = datetime.now(timezone.utc).isoformat()
        collector_health = _build_collector_health(
            self.store,
            captured,
            os.environ,
            pro,
            live_source,
        )
        scheduler_health = collector_health["scheduler"]
        provider_health = collector_health["providers"]
        history = _team_history(pro.get("matches", []))
        maps = build_map_records(history)
        team_id_to_name = {
            str(row["team_id"]): row["name"]
            for row in top_teams
            if row.get("team_id") and row.get("name")
        }
        # Keep IDs for all recently observed pro teams too, not only the Top 150.
        for match in pro.get("matches", []):
            for side in ("radiant", "dire"):
                team_id = match.get(f"{side}_team_id")
                team_name = match.get(f"{side}_name") or match.get(f"{side}_team")
                if isinstance(team_name, dict):
                    team_name = team_name.get("name")
                if team_id is not None and team_name:
                    team_id_to_name[str(team_id)] = team_name
        if team_id_to_name:
            self.store.set_state("opendota_team_id_to_name", team_id_to_name)
        schedule_sync = sync_pandascore_fixtures()
        fixtures = upcoming_fixtures(hours=72)
        # Elo/form are computed from the full /proMatches sample so untracked
        # opponents are rated from their other games too. Map reconciliation
        # remains restricted to matches involving a tracked team.
        all_pro_matches = pro.get("matches", [])
        calibration_report = update_from_recent_pro_matches(
            os.getenv("DATA_DIR", "data/runtime"),
            all_pro_matches,
            store=self.store,
            now=captured,
        )
        historical_top10 = _historical_top10_rows(calibration_report)
        if historical_top10:
            set_model_top_teams(historical_top10)
        elif stored_historical_top10:
            historical_top10 = stored_historical_top10
        live_games = tracked_live_games(
            live_source, captured, self.stale_after, team_id_to_name
        )
        live_links = build_live_map_links(live_games, maps)
        fixture_candidates = build_fixture_map_candidates(fixtures, maps)
        map_probability_forecasts = build_confirmed_live_map_baselines(
            live_games,
            calibration_report,
            stale_after=self.stale_after,
        )
        calibrated_map_forecasts = [
            row for row in map_probability_forecasts
            if row.get("status") == "CALIBRATED"
            and row.get("radiant_win_probability") is not None
            and row.get("dire_win_probability") is not None
        ]
        team_analysis = analyze_fixtures(
            all_pro_matches,
            fixtures,
            captured_at=captured,
            history_source_status=pro.get("status", "UNKNOWN"),
            schedule_source_status=schedule_sync.get("status", "UNKNOWN"),
        )

        fixture_priority = list(dict.fromkeys(
            str(team).strip()
            for fixture in fixtures
            for team in (fixture.get("teams") or [])
            if str(team or "").strip()
        ))
        remaining_detail_slots = max(0, self.detail_limit - len(fixture_priority))
        rotation_cursor = int(self.store.get_state("top150_detail_cursor", 0) or 0)
        rotating_teams, next_rotation_cursor = select_rotating_detail_teams(
            top_teams,
            cursor=rotation_cursor,
            limit=min(3, remaining_detail_slots),
        )
        if rotating_teams:
            self.store.set_state("top150_detail_cursor", next_rotation_cursor)
        detail_priority_teams = [*fixture_priority, *rotating_teams]
        already_enriched_match_ids = self.store.opendota_match_detail_excluded_ids(captured)
        already_enriched_match_ids.update(
            opendota_series_detail_excluded_ids(
                os.getenv("DATA_DIR", "data/runtime"), captured
            )
        )
        detail_payloads = (
            fetch_recent_target_details(
                history,
                self.detail_limit,
                priority_teams=detail_priority_teams,
                exclude_match_ids=already_enriched_match_ids,
            )
            if pro.get("status") == "OK" else []
        )
        # Persist only exact-ID successful payloads. Errors, empty responses and
        # provider ID mismatches remain eligible for retry/backoff in the series queue.
        for record in detail_payloads:
            match = record.get("match") if isinstance(record, dict) else None
            requested_id = str((record or {}).get("requested_match_id") or "").strip()
            returned_id = str((match or {}).get("match_id") or "").strip()
            if not requested_id:
                continue
            meta = record.get("meta") if isinstance(record.get("meta"), dict) else {}
            fetched_at = meta.get("fetched_at_utc") or captured
            if record.get("status") == "OK" and returned_id == requested_id:
                payload_hash = hashlib.sha256(
                    json.dumps(match, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                ).hexdigest()
                self.store.mark_opendota_match_detail_fetched(
                    requested_id, fetched_at, payload_hash
                )
            else:
                # A throttled or transiently unavailable ID must not be retried
                # on every five-minute cycle. Honor Retry-After when supplied.
                http_status = int(meta.get("http_status") or 0)
                if http_status == 429:
                    delay_seconds = max(30, min(3600, int(meta.get("retry_after_seconds") or 300)))
                elif http_status == 521:
                    delay_seconds = max(30, min(3600, int(meta.get("retry_after_seconds") or 120)))
                elif http_status in {408, 425, 500, 502, 503, 504}:
                    delay_seconds = 300
                else:
                    delay_seconds = 21600
                attempted_dt = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
                retry_after = (attempted_dt + timedelta(seconds=delay_seconds)).isoformat()
                self.store.mark_opendota_match_detail_failed(
                    requested_id, fetched_at, retry_after
                )
        try:
            series_calibration_report = update_series_model_from_history(
                os.getenv("DATA_DIR", "data/runtime"),
                existing_detail_payloads=detail_payloads,
                detail_budget=int(os.getenv("SERIES_DETAIL_BUDGET_PER_CYCLE", "4")),
                now=captured,
            )
        except Exception as series_exc:
            series_calibration_report = _series_collection_error(series_exc)
            print(
                "SERIES HISTORY COLLECTION ERROR: "
                f"{series_calibration_report['error']['type']}: "
                f"{series_calibration_report['error']['message']}"
            )
            print("SERIES HISTORY TRACEBACK:\\n" + traceback.format_exc())

        details = []
        for record in detail_payloads:
            details.append({
                "status": record.get("status"),
                "meta": record.get("meta"),
                "match": _compact_match_detail(record.get("match")),
            })
        detail_successful = sum(record.get("status") == "OK" for record in detail_payloads)
        detail_requested = len(detail_payloads)
        try:
            request_budget_report = quota_report()
        except Exception as budget_exc:
            request_budget_report = {
                "status": "UNAVAILABLE",
                "error_category": type(budget_exc).__name__,
            }
        detail_fetch_times = [
            str((record.get("meta") or {}).get("fetched_at_utc"))
            for record in detail_payloads
            if (record.get("meta") or {}).get("fetched_at_utc")
        ]
        detail_fetched_at = max(detail_fetch_times) if detail_fetch_times else None
        if detail_requested == 0:
            detail_response_status = "NOT_REQUESTED"
        elif detail_successful == detail_requested:
            detail_response_status = "OK"
        elif detail_successful > 0:
            detail_response_status = "PARTIAL"
        else:
            detail_response_status = "ERROR"

        snapshot = {
            "schema_version": 3,
            "snapshot_id": str(uuid4()),
            "report_type": "DOTA2_TEAM_INTELLIGENCE_SNAPSHOT",
            "captured_at_utc": captured,
            "scheduler_health": scheduler_health,
            "timezone": "UTC",
            "target_teams": tracked_team_names(),
            "top_150_teams": top_teams,
            "top150_detail_rotation": {
                "cursor_before": rotation_cursor,
                "cursor_after": next_rotation_cursor,
                "selected_teams": rotating_teams,
                "max_rotating_teams_per_snapshot": 3,
                "active_only": True,
            },
            "team_universe": {
                key: value for key, value in team_universe.items() if key != "teams"
            },
            "historical_top10_teams": historical_top10,
            "owner_top10_team_coverage": calibration_report.get("owner_team_coverage") or {},
            "series_calibration_model": {
                "status": series_calibration_report.get("model_status", "NOT_INITIALIZED"),
                "numeric_probabilities_allowed": series_calibration_report.get("numeric_probabilities_allowed", False),
                "trained_at_utc": series_calibration_report.get("trained_at_utc"),
                "sample_counts": series_calibration_report.get("sample_counts", {}),
                "collection": series_calibration_report.get("collection", {}),
                "blockers": series_calibration_report.get("blockers", []),
                "model_type": "HISTORICAL_PLAYER_ROSTER_SERIES_WINNER",
                "bookmaker_data_used": False,
            },
            "calibration_model": {
                "status": calibration_report.get("model_status", "NOT_INITIALIZED"),
                "trained_at_utc": calibration_report.get("trained_at_utc"),
                "numeric_probabilities_allowed": calibration_report.get("numeric_probabilities_allowed", False),
                "history_complete": calibration_report.get("history_complete", False),
                "team_scope_count": len(historical_top10),
                "team_scope": "ONE_SHARED_GLOBAL_MAP_MODEL_WITH_TOP_10_HOLDOUT_DIAGNOSTICS",
                "owner_top10_scope_count": (
                    (calibration_report.get("owner_team_coverage") or {}).get("top_n_requested", 0)
                ),
                "owner_top10_holdout_diagnostics": True,
                "individual_team_models": 0,
            },
            "bookmaker_data_used": False,
            "provider_budgets": {"OpenDota": request_budget_report},
            "market_benchmark": {
                "enabled": False,
                "providers": [],
                "role": "DISABLED_BY_POLICY",
                "used_by_model": False,
                "reason": "Bookmaker sources, odds and market probabilities are excluded from Dota2ty.",
            },
            "source_policy": {
                "bookmaker_sources_allowed": False,
                "bookmaker_model_inputs_allowed": False,
                "bookmaker_benchmark_allowed": False,
                "sources": ["OpenDotaProMatches", "OpenDotaLive", "OpenDotaMatchDetails", "PandaScoreFixturesOnly"],
                "future_schedule_policy": "PandaScore fixtures and user-supplied UTC fixtures; PandaScore is not a map-statistics or prediction source.",
            },
            "source_health": {
                "OpenDotaTeams": {
                    "status": team_universe.get("status"),
                    "source": team_universe.get("source"),
                    "cache": team_universe.get("cache"),
                    "fetched_at_utc": team_universe.get("fetched_at_utc"),
                    "cache_age_seconds": team_universe.get("cache_age_seconds"),
                    "returned_count": team_universe.get("returned_count", 0),
                },
                "OpenDotaProMatches": provider_health["OpenDotaProMatches"],
                "HistoricalSeriesModel": {
                    "status": series_calibration_report.get("model_status"),
                    "sample_counts": series_calibration_report.get("sample_counts", {}),
                    "collection": series_calibration_report.get("collection", {}),
                    "blockers": series_calibration_report.get("blockers", []),
                },
                "HistoricalCalibration": {
                    "status": calibration_report.get("model_status"),
                    "new_maps_added_this_cycle": calibration_report.get("new_maps_added_this_cycle", 0),
                    "new_maps_since_last_fit": calibration_report.get("new_maps_since_last_fit", 0),
                    "refit_triggered": calibration_report.get("refit_triggered", False),
                    "sample_counts": calibration_report.get("sample_counts", {}),
                },
                "OpenDotaLive": provider_health["OpenDotaLive"],
                "PandaScoreSchedule": schedule_sync,
                "GitHubActionsScheduler": scheduler_health,
                "OpenDotaRequestBudget": request_budget_report,
                "OpenDotaMatchDetails": {
                    "status": detail_response_status,
                    "fetched_at_utc": detail_fetched_at,
                    "requested": detail_requested,
                    "successful": detail_successful,
                    "priority_teams": detail_priority_teams,
                },
            },
            "series_fixtures": fixtures,
            "map_records": maps,
            "live_games": live_games,
            "live_map_links": live_links,
            "fixture_map_candidates": fixture_candidates,
            "post_match_details": details,
            "team_analysis": team_analysis,
            "checkpoint_policy_minutes": list(GAME_CHECKPOINT_MINUTES),
            "calibration": calibration_report,
            "map_probability_forecasts": map_probability_forecasts,
            "forecast": {
                "model_status": (
                    "MAP_CALIBRATED_SERIES_AND_LIVE_NOT_CALIBRATED"
                    if calibration_report.get("model_status") == "CALIBRATED"
                    else "NOT_CALIBRATED"
                ),
                "series_model_status": series_calibration_report.get("model_status", "NOT_INITIALIZED"),
                "series_numeric_probabilities_allowed": series_calibration_report.get("numeric_probabilities_allowed", False),
                "series_sample_counts": series_calibration_report.get("sample_counts", {}),
                "series_forecast": (
                    "WAIT_FOR_CONFIRMED_FIVE_PLAYER_ROSTERS"
                    if series_calibration_report.get("numeric_probabilities_allowed") is True
                    else "COLLECT_HISTORICAL_PLAYER_AND_ROSTER_EVIDENCE"
                ),
                "live_probability_model_status": "NOT_CALIBRATED",
                "map_calibration_status": calibration_report.get("model_status", "NOT_INITIALIZED"),
                "map_numeric_probabilities_allowed": calibration_report.get("numeric_probabilities_allowed", False),
                "numeric_probabilities_emitted": bool(calibrated_map_forecasts),
                "map_probability_forecast_count": len(calibrated_map_forecasts),
                "map_forecast_record_count": len(map_probability_forecasts),
                "historical_top10_team_count": len(historical_top10),
                "historical_top10_team_names": [row["name"] for row in historical_top10],
                "map_model_scope": "ONE_SHARED_GLOBAL_MAP_MODEL_WITH_TOP_10_HOLDOUT_DIAGNOSTICS",
                "series_forecast": "DIRECTIONAL_SCREEN_ONLY",
                "map_forecast": (
                    "PREMATCH_BASELINE_AVAILABLE_FOR_CONFIRMED_LIVE_MAPS"
                    if calibrated_map_forecasts
                    else "WAIT_FOR_CONFIRMED_LIVE_MAP_AND_TEAM_HISTORY"
                ),
                "reason": (
                    "The emitted map probability is a calibrated pre-match team-form baseline for an exact, fresh OpenDota live map ID. "
                    "It does not use draft, current kills, net worth or game clock, and must not be interpreted as a live in-game probability. "
                    "The series model is calibrated separately on completed BO3/BO5 series and player-roster evidence. A current series probability still requires a confirmed five-player roster for each team. The live-state model remains NOT_CALIBRATED; all betting decisions remain separately gated."
                ),
            },
            "decision": {
                **team_analysis.get("decision", {}),
                "current_map": team_analysis.get("map_decision", {}).get("decision", "WAIT"),
                "map_recommended_team": team_analysis.get("map_decision", {}).get("recommended_team"),
                "reason": [
                    team_analysis.get("decision", {}).get("reason", "No current series recommendation."),
                    "Live recommendations require FRESH source data no older than 60 seconds.",
                    "The map probability, when present, is a pre-match baseline only; it is not a live-state or series probability.",
                    "No bookmaker data is used.",
                ],
            },
            "data_quality": {
                "tracked_history_maps": len(maps),
                "tracked_team_count": len(tracked_team_names()),
                "top150_team_count": len(top_teams),
                "top150_active_count": team_universe.get("active_count", 0),
                "top150_inactive_count": team_universe.get("inactive_count", 0),
                "live_games": len(live_games),
                "live_fresh": sum(x.get("freshness") == "FRESH" for x in live_games),
                "live_stale": sum(x.get("freshness") == "STALE" for x in live_games),
                "live_unknown_freshness": sum(x.get("freshness") == "UNKNOWN" for x in live_games),
                "map_grade_counts": dict(Counter(x.get("quality_grade", "C") for x in maps)),
                "live_link_grade_counts": dict(Counter(x.get("quality_grade", "C") for x in live_links)),
                "fixture_map_links_are_candidates_only": True,
            },
        }

        from .collector_deadline import current_deadline
        active_deadline = current_deadline()
        if active_deadline is not None:
            snapshot["collector_execution"] = {
                "deadline_status": "EXHAUSTED" if active_deadline.exhausted else "WITHIN_BUDGET",
                "duration_seconds": round(active_deadline.elapsed, 3),
                "remaining_seconds": round(active_deadline.remaining, 3),
                "deadline_budget_seconds": round(active_deadline.deadline_at - active_deadline.started_at, 3),
            }

        # Store a normalized per-source freshness contract in each snapshot.
        # API and Telegram recalculate the same contract at request time.
        snapshot["source_health"] = enrich_source_health(
            snapshot["source_health"],
            now=datetime.now(timezone.utc),
        )

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = self.output_dir / f"snapshot_{stamp}.json"
        text = json.dumps(snapshot, ensure_ascii=False, indent=2)
        path.write_text(text, encoding="utf-8")
        (self.output_dir / "latest.json").write_text(text, encoding="utf-8")
        self.store.save_snapshot(snapshot, str(path))
        self.store.prune_history(snapshot_limit=int(os.getenv("SNAPSHOT_DB_RETENTION", "288")))
        self._prune_output_history()
        return snapshot, path

    def _prune_output_history(self):
        """Keep latest.json, a rolling snapshot window and bounded event archives."""
        snapshot_limit = max(24, int(os.getenv("SNAPSHOT_FILE_RETENTION", "288")))
        snapshots = sorted(
            self.output_dir.glob("snapshot_*.json"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for obsolete in snapshots[snapshot_limit:]:
            try:
                obsolete.unlink()
            except OSError as exc:
                print("Snapshot retention cleanup failed:", type(exc).__name__)

        retention_days = max(2, int(os.getenv("OUTPUT_RETENTION_DAYS", "14")))
        cutoff = datetime.now(timezone.utc).timestamp() - retention_days * 86400
        for group in ("live", "prematch", "prematch_maps", "maps", "bundles"):
            folder = self.output_dir / group
            if not folder.is_dir():
                continue
            for item in folder.iterdir():
                if not item.is_file():
                    continue
                try:
                    if item.stat().st_mtime < cutoff:
                        item.unlink()
                except OSError as exc:
                    print("Output retention cleanup failed:", type(exc).__name__)


if __name__ == "__main__":
    snapshot, path = SnapshotCollector().build()
    print("Snapshot:", path)
    print("Maps:", len(snapshot["map_records"]))
    print("Live games:", len(snapshot["live_games"]))
    print("Fixtures:", len(snapshot["series_fixtures"]))
    print("Post-match detail rows:", len(snapshot["post_match_details"]))
    print("Decision:", snapshot["decision"])
