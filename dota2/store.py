from __future__ import annotations
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

def database_path():
    return Path(os.getenv("DATA_DIR", "data/runtime")) / "dota2.sqlite3"

class Store:
    def __init__(self):
        self.path = database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS snapshots (
                    snapshot_id TEXT PRIMARY KEY, captured_at_utc TEXT NOT NULL,
                    file_path TEXT NOT NULL, payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sent_events (
                    event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS map_forecasts (
                    map_id TEXT PRIMARY KEY,
                    observed_at_utc TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_map_forecasts_observed
                    ON map_forecasts(observed_at_utc);
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=20)

    def get_state(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, key, value):
        with self.connect() as db:
            db.execute(
                "INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value))
            )

    def event_was_sent(self, event_key):
        with self.connect() as db:
            row = db.execute("SELECT 1 FROM sent_events WHERE event_key=?", (event_key,)).fetchone()
        return row is not None

    def mark_event_once(self, event_key, sent_at_utc):
        with self.connect() as db:
            try:
                db.execute("INSERT INTO sent_events(event_key,sent_at_utc) VALUES(?,?)", (event_key, sent_at_utc))
                return True
            except sqlite3.IntegrityError:
                return False

    def save_map_forecasts(self, forecasts):
        """Persist the first calibrated forecast for each exact map ID.

        A WAIT observation may be replaced by a later calibrated estimate. Once
        a numeric calibrated estimate is archived, it is immutable so that
        post-match results cannot rewrite the original prediction.
        """
        saved = 0
        replaced_wait = 0
        for forecast in forecasts if isinstance(forecasts, list) else []:
            if not isinstance(forecast, dict):
                continue
            map_id = str(forecast.get("match_id") or forecast.get("map_id") or "").strip()
            if not map_id:
                continue
            status = str(forecast.get("status") or "UNKNOWN")
            observed_at = (
                forecast.get("observed_at_utc")
                or forecast.get("captured_at_utc")
                or datetime.now(timezone.utc).isoformat()
            )
            calibrated = (
                status == "CALIBRATED"
                and isinstance(forecast.get("radiant_win_probability"), (int, float))
                and isinstance(forecast.get("dire_win_probability"), (int, float))
            )
            payload = json.dumps(forecast, ensure_ascii=False)
            with self.connect() as db:
                existing = db.execute(
                    "SELECT status, payload_json FROM map_forecasts WHERE map_id=?",
                    (map_id,),
                ).fetchone()
                if existing:
                    old_payload = json.loads(existing[1])
                    old_calibrated = (
                        existing[0] == "CALIBRATED"
                        and isinstance(old_payload.get("radiant_win_probability"), (int, float))
                        and isinstance(old_payload.get("dire_win_probability"), (int, float))
                    )
                    if old_calibrated or not calibrated:
                        continue
                    db.execute(
                        "UPDATE map_forecasts SET observed_at_utc=?, status=?, payload_json=? WHERE map_id=?",
                        (observed_at, status, payload, map_id),
                    )
                    replaced_wait += 1
                else:
                    db.execute(
                        "INSERT INTO map_forecasts(map_id, observed_at_utc, status, payload_json) VALUES(?,?,?,?)",
                        (map_id, observed_at, status, payload),
                    )
                    saved += 1
        return {"saved": saved, "replaced_wait": replaced_wait}

    def get_map_forecast(self, map_id):
        """Return the archived first calibrated map forecast, or the stored WAIT state."""
        key = str(map_id or "").strip()
        if not key:
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT payload_json FROM map_forecasts WHERE map_id=?",
                (key,),
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row[0])
        except (TypeError, ValueError):
            return None

    def save_snapshot(self, snapshot, file_path):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO snapshots(snapshot_id,captured_at_utc,file_path,payload_json) VALUES(?,?,?,?)",
                (snapshot["snapshot_id"], snapshot["captured_at_utc"], file_path,
                 json.dumps(snapshot, ensure_ascii=False))
            )

    def prune_history(self, snapshot_limit=288, event_retention_days=90):
        """Bound persistent SQLite growth while keeping a rolling evidence window."""
        snapshot_limit = max(24, int(snapshot_limit))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(7, int(event_retention_days)))).isoformat()
        with self.connect() as db:
            db.execute(
                """
                DELETE FROM snapshots
                WHERE snapshot_id NOT IN (
                    SELECT snapshot_id FROM snapshots
                    ORDER BY captured_at_utc DESC
                    LIMIT ?
                )
                """,
                (snapshot_limit,),
            )
            db.execute("DELETE FROM sent_events WHERE sent_at_utc < ?", (cutoff,))
            db.commit()

    def latest_snapshot(self):
        with self.connect() as db:
            return db.execute(
                "SELECT file_path,payload_json FROM snapshots ORDER BY captured_at_utc DESC LIMIT 1"
            ).fetchone()
