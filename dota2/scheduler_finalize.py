from __future__ import annotations

import os
from datetime import datetime, timezone

from .scheduler_health import record_successful_scheduled_run
from .store import Store


def finalize_scheduled_cycle(
    store=None,
    save_state=None,
    restore_state=None,
    environ=None,
    completed_at=None,
):
    """Persist schedule success only after the collector and snapshot publish steps succeeded."""
    env = os.environ if environ is None else environ
    event = str(env.get("GITHUB_EVENT_NAME") or "").strip().lower()
    if event != "schedule":
        return False

    timestamp = completed_at or datetime.now(timezone.utc).isoformat()
    state = store
    if state is None:
        restore = restore_state
        if restore is None:
            from .github_runner import restore_local_runtime_state_artifact
            restore = restore_local_runtime_state_artifact
        restore()
        state = Store()

    if not record_successful_scheduled_run(state, timestamp, event):
        raise RuntimeError("Could not persist a valid successful schedule timestamp")

    saver = save_state
    if saver is None:
        from .github_runner import save_runtime_state
        saver = save_runtime_state

    # The timestamp is already in SQLite, so the encrypted artifact uploaded
    # by the workflow will carry it across the next scheduled runner restart.
    saver()
    print("SCHEDULED WORKFLOW SUCCESS FINALIZED:", timestamp)
    return True


def main():
    finalize_scheduled_cycle()


if __name__ == "__main__":
    main()
