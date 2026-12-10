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
                CREATE TABLE IF NOT EXISTS opendota_match_details (
                    match_id TEXT PRIMARY KEY,
                    fetched_at_utc TEXT NOT NULL,
                    payload_sha256 TEXT
                );
                CREATE TABLE IF NOT EXISTS map_forecast_observations (
                    map_id TEXT NOT NULL,
                    captured_at_utc TEXT NOT NULL,
                    forecast_json TEXT NOT NULL,
                    PRIMARY KEY(map_id, captured_at_utc)
                );
                CREATE INDEX IF NOT EXISTS idx_map_forecasts_captured
                    ON map_forecast_observations(map_id, captured_at_utc DESC);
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

    def successful_opendota_match_detail_ids(self):
        """Return match IDs whose detail payload was validated and stored successfully."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT match_id FROM opendota_match_details"
            ).fetchall()
        return {str(row[0]) for row in rows if row and row[0] is not None}

    def mark_opendota_match_detail_fetched(self, match_id, fetched_at_utc, payload_sha256=None):
        """Persist successful detail ingestion; failed or mismatched responses are never marked."""
        key = str(match_id or "").strip()
        stamp = str(fetched_at_utc or "").strip()
        if not key or not stamp:
            return False
        with self.connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO opendota_match_details(match_id,fetched_at_utc,payload_sha256) "
                "VALUES(?,?,?)",
                (key, stamp, payload_sha256),
            )
        return cursor.rowcount == 1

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

    def save_map_forecasts(self, forecasts, captured_at_utc):
        """Persist each exact-map forecast/blocked attempt for later result auditing."""
        rows = forecasts if isinstance(forecasts, list) else []
        with self.connect() as db:
            for forecast in rows:
                if not isinstance(forecast, dict):
                    continue
                map_id = forecast.get("match_id") or forecast.get("map_id")
                if map_id is None:
                    continue
                captured = forecast.get("captured_at_utc") or captured_at_utc
                if not captured:
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO map_forecast_observations(map_id,captured_at_utc,forecast_json) VALUES(?,?,?)",
                    (str(map_id), str(captured), json.dumps(forecast, ensure_ascii=False)),
                )

    def find_map_forecast(self, map_id, map_start_utc=None):
        """Find the best archived forecast for an exact map, classifying its timing."""
        key = str(map_id or "").strip()
        if not key:
            return None
        with self.connect() as db:
            rows = db.execute(
                "SELECT captured_at_utc, forecast_json "
                "FROM map_forecast_observations WHERE map_id=? "
                "ORDER BY captured_at_utc DESC",
                (key,),
            ).fetchall()
        if not rows:
            return None

        def parse_iso(value):
            if not value:
                return None
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)

        start_dt = parse_iso(map_start_utc)
        observations = []
        for captured, raw in rows:
            try:
                forecast = json.loads(raw)
            except (TypeError, ValueError):
                continue
            captured_dt = parse_iso(captured)
            observations.append({
                "captured_at_utc": captured,
                "forecast": forecast,
                "_captured_dt": captured_dt,
            })
        if not observations:
            return None

        before = [
            item for item in observations
            if start_dt is not None
            and item["_captured_dt"] is not None
            and item["_captured_dt"] <= start_dt
        ]
        selected = before[0] if before else observations[0]
        captured_dt = selected.pop("_captured_dt")
        if start_dt is None or captured_dt is None:
            timing = "TIMING_UNKNOWN"
        elif captured_dt <= start_dt:
            timing = "BEFORE_MAP_START"
        else:
            timing = "AFTER_MAP_START"
        return {
            "timing": timing,
            "captured_at_utc": selected["captured_at_utc"],
            "forecast": selected["forecast"],
            "observations_found": len(observations),
        }

    def save_snapshot(self, snapshot, file_path):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO snapshots(snapshot_id,captured_at_utc,file_path,payload_json) VALUES(?,?,?,?)",
                (snapshot["snapshot_id"], snapshot["captured_at_utc"], file_path,
                 json.dumps(snapshot, ensure_ascii=False))
            )
        self.save_map_forecasts(
            snapshot.get("map_probability_forecasts"),
            snapshot.get("captured_at_utc"),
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
            db.execute(
                "DELETE FROM map_forecast_observations WHERE captured_at_utc < ?",
                (cutoff,),
            )
            db.commit()

    def latest_snapshot(self):
        with self.connect() as db:
            return db.execute(
                "SELECT file_path,payload_json FROM snapshots ORDER BY captured_at_utc DESC LIMIT 1"
            ).fetchone()
