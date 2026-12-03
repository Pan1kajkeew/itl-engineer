GAME_CHECKPOINT_MINUTES = (0, 10, 15, 20, 29, 33, 40, 45, 50, 60)
PRE_MATCH_CHECKPOINTS_MINUTES = (15, 5, 0)

def due_game_checkpoints(game_time_seconds, already_sent=None):
    if game_time_seconds is None or game_time_seconds < 0:
        return []
    sent = already_sent or set()
    minute = game_time_seconds // 60
    return [point for point in GAME_CHECKPOINT_MINUTES if point <= minute and point not in sent]

def pre_match_checkpoint(minutes_until_start):
    if minutes_until_start is None:
        return None
    for point in PRE_MATCH_CHECKPOINTS_MINUTES:
        if point - 0.5 <= minutes_until_start <= point + 0.5:
            return point
    return None
