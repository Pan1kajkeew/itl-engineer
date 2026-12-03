from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from .checkpoints import due_game_checkpoints
from .live import tracked_live_games
from .providers.opendota import fetch_live
from .store import Store

DEFAULT_INTERVAL = 60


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
        "decision": "NO_PICK",
        "decision_reason": "Live observation only; no calibrated live prediction model.",
    }
    output = Path("dota2/output/live")
    output.mkdir(parents=True, exist_ok=True)
    name = f"live_{game.get('match_id')}_m{checkpoint}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"
    path = output / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, payload


def live_monitor_loop(send_document, send_message, chat_ids, interval=None):
    interval = int(interval or os.getenv("LIVE_POLL_SECONDS", DEFAULT_INTERVAL))
    store = Store()
    print(f"OpenDota live monitor started; poll interval={interval}s")
    while True:
        try:
            source = fetch_live()
            captured = datetime.now(timezone.utc).isoformat()
            games = tracked_live_games(source, captured, int(os.getenv("SOURCE_STALE_SECONDS", "60")))
            for game in games:
                match_id = game.get("match_id")
                seconds = game.get("game_time_seconds")
                if not match_id or seconds is None:
                    continue
                state_key = f"live-checkpoints:{match_id}"
                sent = set(store.get_state(state_key, []))
                if not game.get("signal_eligible"):
                    continue
                for checkpoint in due_game_checkpoints(seconds, sent, max_lag_seconds=60):
                    lag = int(seconds - checkpoint * 60)
                    if lag < 0 or lag > 60:
                        continue
                    event_key = f"{match_id}:{checkpoint}"
                    if not store.mark_event_once("live:" + event_key, captured):
                        sent.add(checkpoint)
                        continue
                    sent.add(checkpoint)
                    store.set_state(state_key, sorted(sent))
                    path, payload = _write_checkpoint(
                        game, checkpoint, lag, source.get("meta")
                    )
                    if payload["signal_eligible"]:
                        caption = (
                            f"LIVE OBSERVATION | {' — '.join(payload['teams'])}\n"
                            f"Map ID: {payload['map_id']} | Map number: unknown\n"
                            f"Game: {payload['game_minute']} min | checkpoint {checkpoint} min "
                            f"(lag {lag}s)\nFreshness: {payload['freshness']} "
                            f"(age {payload['data_age_seconds']}s)\nDecision: NO_PICK"
                        )
                        for chat_id in chat_ids:
                            try:
                                send_document(chat_id, path, caption)
                            except Exception as exc:
                                print("Telegram document delivery failed:", type(exc).__name__)
                    else:
                        print(
                            f"Checkpoint not sent as a live signal: match={match_id}, "
                            f"minute={checkpoint}, freshness={payload['freshness']}, lag={lag}"
                        )
        except Exception as exc:
            print("Live monitor error:", type(exc).__name__, str(exc)[:200])
        time.sleep(max(30, interval))


def start_live_monitor(send_document, send_message, chat_ids):
    import threading
    if not chat_ids:
        return None
    thread = threading.Thread(
        target=live_monitor_loop,
        args=(send_document, send_message, chat_ids),
        daemon=True,
        name="opendota-live-monitor",
    )
    thread.start()
    return thread
