from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from .checkpoints import due_game_checkpoints, pre_match_checkpoint
from .collector import SnapshotCollector
from .fixtures import read_fixtures
from .quality import parse_time
from .live import tracked_live_games
from .live_engine import assess_live_game, MAX_CONFIRMATION_GAP_SECONDS
from .providers.opendota import fetch_live, fetch_pro_matches
from .store import Store
from .access import authorized_chat_ids

DEFAULT_INTERVAL = 30


def _delivery_chats(fallback=None):
    try:
        current = authorized_chat_ids()
        return current if current else list(fallback or [])
    except Exception:
        return list(fallback or [])


def _write_checkpoint(game, checkpoint, lag, source_meta):
    captured = datetime.now(timezone.utc).isoformat()
    payload = {
        "schema_version": 1,
        "report_type": "DOTA2_LIVE_MAP_CHECKPOINT",
        "captured_at_utc": captured,
        "source": "OpenDotaLive",
        "source_fetched_at_utc": (source_meta or {}).get("fetched_at_utc"),
        "source_updated_at": game.get("source_updated_at"),
        "data_age_seconds": game.get("data_age_seconds"),
        "source_delay_seconds": game.get("source_delay_seconds"),
        "freshness": game.get("freshness"),
        "match_id": game.get("match_id"),
        "map_id": game.get("map_id"),
        "map_number": game.get("map_number"),
        "map_number_note": "The OpenDota live endpoint does not expose a reliable series map index; null means unknown.",
        "teams": [game.get("radiant_team"), game.get("dire_team")],
        "tracked_teams": game.get("tracked_teams"),
        "game_time_seconds": game.get("game_time_seconds"),
        "game_minute": game.get("game_minute"),
        "checkpoint_minute": checkpoint,
        "checkpoint_lag_seconds": lag,
        "signal_eligible": bool(game.get("signal_eligible")) and lag <= 60,
        "live_metrics": {
            "radiant_score": game.get("radiant_score"),
            "dire_score": game.get("dire_score"),
            "radiant_lead": game.get("radiant_lead"),
            "players": game.get("players"),
            "picks_bans": game.get("picks_bans"),
            "spectators": game.get("spectators"),
        },
        "bookmaker_data_used": False,
        "decision": "WAIT",
        "decision_reason": "Live observation only; directional live rule is checked separately.",
        "recommended_team": None,
        "market": "current_map_winner",
    }
    output = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "live"
    output.mkdir(parents=True, exist_ok=True)
    name = f"live_{game.get('match_id')}_m{checkpoint}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"
    path = output / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, payload


def _send_prematch_checkpoint(fixture, checkpoint, send_document, chat_ids, store):
    now = datetime.now(timezone.utc)
    event_key = f"prematch:{fixture['id']}:{checkpoint}"
    captured = now.isoformat()
    if store.event_was_sent(event_key):
        return

    payload, _ = SnapshotCollector().build()
    payload["report_type"] = "DOTA2_PREMATCH_SERIES_CHECKPOINT"
    payload["event"] = {
        "type": "PRE_MATCH",
        "fixture_id": fixture["id"],
        "teams": fixture.get("teams", []),
        "series_format": fixture.get("series_format"),
        "scheduled_start_utc": fixture.get("scheduled_start_utc"),
        "checkpoint_minutes_before_start": checkpoint,
        "source_name": fixture.get("source_name"),
        "source_url": fixture.get("source_url"),
        "schedule_verification": fixture.get("verification"),
        "event_captured_at_utc": captured,
    }

    rows = (payload.get("team_analysis") or {}).get("fixture_lean") or []
    assessment = next(
        (row for row in rows if str(row.get("fixture_id")) == str(fixture.get("id"))),
        {},
    )
    decision = assessment.get("decision", "WAIT")
    recommended = assessment.get("recommended_team")
    candidate = assessment.get("candidate_team")
    market_label = assessment.get("market_label") or f"победитель серии {fixture.get('series_format') or 'UNKNOWN'}"
    reasons = assessment.get("evidence") or assessment.get("blockers") or [
        "В текущем snapshot нет достаточного подтверждённого анализа этой серии."
    ]
    payload["decision"] = {
        "series": decision,
        "recommended_team": recommended,
        "candidate_team": candidate,
        "market": assessment.get("market", "series_winner"),
        "market_label": market_label,
        "confidence": assessment.get("confidence", "NONE"),
        "current_map": "WAIT",
        "current_map_reason": "Прогноз карты требует подтверждённого драфта именно этой карты.",
        "model_status": "NOT_CALIBRATED",
        "numeric_probability": None,
        "reason": reasons,
    }

    output = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "prematch"
    output.mkdir(parents=True, exist_ok=True)
    name = f"prematch_{fixture['id']}_tminus{checkpoint}_{now.strftime('%Y%m%d_%H%M%S')}.json"
    path = output / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    teams_text = " — ".join(fixture.get("teams") or [])
    if decision == "BET" and recommended:
        verdict = f"✅ BET: {recommended} — {market_label}"
    elif candidate:
        verdict = f"🟡 WAIT: кандидат {candidate}; пока недостаточно подтверждений"
    else:
        verdict = "⏸ WAIT: подтверждённого преимущества одной команды пока нет"
    caption = (
        f"🗓 PRE-MATCH · T−{checkpoint} min\n"
        f"⚔️ {teams_text}\n"
        f"🎯 {verdict}\n"
        f"Start: {fixture.get('scheduled_start_utc')} UTC · {fixture.get('series_format') or 'UNKNOWN'}\n"
        f"Причины: {'; '.join(str(x) for x in reasons[:3])}\n"
        "Модель NOT_CALIBRATED; численная вероятность не выдаётся. Букмекерские данные не используются."
    )
    delivered = False
    for chat_id in _delivery_chats(chat_ids):
        try:
            send_document(chat_id, path, caption)
            delivered = True
        except Exception as exc:
            print("Prematch document delivery failed:", type(exc).__name__)
    if delivered:
        store.mark_event_once(event_key, captured)


def _send_prematch_map_checkpoint(fixture, game, checkpoint, send_document, chat_ids, store):
    now = datetime.now(timezone.utc)
    game_id = game.get("pandascore_game_id")
    if not game_id:
        return
    event_key = f"premap:{fixture['id']}:{game_id}:{checkpoint}"
    captured = now.isoformat()
    if store.event_was_sent(event_key):
        return

    payload, _ = SnapshotCollector().build()
    payload["report_type"] = "DOTA2_PREMATCH_MAP_CHECKPOINT"
    payload["event"] = {
        "type": "PRE_MATCH_MAP",
        "fixture_id": fixture["id"],
        "series_external_match_id": fixture.get("external_match_id"),
        "pandascore_game_id": str(game_id),
        "map_number": game.get("map_number"),
        "teams": fixture.get("teams", []),
        "series_format": fixture.get("series_format"),
        "scheduled_map_start_utc": game.get("begin_at"),
        "checkpoint_minutes_before_start": checkpoint,
        "source_name": fixture.get("source_name"),
        "source_updated_at": fixture.get("source_updated_at"),
        "schedule_verification": fixture.get("verification"),
        "event_captured_at_utc": captured,
    }
    payload["decision"] = {
        "series": "WAIT",
        "current_map": "WAIT",
        "recommended_team": None,
        "reason": ["Map-level pick waits for a confirmed draft and live map identity."],
    }

    output = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "prematch_maps"
    output.mkdir(parents=True, exist_ok=True)
    name = f"premap_{fixture['id']}_{game_id}_tminus{checkpoint}_{now.strftime('%Y%m%d_%H%M%S')}.json"
    path = output / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    caption = (
        f"PRE-MAP T-{checkpoint} min | {' — '.join(fixture.get('teams', []))}\n"
        f"Map ID: {game_id} | Map number: {game.get('map_number') or 'unknown'}\n"
        f"Map start: {game.get('begin_at')} UTC | Series: {fixture.get('series_format')}\n"
        "Decision: WAIT — observation only; map signal requires live confirmation"
    )
    delivered = False
    for chat_id in _delivery_chats(chat_ids):
        try:
            send_document(chat_id, path, caption)
            delivered = True
        except Exception as exc:
            print("Premap document delivery failed:", type(exc).__name__)
    if delivered:
        store.mark_event_once(event_key, captured)



def _send_new_map_results(snapshot, store, send_document, chat_ids):
    records = snapshot.get("map_records") or []
    seen = set(str(x) for x in store.get_state("postmatch_seen_map_ids", []))
    current_ids = {
        str(row.get("map_id"))
        for row in records
        if row.get("map_id") is not None
    }

    if store.get_state("postmatch_baseline_initialized", False) is not True:
        store.set_state("postmatch_seen_map_ids", sorted(current_ids)[-2000:])
        store.set_state("postmatch_baseline_initialized", True)
        print("POSTMATCH NOTIFICATIONS: persistent-worker baseline initialized")
        return 0

    fresh = [
        row for row in records
        if row.get("map_id") is not None
        and str(row.get("map_id")) not in seen
        and row.get("map_winner")
    ]
    fresh.sort(key=lambda row: row.get("start_time") or 0)
    delivered_ids = []
    sent_count = 0

    for row in fresh[:5]:
        map_id = str(row["map_id"])
        event_key = "postmatch-map:" + map_id
        if store.event_was_sent(event_key):
            delivered_ids.append(map_id)
            continue
        payload = {
            "schema_version": 1,
            "report_type": "DOTA2_POSTMATCH_MAP_RESULT",
            "captured_at_utc": snapshot.get("captured_at_utc"),
            "source": row.get("source"),
            "match_id": map_id,
            "map_id": map_id,
            "series_id": row.get("series_id"),
            "teams": row.get("teams"),
            "tracked_teams": row.get("tracked_teams"),
            "map_winner": row.get("map_winner"),
            "radiant_win": row.get("radiant_win"),
            "duration_seconds": row.get("duration_seconds"),
            "league": row.get("league_name"),
            "quality_grade": row.get("quality_grade", "C"),
            "bookmaker_data_used": False,
            "game_forecast_audit": "No stored calibrated probability; accuracy score not computed.",
            "decision": "NOT_APPLICABLE",
        }
        output = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "maps"
        output.mkdir(parents=True, exist_ok=True)
        path = output / f"postmatch_{map_id}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        caption = (
            "🏁 НОВЫЙ РЕЗУЛЬТАТ КАРТЫ\n"
            f"⚔️ {' — '.join(row.get('teams') or [])}\n"
            f"🏆 Победитель карты: {row.get('map_winner')}\n"
            f"🆔 Map ID: {map_id} · качество: {payload['quality_grade']}\n"
            "Аудит прогноза возможен только при наличии сохранённой исходной оценки.\n"
            "Это post-match факт; прогноз на эту карту задним числом не формировался"
        )
        delivered = False
        for chat_id in _delivery_chats(chat_ids):
            try:
                send_document(chat_id, path, caption)
                delivered = True
            except Exception as exc:
                print("Post-match result delivery failed:", type(exc).__name__)
        if delivered:
            store.mark_event_once(event_key, datetime.now(timezone.utc).isoformat())
            delivered_ids.append(map_id)
            sent_count += 1

    store.set_state("postmatch_seen_map_ids", sorted(seen | set(delivered_ids))[-2000:])
    return sent_count



def _assess_live_with_stable_anchor(game, captured_at, store):
    match_id = str(game.get("match_id") or game.get("map_id") or "")
    if not match_id:
        return assess_live_game(game, captured_at=captured_at)

    key = f"live-rule-previous:{match_id}"
    previous = store.get_state(key)
    assessment = assess_live_game(
        game,
        previous=previous if isinstance(previous, dict) else None,
        captured_at=captured_at,
    )
    observation = assessment.get("observation")
    if not isinstance(observation, dict):
        return assessment

    reset_anchor = not isinstance(previous, dict)
    if isinstance(previous, dict):
        prior_time = parse_time(previous.get("captured_at_utc"))
        current_time = parse_time(observation.get("captured_at_utc"))
        gap = (
            (current_time - prior_time).total_seconds()
            if prior_time is not None and current_time is not None
            else None
        )
        reset_anchor = (
            previous.get("direction") != observation.get("direction")
            or gap is None
            or gap > MAX_CONFIRMATION_GAP_SECONDS
            or assessment.get("decision") == "BET"
        )
    if reset_anchor:
        store.set_state(key, observation)
    return assessment


def live_monitor_loop(send_document, send_message, chat_ids, interval=None):
    interval = int(interval or os.getenv("LIVE_POLL_SECONDS", DEFAULT_INTERVAL))
    idle_interval = int(os.getenv("IDLE_POLL_SECONDS", "300"))
    snapshot_interval = max(60, int(os.getenv("DOTA2_SNAPSHOT_INTERVAL_SECONDS", "300")))
    store = Store()
    print(
        f"OpenDota live monitor started; active poll={interval}s, "
        f"idle poll={idle_interval}s, snapshot interval={snapshot_interval}s"
    )
    last_live_poll = 0.0
    active_live_until = 0.0
    last_snapshot = 0.0
    last_heartbeat = 0.0
    team_id_to_name = store.get_state("opendota_team_id_to_name", {})
    if not team_id_to_name:
        # A temporary upstream error must not kill the live-monitor thread.
        try:
            history = fetch_pro_matches(limit=1000)
            mapping = {}
            for match in history.get("matches", []):
                for side in ("radiant", "dire"):
                    team_id = match.get(f"{side}_team_id")
                    name = match.get(f"{side}_name")
                    if team_id is not None and name:
                        mapping[str(team_id)] = name
            if mapping:
                store.set_state("opendota_team_id_to_name", mapping)
                team_id_to_name = mapping
        except Exception as exc:
            print("Live team ID bootstrap failed; will retry after next snapshot:", type(exc).__name__)

    while True:
        try:
            now_utc = datetime.now(timezone.utc)
            if time.monotonic() - last_heartbeat >= 60:
                store.set_state("live_monitor_heartbeat_utc", now_utc.isoformat())
                last_heartbeat = time.monotonic()
            if time.monotonic() - last_snapshot >= snapshot_interval:
                try:
                    snapshot, snapshot_path = SnapshotCollector().build()
                    postmatch_sent = _send_new_map_results(
                        snapshot, store, send_document, chat_ids
                    )
                    last_snapshot = time.monotonic()
                    print(
                        "PERIODIC SNAPSHOT:",
                        snapshot_path,
                        "| maps:", len(snapshot.get("map_records") or []),
                        "| new post-match notifications:", postmatch_sent,
                    )
                except Exception as snapshot_error:
                    print(
                        "Periodic snapshot failed:",
                        type(snapshot_error).__name__,
                        str(snapshot_error)[:200],
                    )
                    last_snapshot = time.monotonic() - snapshot_interval + 60

            fixture_rows = read_fixtures()
            active_fixture_window = False
            for fixture in fixture_rows:
                scheduled = parse_time(fixture.get("scheduled_start_utc"))
                if not scheduled:
                    continue
                seconds_until_start = (scheduled - now_utc).total_seconds()
                minutes_until_start = seconds_until_start / 60
                checkpoint = pre_match_checkpoint(minutes_until_start)
                if checkpoint is not None:
                    _send_prematch_checkpoint(
                        fixture, checkpoint, send_document, chat_ids, store
                    )
                for game in fixture.get("games") or []:
                    game_start = parse_time(game.get("begin_at"))
                    if not game_start:
                        continue
                    map_minutes_until_start = (game_start - now_utc).total_seconds() / 60
                    map_checkpoint = pre_match_checkpoint(map_minutes_until_start)
                    if map_checkpoint is not None:
                        _send_prematch_map_checkpoint(
                            fixture, game, map_checkpoint, send_document, chat_ids, store
                        )
                # Poll the live endpoint more often from 15 minutes before
                # a scheduled series through 6 hours after its scheduled start.
                if -6 * 3600 <= seconds_until_start <= 15 * 60:
                    active_fixture_window = True

            current_interval = interval if (active_fixture_window or time.monotonic() < active_live_until) else idle_interval
            if time.monotonic() - last_live_poll < current_interval:
                time.sleep(5)
                continue

            source = fetch_live()
            captured = datetime.now(timezone.utc).isoformat()
            team_id_to_name = store.get_state("opendota_team_id_to_name", team_id_to_name)
            games = tracked_live_games(
                source, captured, int(os.getenv("SOURCE_STALE_SECONDS", "60")), team_id_to_name
            )
            last_live_poll = time.monotonic()
            if games:
                # Once a tracked live match is discovered, keep the 30s cadence
                # even if its fixture was missing or the tournament delayed it.
                active_live_until = last_live_poll + 6 * 3600
            for game in games:
                match_id = game.get("match_id")
                seconds = game.get("game_time_seconds")
                if not match_id or seconds is None:
                    continue
                # Preserve the first qualifying observation as a 3–15 minute
                # confirmation anchor. Updating it every 30 seconds would make
                # the confirmation window impossible to satisfy on Render.
                live_state_key = f"live-rule-previous:{match_id}"
                previous_live = store.get_state(live_state_key)
                assessment = assess_live_game(
                    game,
                    previous=previous_live if isinstance(previous_live, dict) else None,
                    captured_at=captured,
                )
                observation = assessment.get("observation")
                if isinstance(observation, dict):
                    reset_anchor = not isinstance(previous_live, dict)
                    if isinstance(previous_live, dict):
                        prior_time = parse_time(previous_live.get("captured_at_utc"))
                        current_time = parse_time(observation.get("captured_at_utc"))
                        gap = (
                            (current_time - prior_time).total_seconds()
                            if prior_time is not None and current_time is not None
                            else None
                        )
                        reset_anchor = (
                            previous_live.get("direction") != observation.get("direction")
                            or gap is None
                            or gap > MAX_CONFIRMATION_GAP_SECONDS
                            or assessment.get("decision") == "BET"
                        )
                    if reset_anchor:
                        store.set_state(live_state_key, observation)

                if assessment.get("decision") == "BET" and assessment.get("recommended_team"):
                    recommended_team = assessment["recommended_team"]
                    opponent = assessment.get("opponent") or "UNKNOWN"
                    game_minute = assessment.get("game_minute")
                    gold = abs(float(assessment.get("gold_lead") or 0))
                    kills = abs(int(assessment.get("kill_diff") or 0))
                    bucket = int(datetime.now(timezone.utc).timestamp() // 900)
                    decision_key = f"live-bet:{match_id}:{recommended_team}:{bucket}"
                    report = (
                        "🎯 DOTA 2 · LIVE SIGNAL\n"
                        f"✅ BET: {recommended_team} — победитель текущей карты\n"
                        f"Соперник: {opponent}\n"
                        f"Match ID: {match_id} · карта: {game.get('map_number') or 'не подтверждена'}\n"
                        f"Фактическое игровое время: {game_minute:.1f} мин\n"
                        f"Net Worth перевес: {gold:,.0f} · разница убийств: {kills}\n"
                        f"Возраст источника: {assessment.get('data_age_seconds')} сек\n"
                        "Основание: перевес по Net Worth и убийствам совпал по направлению и подтвердился двумя свежими наблюдениями с интервалом 3–15 минут.\n"
                        "Это экспериментальный категориальный сигнал, не калиброванная вероятность. Букмекерские данные не используются."
                    )
                    for recipient in _delivery_chats(chat_ids):
                        recipient_key = f"{decision_key}:{recipient}"
                        if store.event_was_sent(recipient_key):
                            continue
                        try:
                            send_message(recipient, report)
                            store.mark_event_once(recipient_key, captured)
                        except Exception as exc:
                            print("Live rule message delivery failed:", type(exc).__name__)

                assessment = _assess_live_with_stable_anchor(game, captured, store)
                if assessment.get("decision") == "BET" and assessment.get("recommended_team"):
                    team = assessment["recommended_team"]
                    opponent = assessment.get("opponent") or "UNKNOWN"
                    game_minute = assessment.get("game_minute")
                    if game_minute is not None:
                        report_lines = [
                            "🎯 DOTA 2 · LIVE SIGNAL",
                            f"✅ BET: {team} — победитель текущей карты",
                            f"Соперник: {opponent}",
                            f"Match ID: {match_id} · карта: {game.get('map_number') or 'не подтверждена'}",
                            f"Фактическое игровое время: {game_minute:.1f} мин",
                            f"Net Worth перевес: {abs(float(assessment.get('gold_lead') or 0)):,.0f}",
                            f"Разница убийств: {abs(int(assessment.get('kill_diff') or 0))}",
                            f"Возраст источника: {assessment.get('data_age_seconds')} сек",
                            "Основание: перевес по Net Worth и убийствам совпал по направлению и подтвердился двумя свежими наблюдениями с интервалом 3–15 минут.",
                            "Категориальный экспериментальный сигнал; численная вероятность не выдумана. Букмекерские данные не используются.",
                        ]
                        report = "\n".join(report_lines)
                        bucket = int(datetime.now(timezone.utc).timestamp() // 900)
                        event_key = f"live-rule:{match_id}:{team}:{bucket}"
                        for recipient in _delivery_chats(chat_ids):
                            recipient_key = f"{event_key}:{recipient}"
                            if store.event_was_sent(recipient_key):
                                continue
                            try:
                                send_message(recipient, report)
                                store.mark_event_once(recipient_key, captured)
                            except Exception as exc:
                                print("Live rule message delivery failed:", type(exc).__name__)

                state_key = f"live-checkpoints:{match_id}"
                sent = set(store.get_state(state_key, []))
                if not game.get("signal_eligible"):
                    continue
                for checkpoint in due_game_checkpoints(seconds, sent, max_lag_seconds=60):
                    lag = int(seconds - checkpoint * 60)
                    if lag < 0 or lag > 60:
                        continue
                    event_key = f"{match_id}:{checkpoint}"
                    if store.event_was_sent("live:" + event_key):
                        sent.add(checkpoint)
                        continue
                    path, payload = _write_checkpoint(
                        game, checkpoint, lag, source.get("meta")
                    )
                    if payload["signal_eligible"]:
                        caption = (
                            f"LIVE OBSERVATION | {' — '.join(payload['teams'])}\n"
                            f"Map ID: {payload['map_id']} | Map number: unknown\n"
                            f"Game: {payload['game_minute']} min | checkpoint {checkpoint} min "
                            f"(lag {lag}s)\nFreshness: {payload['freshness']} "
                            f"(age {payload['data_age_seconds']}s)\nDecision: WAIT — observation only; map signal requires live confirmation"
                        )
                        delivered = False
                        for chat_id in _delivery_chats(chat_ids):
                            try:
                                send_document(chat_id, path, caption)
                                delivered = True
                            except Exception as exc:
                                print("Telegram document delivery failed:", type(exc).__name__)
                        if delivered:
                            store.mark_event_once("live:" + event_key, captured)
                            sent.add(checkpoint)
                            store.set_state(state_key, sorted(sent))
                    else:
                        print(
                            f"Checkpoint not sent as a live signal: match={match_id}, "
                            f"minute={checkpoint}, freshness={payload['freshness']}, lag={lag}"
                        )
        except Exception as exc:
            print("Live monitor error:", type(exc).__name__, str(exc)[:200])
        time.sleep(5)


def start_live_monitor(send_document, send_message, chat_ids=None):
    import threading
    thread = threading.Thread(
        target=live_monitor_loop,
        args=(send_document, send_message, list(chat_ids or [])),
        daemon=True,
        name="opendota-live-monitor",
    )
    thread.start()
    return thread
