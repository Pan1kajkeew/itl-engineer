from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .sqlite_db import connect_sqlite

SCHEMA_VERSION = 1


def database_path():
    return Path(os.getenv("DATA_DIR", "data/runtime")) / "dota2.sqlite3"


def _create_schema_v1(db: sqlite3.Connection) -> None:
    """Create the existing canonical schema idempotently; never drop user data."""
    statements = (
        """CREATE TABLE IF NOT EXISTS state (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS snapshots (
            snapshot_id TEXT PRIMARY KEY, captured_at_utc TEXT NOT NULL,
            file_path TEXT NOT NULL, payload_json TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS sent_events (
            event_key TEXT PRIMARY KEY, sent_at_utc TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS map_forecast_observations (
            map_id TEXT NOT NULL, captured_at_utc TEXT NOT NULL,
            forecast_json TEXT NOT NULL,
            PRIMARY KEY(map_id, captured_at_utc)
        )""",
        """CREATE INDEX IF NOT EXISTS idx_map_forecasts_captured
            ON map_forecast_observations(map_id, captured_at_utc DESC)""",
        """CREATE TABLE IF NOT EXISTS telegram_users (
            telegram_user_id INTEGER PRIMARY KEY,
            chat_id TEXT NOT NULL,
            phone_e164 TEXT NOT NULL,
            display_name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            approved_by INTEGER
        )""",
        "CREATE INDEX IF NOT EXISTS idx_telegram_users_chat ON telegram_users(chat_id)",
        "CREATE INDEX IF NOT EXISTS idx_telegram_users_status ON telegram_users(status, role)",
    )
    for statement in statements:
        db.execute(statement)


def migrate_schema(db: sqlite3.Connection) -> int:
    """Apply schema migrations atomically using SQLite's PRAGMA user_version."""
    version = int(db.execute("PRAGMA user_version").fetchone()[0])
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {version} is newer than supported {SCHEMA_VERSION}"
        )
    if version == SCHEMA_VERSION:
        return version

    # A caller may already have written through this connection. Use a
    # savepoint in that case rather than attempting a nested BEGIN.
    nested = db.in_transaction
    savepoint = "dota2ty_schema_migration"
    if nested:
        db.execute(f"SAVEPOINT {savepoint}")
    else:
        db.execute("BEGIN IMMEDIATE")
    try:
        if version < 1:
            _create_schema_v1(db)
            db.execute("PRAGMA user_version=1")
        if nested:
            db.execute(f"RELEASE SAVEPOINT {savepoint}")
        else:
            db.commit()
    except Exception:
        if nested:
            db.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            db.execute(f"RELEASE SAVEPOINT {savepoint}")
        else:
            db.rollback()
        raise
    return int(db.execute("PRAGMA user_version").fetchone()[0])


class Store:
    def __init__(self):
        self.path = database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            migrate_schema(db)

    def connect(self):
        return connect_sqlite(self.path)

    def get_state(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, key, value):
        with self.connect() as db:
            db.execute(
                "INSERT INTO state(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    def event_was_sent(self, event_key):
        with self.connect() as db:
            row = db.execute(
                "SELECT 1 FROM sent_events WHERE event_key=?", (event_key,)
            ).fetchone()
        return row is not None

    def mark_event_once(self, event_key, sent_at_utc):
        with self.connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO sent_events(event_key,sent_at_utc) VALUES(?,?)",
                (event_key, sent_at_utc),
            )
            return cursor.rowcount == 1

    @staticmethod
    def _save_map_forecasts(db, forecasts, captured_at_utc):
        rows = forecasts if isinstance(forecasts, list) else []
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
                "INSERT OR REPLACE INTO map_forecast_observations"
                "(map_id,captured_at_utc,forecast_json) VALUES(?,?,?)",
                (str(map_id), str(captured), json.dumps(forecast, ensure_ascii=False)),
            )

    def save_map_forecasts(self, forecasts, captured_at_utc):
        """Persist each exact-map forecast/blocked attempt for later result auditing."""
        with self.connect() as db:
            self._save_map_forecasts(db, forecasts, captured_at_utc)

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
        # The snapshot and its exact-map forecast observations are one atomic unit.
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO snapshots"
                "(snapshot_id,captured_at_utc,file_path,payload_json) VALUES(?,?,?,?)",
                (
                    snapshot["snapshot_id"],
                    snapshot["captured_at_utc"],
                    file_path,
                    json.dumps(snapshot, ensure_ascii=False),
                ),
            )
            self._save_map_forecasts(
                db,
                snapshot.get("map_probability_forecasts"),
                snapshot.get("captured_at_utc"),
            )

    def prune_history(self, snapshot_limit=288, event_retention_days=90):
        """Apply the existing rolling retention policy; archival changes are deferred."""
        snapshot_limit = max(24, int(snapshot_limit))
        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(days=max(7, int(event_retention_days)))
        ).isoformat()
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

    def latest_snapshot(self):
        with self.connect() as db:
            return db.execute(
                "SELECT file_path,payload_json FROM snapshots "
                "ORDER BY captured_at_utc DESC LIMIT 1"
            ).fetchone()
