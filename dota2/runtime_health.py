from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def register_worker_start(store, started_at=None, boot_id=None):
    """Record a new Render process boot and whether durable state survived it."""
    now = started_at or _utc_now()
    previous = store.get_state("render_worker_runtime", {})
    previous = previous if isinstance(previous, dict) else {}
    previous_boot = previous.get("boot_id") or store.get_state("render_worker_boot_id")
    previous_snapshot = store.get_state("render_worker_last_snapshot_at_utc")
    previous_snapshot_id = store.get_state("render_worker_last_snapshot_id")
    try:
        start_count = int(store.get_state("render_worker_start_count", 0)) + 1
    except (TypeError, ValueError):
        start_count = 1
    recovered = bool(previous_boot and previous_snapshot and previous_snapshot_id)
    current = {
        "status": "RUNNING",
        "worker": "render",
        "boot_id": boot_id or uuid.uuid4().hex,
        "previous_boot_id": previous_boot,
        "started_at_utc": now,
        "start_count": start_count,
        "heartbeat_at_utc": now,
        "snapshot_interval_seconds": max(60, int(os.getenv("DOTA2_SNAPSHOT_INTERVAL_SECONDS", "300"))),
        "last_snapshot_at_utc": previous_snapshot,
        "last_snapshot_id": previous_snapshot_id,
        "restart_recovery": "PERSISTED_STATE_RESTORED" if recovered else (
            "FIRST_BOOT" if start_count == 1 else "STATE_NOT_CONFIRMED"
        ),
        "state_restored": recovered,
        "telegram_poller_owner": "render",
        "telegram_poller_heartbeat_at_utc": store.get_state("telegram_worker_heartbeat_utc"),
    }
    store.set_state("render_worker_boot_id", current["boot_id"])
    store.set_state("render_worker_start_count", start_count)
    store.set_state("render_worker_runtime", current)
    return current


def record_worker_heartbeat(store, heartbeat_at=None):
    now = heartbeat_at or _utc_now()
    current = store.get_state("render_worker_runtime", {})
    current = dict(current) if isinstance(current, dict) else {}
    current.update({
        "status": "RUNNING",
        "worker": "render",
        "heartbeat_at_utc": now,
        "telegram_poller_owner": "render",
        "telegram_poller_heartbeat_at_utc": now,
    })
    store.set_state("telegram_worker_heartbeat_utc", now)
    store.set_state("render_worker_runtime", current)
    return current


def record_worker_snapshot(store, snapshot, snapshot_path, captured_at=None):
    """Persist the exact snapshot and the worker's durable runtime evidence."""
    now = captured_at or snapshot.get("captured_at_utc") or _utc_now()
    current = store.get_state("render_worker_runtime", {})
    current = dict(current) if isinstance(current, dict) else {}
    snapshot_id = snapshot.get("snapshot_id")
    current.update({
        "status": "RUNNING",
        "worker": "render",
        "heartbeat_at_utc": now,
        "last_snapshot_at_utc": now,
        "last_snapshot_id": snapshot_id,
        "snapshot_interval_seconds": max(60, int(os.getenv("DOTA2_SNAPSHOT_INTERVAL_SECONDS", "300"))),
        "telegram_poller_owner": "render",
        "telegram_poller_heartbeat_at_utc": store.get_state("telegram_worker_heartbeat_utc"),
    })
    snapshot["runtime_health"] = current
    snapshot_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    store.set_state("render_worker_last_snapshot_at_utc", now)
    store.set_state("render_worker_last_snapshot_id", snapshot_id)
    store.set_state("render_worker_runtime", current)
    store.save_snapshot(snapshot, str(snapshot_path))
    return current


def record_worker_publish(store, snapshot, publish_result, published_at=None):
    """Advance the Render freshness heartbeat only after bridge confirms publication."""
    if not isinstance(snapshot, dict) or not isinstance(publish_result, dict):
        return False
    snapshot_id = snapshot.get("snapshot_id")
    if (
        publish_result.get("status") != "PUBLISHED"
        or not snapshot_id
        or str(publish_result.get("snapshot_id") or "") != str(snapshot_id)
    ):
        return False
    now = published_at or _utc_now()
    store.set_state("render_worker_last_published_at_utc", now)
    store.set_state("render_worker_last_published_snapshot_id", str(snapshot_id))
    current = store.get_state("render_worker_runtime", {})
    current = dict(current) if isinstance(current, dict) else {}
    current.update({
        "bridge_publish_status": "PUBLISHED",
        "last_published_at_utc": now,
        "last_published_snapshot_id": str(snapshot_id),
    })
    store.set_state("render_worker_runtime", current)
    return True
