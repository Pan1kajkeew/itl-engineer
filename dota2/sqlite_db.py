from __future__ import annotations

import sqlite3
import time
from pathlib import Path

DEFAULT_BUSY_TIMEOUT_MS = 30_000
DEFAULT_SYNCHRONOUS = "NORMAL"
_ALLOWED_SYNCHRONOUS = {"OFF", "NORMAL", "FULL", "EXTRA"}


def connect_sqlite(
    path: str | Path,
    *,
    timeout: float = DEFAULT_BUSY_TIMEOUT_MS / 1000,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    synchronous: str = DEFAULT_SYNCHRONOUS,
) -> sqlite3.Connection:
    """Open a configured connection to the canonical SQLite database.

    WAL permits concurrent readers while a writer is active. NORMAL synchronous
    preserves consistency and database integrity while avoiding an fsync for
    every transaction; the runtime checkpoint artifact remains the durability
    boundary between GitHub Actions invocations.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = str(synchronous).upper()
    if mode not in _ALLOWED_SYNCHRONOUS:
        raise ValueError(f"Unsupported SQLite synchronous mode: {synchronous!r}")
    busy_ms = max(0, int(busy_timeout_ms))

    connection = sqlite3.connect(target, timeout=max(0.0, float(timeout)))
    try:
        connection.execute(f"PRAGMA busy_timeout={busy_ms}")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(f"PRAGMA synchronous={mode}")
        # Setting WAL is idempotent once the database is in WAL mode. Retry
        # transient lock contention; never silently continue in another mode.
        last_error = None
        for attempt in range(4):
            try:
                row = connection.execute("PRAGMA journal_mode=WAL").fetchone()
                journal_mode = str(row[0]).lower() if row else ""
                if journal_mode != "wal":
                    raise RuntimeError(
                        f"SQLite refused WAL mode for {target}: {journal_mode or 'no result'}"
                    )
                break
            except sqlite3.OperationalError as exc:
                last_error = exc
                if not any(token in str(exc).lower() for token in ("busy", "locked")) or attempt == 3:
                    raise
                time.sleep(0.05 * (2 ** attempt))
        else:
            raise RuntimeError(f"Unable to enable SQLite WAL for {target}") from last_error
        return connection
    except Exception:
        connection.close()
        raise
