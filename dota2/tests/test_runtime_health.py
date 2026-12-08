import json
import tempfile
import unittest
from pathlib import Path

from dota2.runtime_health import register_worker_start, record_worker_heartbeat, record_worker_publish, record_worker_snapshot


class MemoryStore:
    def __init__(self):
        self.state = {}
        self.saved = []

    def get_state(self, key, default=None):
        return self.state.get(key, default)

    def set_state(self, key, value):
        self.state[key] = value

    def save_snapshot(self, snapshot, path):
        self.saved.append((snapshot["snapshot_id"], path))


class RenderRuntimeHealthTests(unittest.TestCase):
    def test_first_boot_does_not_claim_restart_recovery(self):
        store = MemoryStore()
        state = register_worker_start(store, "2026-12-08T20:00:00Z", "boot-a")
        self.assertEqual(state["status"], "RUNNING")
        self.assertEqual(state["restart_recovery"], "FIRST_BOOT")
        self.assertFalse(state["state_restored"])
        self.assertEqual(state["telegram_poller_owner"], "render")

    def test_new_boot_confirms_persisted_state_only_when_snapshot_was_saved(self):
        store = MemoryStore()
        register_worker_start(store, "2026-12-08T20:00:00Z", "boot-a")
        store.set_state("render_worker_last_snapshot_at_utc", "2026-12-08T20:05:00Z")
        store.set_state("render_worker_last_snapshot_id", "snapshot-a")
        state = register_worker_start(store, "2026-12-08T20:10:00Z", "boot-b")
        self.assertEqual(state["previous_boot_id"], "boot-a")
        self.assertEqual(state["restart_recovery"], "PERSISTED_STATE_RESTORED")
        self.assertTrue(state["state_restored"])
        self.assertEqual(state["start_count"], 2)

    def test_heartbeat_records_render_as_poller_owner(self):
        store = MemoryStore()
        state = record_worker_heartbeat(store, "2026-12-08T20:01:00Z")
        self.assertEqual(state["telegram_poller_owner"], "render")
        self.assertEqual(state["telegram_poller_heartbeat_at_utc"], "2026-12-08T20:01:00Z")

    def test_snapshot_embeds_runtime_health_and_persists_same_contract(self):
        store = MemoryStore()
        register_worker_start(store, "2026-12-08T20:00:00Z", "boot-a")
        snapshot = {"snapshot_id": "snapshot-b", "captured_at_utc": "2026-12-08T20:05:00Z"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "latest.json"
            state = record_worker_snapshot(store, snapshot, path)
            written = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(written["runtime_health"]["last_snapshot_id"], "snapshot-b")
        self.assertEqual(state["last_snapshot_id"], "snapshot-b")
        self.assertEqual(store.get_state("render_worker_last_snapshot_id"), "snapshot-b")
        self.assertEqual(store.saved, [("snapshot-b", str(path))])


    def test_only_confirmed_bridge_publish_advances_published_snapshot_heartbeat(self):
        store = MemoryStore()
        snapshot = {"snapshot_id": "snap-1", "captured_at_utc": "2026-12-08T20:05:00Z"}
        self.assertFalse(record_worker_publish(
            store, snapshot, {"status": "ERROR", "snapshot_id": "snap-1"},
            published_at="2026-12-08T20:05:10Z",
        ))
        self.assertIsNone(store.get_state("render_worker_last_published_at_utc"))
        self.assertTrue(record_worker_publish(
            store, snapshot, {"status": "PUBLISHED", "snapshot_id": "snap-1"},
            published_at="2026-12-08T20:06:00Z",
        ))
        self.assertEqual(store.get_state("render_worker_last_published_snapshot_id"), "snap-1")
        self.assertEqual(store.get_state("render_worker_last_published_at_utc"), "2026-12-08T20:06:00Z")


if __name__ == "__main__":
    unittest.main()
