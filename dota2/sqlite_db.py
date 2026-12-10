from __future__ import annotations

import sqlite3
import time
from pathlib import Path

DEFAULT_BUSY_TIMEOUT_MS = 30_000
DEFAULT_SYNCHRONOUS = "FULL"
_ALLOWED_SYNCHRONOUS = {"OFF", "NORMAL", "FULL", "EXTRA"}


class ClosingConnection(sqlite3.Connection):
    """Connection context manager that commits/rolls back and always closes."""

    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def connect_sqlite(
    path: str | Path,
    *,
    timeout: float = DEFAULT_BUSY_TIMEOUT_MS / 1000,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    synchronous: str = DEFAULT_SYNCHRONOUS,
) -> sqlite3.Connection:
    """Open the canonical database with consistent per-connection safeguards.

    WAL is persistent database state. Read the current mode first and only
    request a mode transition when needed; repeatedly setting journal_mode on
    every connection would itself create avoidable lock contention.
    synchronous=FULL is selected because the SQLite file is the canonical
    evidence store and recent committed writes must survive an OS/process
    failure as strongly as SQLite can guarantee. The encrypted runtime artifact
    remains the cross-run recovery boundary, not a substitute for durable
    transaction commits.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = str(synchronous).upper()
    if mode not in _ALLOWED_SYNCHRONOUS:
        raise ValueError(f"Unsupported SQLite synchronous mode: {synchronous!r}")
    busy_ms = max(0, int(busy_timeout_ms))

    connection = sqlite3.connect(
        target,
        timeout=max(0.0, float(timeout)),
        factory=ClosingConnection,
    )
    try:
        connection.execute(f"PRAGMA busy_timeout={busy_ms}")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(f"PRAGMA synchronous={mode}")
        current = connection.execute("PRAGMA journal_mode").fetchone()
        journal_mode = str(current[0]).lower() if current else ""
        if journal_mode != "wal":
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
                    message = str(exc).lower()
                    if not any(token in message for token in ("busy", "locked")) or attempt == 3:
                        raise
                    time.sleep(0.05 * (2 ** attempt))
            else:
                raise RuntimeError(f"Unable to enable SQLite WAL for {target}") from last_error
        return connection
    except Exception:
        connection.close()
        raise


def checkpoint_sqlite(
    path: str | Path,
    *,
    mode: str = "FULL",
    timeout: float = DEFAULT_BUSY_TIMEOUT_MS / 1000,
) -> tuple[int, int, int]:
    """Run and validate a WAL checkpoint; fail closed on busy/incomplete work."""
    selected = str(mode).upper()
    if selected not in {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}:
        raise ValueError(f"Unsupported SQLite checkpoint mode: {mode!r}")
    with connect_sqlite(path, timeout=timeout) as db:
        row = db.execute(f"PRAGMA wal_checkpoint({selected})").fetchone()
    if not row or len(row) != 3:
        raise RuntimeError("SQLite WAL checkpoint returned no status")
    busy, log_frames, checkpointed_frames = (int(value) for value in row)
    if busy != 0:
        raise RuntimeError(
            f"SQLite WAL checkpoint is busy (busy={busy}, log={log_frames}, checkpointed={checkpointed_frames})"
        )
    if log_frames >= 0 and checkpointed_frames < log_frames:
        raise RuntimeError(
            f"SQLite WAL checkpoint incomplete (log={log_frames}, checkpointed={checkpointed_frames})"
        )
    return busy, log_frames, checkpointed_frames
