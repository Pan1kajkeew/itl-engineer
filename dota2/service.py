from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone

from .collector import SnapshotCollector
from .providers.opendota import fetch_live
from .live import tracked_live_games
from .checkpoints import GAME_CHECKPOINT_MINUTES, pre_match_checkpoint
from .quality import parse_time
from .store import Store
from .telegram_bot import TelegramBot


def iso_now():
    return datetime.now(timezone.utc).isoformat()


class LiveWatcher(threading.Thread):
    def __init__(self, bot: TelegramBot, collector: SnapshotCollector, store: Store):
        super().__init__(daemon=True)
        self.bot = bot
        self.collector = collector
        self.store = store
        self.stop_event = threading.Event()
        self.schedule_refresh = int(os.getenv("SCHEDULE_REFRESH_SECONDS", "300"))
        self.live_interval = int(os.getenv("LIVE_POLL_SECONDS", "60"))
        self.idle_interval = int(os.getenv("IDLE_POLL_SECONDS", "300"))
        self.stale_after = int(os.getenv("SOURCE_STALE_SECONDS", "60"))
        self.cached_snapshot = None
        self.last_full_refresh = 0.0
        self.last_live_poll = 0.0

    def _allowed_chats(self):
        return sorted(self.bot.allowed_chat_ids)

    def _send_event(self, title: str, event_key: str, snapshot: dict | None = None):
        now = iso_now()
        if not self.store.mark_event_once(event_key, now):
            return
        if snapshot is None:
            snapshot, _ = self.collector.build()
        output_dir = self.collector.output_dir
        path = output_dir / f"event_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"
        import json
        path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        caption = f"{title}\n{snapshot.get('captured_at_utc')} UTC\nРешение: NO_PICK; live разрешён только при свежем источнике."
        for chat_id in self._allowed_chats():
            try:
                self.bot.api.send_document(chat_id, path, caption)
            except Exception as exc:
                print("Telegram event delivery error:", type(exc).__name__, str(exc)[:180])

    def _refresh_full(self):
        snapshot, path = self.collector.build()
        self.cached_snapshot = snapshot
        self.last_full_refresh = time.monotonic()
        print("Full snapshot refreshed:", path)

    def _fixture_events(self):
        if not self.cached_snapshot:
            return
        now = datetime.now(timezone.utc)
        for series in self.cached_snapshot.get("series", []):
            if series.get("status") not in ("not_started", "running", None):
                continue
            start = parse_time(series.get("begin_at") or series.get("scheduled_at"))
            if start is None:
                continue
            minutes = (start - now).total_seconds() / 60
            point = pre_match_checkpoint(minutes)
            if point is None:
                continue
            fixture_id = series.get("series_fixture_id") or series.get("name") or "unknown"
            self._send_event(
                f"PRE-MATCH T-{point} min: {' vs '.join(series.get('teams') or [])}",
                f"prematch:{fixture_id}:{point}",
            )

    def _live_poll(self):
        payload = fetch_live()
        captured = iso_now()
        team_id_to_name = (self.cached_snapshot or {}).get("opendota_team_id_map", {})
        games = tracked_live_games(payload, captured, self.stale_after, team_id_to_name)
        if self.cached_snapshot is None:
            self.cached_snapshot = {}
        self.cached_snapshot["live_games"] = games
        self.cached_snapshot["live_source_status"] = payload.get("status")
        self.cached_snapshot["live_captured_at_utc"] = captured

        for game in games:
            match_id = game.get("match_id") or "unknown"
            clock = game.get("game_time_seconds")
            if not game.get("signal_eligible") or clock is None:
                continue
            key = f"live_clock:{match_id}"
            previous = self.store.get_state(key)
            due = []
            if previous is None:
                current_minute = clock // 60
                if current_minute <= 1:
                    due = [0]
                elif current_minute in GAME_CHECKPOINT_MINUTES and clock % 60 <= 20:
                    due = [current_minute]
            else:
                try:
                    previous = int(previous)
                except (ValueError, TypeError):
                    previous = None
                if previous is not None and 0 <= clock - previous <= 120:
                    due = [
                        point for point in GAME_CHECKPOINT_MINUTES
                        if previous < point * 60 <= clock
                    ]
            self.store.set_state(key, int(clock))
            for point in due:
                event_key = f"game:{match_id}:{point}"
                # Only send an observation within 60 seconds of the checkpoint.
                if abs(clock - point * 60) > 60:
                    continue
                snapshot = dict(self.cached_snapshot)
                snapshot.update({
                    "schema_version": 2,
                    "snapshot_id": f"live-{match_id}-{point}-{int(time.time())}",
                    "captured_at_utc": captured,
                    "live_games": games,
                    "checkpoint": {
                        "type": "GAME_CLOCK",
                        "match_id": match_id,
                        "game_minute_checkpoint": point,
                        "actual_game_time_seconds": clock,
                        "actual_game_minute": round(clock / 60, 2),
                        "source_updated_at": game.get("source_updated_at"),
                        "data_age_seconds": game.get("data_age_seconds"),
                        "source_delay_seconds": game.get("source_delay_seconds"),
                        "freshness": game.get("freshness"),
                    },
                    "decision": {
                        "series": "NO_PICK",
                        "current_map": "NO_PICK",
                        "reason": ["A live snapshot is evidence, not a calibrated prediction."]
                    },
                    "bookmaker_data_used": False,
                })
                self._send_event(
                    f"LIVE checkpoint: {' / '.join(game.get('tracked_teams') or [])}, {point} минута",
                    event_key,
                    snapshot,
                )

    def run(self):
        print("Live watcher started")
        while not self.stop_event.is_set():
            now = time.monotonic()
            if now - self.last_full_refresh >= self.schedule_refresh:
                try:
                    self._refresh_full()
                except Exception as exc:
                    print("Full refresh error:", type(exc).__name__, str(exc)[:240])

            try:
                self._fixture_events()
            except Exception as exc:
                print("Schedule checkpoint error:", type(exc).__name__, str(exc)[:200])

            fixtures = (self.cached_snapshot or {}).get("series", [])
            now_utc = datetime.now(timezone.utc)
            active_window = bool((self.cached_snapshot or {}).get("live_games"))
            for item in fixtures:
                start = parse_time(item.get("begin_at") or item.get("scheduled_at"))
                if start and -360 <= (start - now_utc).total_seconds() <= 6 * 3600:
                    active_window = True
                    break
            interval = self.live_interval if active_window else self.idle_interval
            if now - self.last_live_poll >= interval:
                try:
                    self._live_poll()
                except Exception as exc:
                    print("Live polling error:", type(exc).__name__, str(exc)[:240])
                self.last_live_poll = time.monotonic()

            self.stop_event.wait(10)

    def stop(self):
        self.stop_event.set()


def main():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing. Configure it in .env; never commit the token.")
    bot = TelegramBot()
    watcher = LiveWatcher(bot, bot.collector, bot.store)
    watcher.start()
    try:
        bot.run()
    except KeyboardInterrupt:
        watcher.stop()
        watcher.join(timeout=5)


if __name__ == "__main__":
    main()
