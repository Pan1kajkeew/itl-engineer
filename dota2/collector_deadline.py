from __future__ import annotations

import contextvars
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Callable

_LOG = logging.getLogger("dota2.collector.deadline")
_ACTIVE_DEADLINE = contextvars.ContextVar("dota2_collector_deadline", default=None)


def _emit(event: str, **fields) -> None:
    """Emit bounded structured diagnostics; never include URLs, headers, or secrets."""
    _LOG.info("DOTA2_COLLECTOR_EVENT %s", json.dumps(
        {"event": event, **fields}, sort_keys=True, separators=(",", ":")
    ))


@dataclass(frozen=True)
class CollectorDeadline:
    started_at: float
    deadline_at: float
    clock: Callable[[], float] = time.monotonic

    @classmethod
    def create(cls, seconds: float | None = None, clock: Callable[[], float] = time.monotonic):
        if seconds is None:
            try:
                seconds = float(os.getenv("DOTA2_COLLECTOR_EXECUTION_DEADLINE_SECONDS", "480"))
            except (TypeError, ValueError):
                seconds = 480.0
        seconds = max(0.0, min(3600.0, float(seconds)))
        started = clock()
        return cls(started, started + seconds, clock)

    @property
    def remaining(self) -> float:
        return max(0.0, self.deadline_at - self.clock())

    @property
    def elapsed(self) -> float:
        return max(0.0, self.clock() - self.started_at)

    @property
    def exhausted(self) -> bool:
        return self.remaining <= 0.0


def emit_collector_event(event: str, **fields) -> None:
    _emit(event, **fields)


def current_deadline() -> CollectorDeadline | None:
    return _ACTIVE_DEADLINE.get()


def set_current_deadline(deadline: CollectorDeadline):
    return _ACTIVE_DEADLINE.set(deadline)


def reset_current_deadline(token) -> None:
    _ACTIVE_DEADLINE.reset(token)


__all__ = [
    "CollectorDeadline", "current_deadline", "emit_collector_event",
    "set_current_deadline", "reset_current_deadline",
]
