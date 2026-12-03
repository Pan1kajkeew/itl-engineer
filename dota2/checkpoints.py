from __future__ import annotations

GAME_CHECKPOINT_MINUTES = (0, 10, 15, 20, 30, 33, 40, 45, 50, 60)
PRE_MATCH_CHECKPOINTS_MINUTES = (15, 5, 0)


def due_game_checkpoints(
    game_time_seconds: int | None,
    already_sent: set[int] | None = None,
    max_lag_seconds: int = 60,
) -> list[int]:
    """Return only checkpoints observed within the allowed lag window.

    Never backfill old milestones after a late poll or process restart.
    """
    if game_time_seconds is None or game_time_seconds < 0:
        return []
    sent = already_sent or set()
    due = []
    for point in GAME_CHECKPOINT_MINUTES:
        lag = game_time_seconds - point * 60
        if 0 <= lag <= max_lag_seconds and point not in sent:
            due.append(point)
    return due


def pre_match_checkpoint(
    minutes_until_start: float | None,
    tolerance_seconds: int = 150,
) -> int | None:
    """Map a 5-minute scheduler run to the closest explicit pre-start target.

    The default +/-150s window accommodates one five-minute Actions interval.
    The actual timestamp delta must still be recorded in the notification.
    """
    if minutes_until_start is None or tolerance_seconds < 0:
        return None
    tolerance_minutes = tolerance_seconds / 60
    for point in PRE_MATCH_CHECKPOINTS_MINUTES:
        # T0 is a pre-start notification only; never label a post-start
        # snapshot as PRE-MATCH, even when the scheduler was delayed.
        if point == 0 and minutes_until_start < 0:
            continue
        if abs(minutes_until_start - point) * 60 <= tolerance_seconds:
            return point
    return None
