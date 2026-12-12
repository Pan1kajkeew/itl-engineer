from __future__ import annotations

import math
from datetime import datetime, timezone

from .identity import canonical_team
from .quality import parse_time


MIN_TEAM_MAPS = 6
MIN_ELO_EDGE = 45.0
MIN_FORM_EDGE = 0.25
MIN_H2H_MAPS = 2


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _nonnegative_count(value):
    number = _finite_number(value)
    if number is None or number < 0 or not number.is_integer():
        return None
    return int(number)


def _name(value):
    return canonical_team(value) or " ".join(
        str(value or "").casefold().replace("_", " ").split()
    )


def _result_for_team(match, team_name):
    if not isinstance(match, dict):
        return None
    radiant = _name(match.get("radiant_name") or match.get("radiant_team"))
    dire = _name(match.get("dire_name") or match.get("dire_team"))
    won = match.get("radiant_win")
    if not isinstance(won, bool):
        return None
    target = _name(team_name)
    if radiant == target:
        return won
    if dire == target:
        return not won
    return None


def _head_to_head(matches, team_a, team_b):
    pair = {_name(team_a), _name(team_b)}
    rows = []
    for match in matches if isinstance(matches, list) else []:
        if not isinstance(match, dict):
            continue
        radiant = _name(match.get("radiant_name") or match.get("radiant_team"))
        dire = _name(match.get("dire_name") or match.get("dire_team"))
        start_time = _finite_number(match.get("start_time"))
        if (
            {radiant, dire} != pair
            or not isinstance(match.get("radiant_win"), bool)
            or start_time is None
            or start_time <= 0
        ):
            continue
        outcome = _result_for_team(match, team_a)
        if outcome is not None:
            rows.append((start_time, outcome, match.get("match_id")))
    rows.sort(key=lambda row: row[0], reverse=True)
    return rows[:10]


def _market_label(series_format):
    fmt = str(series_format or "UNKNOWN").upper()
    return f"победитель серии {fmt}" if fmt in {"BO1", "BO3", "BO5"} else "победитель серии"


def assess_series_fixture(
    fixture: dict,
    matches: list[dict],
    form: dict,
    elo: dict,
    captured_at: str | None,
    history_source_status: str = "OK",
    schedule_source_status: str = "OK",
) -> dict:
    teams = fixture.get("teams") or []
    fixture_id = fixture.get("id")
    fmt = str(fixture.get("series_format") or "UNKNOWN").upper()
    base = {
        "fixture_id": fixture_id,
        "teams": teams,
        "series_format": fmt,
        "scheduled_start_utc": fixture.get("scheduled_start_utc"),
        "decision": "WAIT",
        "bet_allowed": False,
        "market": "series_winner",
        "market_label": _market_label(fmt),
        "recommended_team": None,
        "candidate_team": None,
        "opponent": None,
        "confidence": "UNASSESSED",
        "model_status": "NOT_CALIBRATED",
        "numeric_probability": None,
        "is_calibrated_probability": False,
        "evidence": [],
        "blockers": [],
    }

    if len(teams) != 2 or not all(teams):
        base["decision"] = "PASS"
        base["blockers"].append("Не подтверждены обе команды серии.")
        return base

    team_a, team_b = (_name(teams[0]), _name(teams[1]))
    base["teams"] = [team_a, team_b]
    if not team_a or not team_b or team_a.casefold() == team_b.casefold():
        base["decision"] = "PASS"
        base["blockers"].append("Команды серии не являются двумя различными подтверждёнными идентификаторами.")
        return base
    status = str(fixture.get("status") or "").lower()
    if status != "not_started":
        base["blockers"].append(
            f"Серия не находится в подтверждённом предматчевом статусе: {status or 'UNKNOWN'}."
        )
        return base

    if fmt not in {"BO1", "BO3", "BO5"}:
        base["blockers"].append("Формат серии не подтверждён.")
        return base

    if history_source_status != "OK":
        base["decision"] = "PASS"
        base["blockers"].append(
            f"История OpenDota недоступна или неполна: {history_source_status}."
        )
        return base

    if schedule_source_status != "OK":
        base["blockers"].append(
            f"Расписание не прошло проверку обоих endpoints: {schedule_source_status}."
        )
        return base

    captured_dt = parse_time(captured_at)
    start_dt = parse_time(fixture.get("scheduled_start_utc"))
    if captured_dt is None or start_dt is None:
        base["blockers"].append("Не подтверждено UTC-время снимка или начала серии.")
        return base
    if start_dt <= captured_dt:
        base["blockers"].append(
            "Плановое начало уже наступило, но fixture всё ещё not_started; требуется перепроверка статуса."
        )
        return base

    if fixture.get("verification") == "USER_PROVIDED_LINK_NOT_FETCHED_BY_BOT":
        base["blockers"].append("Пользовательское расписание ещё не подтверждено источником.")
        return base

    form = form if isinstance(form, dict) else {}
    elo = elo if isinstance(elo, dict) else {}
    form_a = form.get(team_a) if isinstance(form.get(team_a), dict) else {}
    form_b = form.get(team_b) if isinstance(form.get(team_b), dict) else {}
    elo_a = elo.get(team_a) if isinstance(elo.get(team_a), dict) else {}
    elo_b = elo.get(team_b) if isinstance(elo.get(team_b), dict) else {}
    raw_counts = (
        form_a.get("games", 0), form_b.get("games", 0),
        elo_a.get("matches_in_sample", 0), elo_b.get("matches_in_sample", 0),
    )
    parsed_counts = [_nonnegative_count(value) for value in raw_counts]
    invalid_counts = any(value is None for value in parsed_counts)
    games_a, games_b, elo_games_a, elo_games_b = [
        value if value is not None else 0 for value in parsed_counts
    ]
    if invalid_counts:
        base["evidence"].append("Некорректные счётчики выборки отброшены; признаки требуют повторной проверки.")

    base["sample"] = {
        team_a: {"form_maps": games_a, "elo_maps": elo_games_a},
        team_b: {"form_maps": games_b, "elo_maps": elo_games_b},
    }
    rating_a = _finite_number(elo_a.get("rating"))
    rating_b = _finite_number(elo_b.get("rating"))
    rate_a = _finite_number(form_a.get("win_rate"))
    rate_b = _finite_number(form_b.get("win_rate"))
    rate_a = rate_a if rate_a is not None and 0.0 <= rate_a <= 1.0 else None
    rate_b = rate_b if rate_b is not None and 0.0 <= rate_b <= 1.0 else None
    signals = []

    # Evaluate each feature independently. A thin sample must downgrade a
    # candidate to WAIT, not short-circuit the analysis before a direction
    # can be identified.
    if (
        isinstance(rating_a, (int, float))
        and isinstance(rating_b, (int, float))
        and min(elo_games_a, elo_games_b) >= 2
    ):
        elo_delta = rating_a - rating_b
        if not math.isfinite(elo_delta):
            base["evidence"].append("Elo не сравнивается: разница рейтингов не является конечным числом.")
        elif abs(elo_delta) >= MIN_ELO_EDGE:
            signals.append({
                "feature": "descriptive_elo",
                "team": team_a if elo_delta > 0 else team_b,
                "summary": (
                    f"Elo: {team_a} {float(rating_a):.1f} — "
                    f"{team_b} {float(rating_b):.1f}; разница {abs(elo_delta):.1f}."
                ),
            })
        else:
            base["evidence"].append(
                f"Elo не показывает достаточного разрыва: {abs(elo_delta):.1f}."
            )
    else:
        base["evidence"].append(
            f"Elo не сравнивается: выборки {elo_games_a}/{elo_games_b}; "
            "для предварительного сравнения нужно минимум 2 наблюдения на сторону."
        )

    if (
        isinstance(rate_a, (int, float))
        and isinstance(rate_b, (int, float))
        and min(games_a, games_b) >= 2
    ):
        form_delta = float(rate_a) - float(rate_b)
        if abs(form_delta) >= MIN_FORM_EDGE:
            wins_a = _nonnegative_count(form_a.get("wins"))
            wins_b = _nonnegative_count(form_b.get("wins"))
            wins_a = wins_a if wins_a is not None and wins_a <= games_a else 0
            wins_b = wins_b if wins_b is not None and wins_b <= games_b else 0
            signals.append({
                "feature": "recent_map_form",
                "team": team_a if form_delta > 0 else team_b,
                "summary": (
                    f"Форма по последним картам: {team_a} {wins_a}/{games_a}; "
                    f"{team_b} {wins_b}/{games_b}."
                ),
            })
        else:
            base["evidence"].append(
                f"Недостаточное расхождение формы: {team_a} {float(rate_a):.2f}; "
                f"{team_b} {float(rate_b):.2f}."
            )
    else:
        base["evidence"].append(
            f"Форма не сравнивается: выборки {games_a}/{games_b}; "
            "для предварительного сравнения нужно минимум 2 карты на сторону."
        )

    h2h = _head_to_head(matches, team_a, team_b)
    if len(h2h) >= MIN_H2H_MAPS:
        h2h_wins = sum(1 for _, won, _ in h2h if won)
        h2h_rate = h2h_wins / len(h2h)
        if h2h_rate >= 0.67 or h2h_rate <= 0.33:
            signals.append({
                "feature": "head_to_head",
                "team": team_a if h2h_rate >= 0.67 else team_b,
                "summary": (
                    f"Личные карты: {team_a} {h2h_wins}/{len(h2h)} "
                    f"против {team_b}."
                ),
            })
        else:
            base["evidence"].append(
                f"Личные карты не дают устойчивого перевеса: {team_a} {h2h_wins}/{len(h2h)}."
            )
    else:
        base["evidence"].append("Личных карт недостаточно для отдельного вывода.")

    support_a = sum(1 for signal in signals if signal["team"] == team_a)
    support_b = sum(1 for signal in signals if signal["team"] == team_b)
    base["evidence"] = [signal["summary"] for signal in signals] + base["evidence"]

    if support_a >= 2 and support_b == 0:
        candidate = team_a
    elif support_b >= 2 and support_a == 0:
        candidate = team_b
    elif support_a > support_b:
        candidate = team_a
    elif support_b > support_a:
        candidate = team_b
    else:
        candidate = None

    base["candidate_team"] = candidate
    if candidate:
        base["opponent"] = team_b if candidate == team_a else team_a

    selected_signal_count = max(support_a, support_b)
    enough_sample_for_bet = min(games_a, games_b, elo_games_a, elo_games_b) >= MIN_TEAM_MAPS

    if support_a and support_b:
        base["confidence"] = "LOW"
        base["blockers"].append("Игровые признаки противоречат друг другу.")
    elif candidate and selected_signal_count >= 2 and enough_sample_for_bet:
        base["decision"] = "WAIT"
        base["confidence"] = "MEDIUM"
        base["blockers"].append(
            "Модель NOT_CALIBRATED: описательные признаки согласуются, "
            "но реальная ставка заблокирована до временной проверки и калибровки вероятностей."
        )
        base["reason"] = (
            f"Предварительный кандидат — {candidate}: "
            f"{selected_signal_count} игровых признака согласуются. "
            "Это направленный исследовательский сигнал, а не разрешение на ставку."
        )
    elif candidate:
        base["decision"] = "WAIT"
        base["confidence"] = "LOW"
        if selected_signal_count >= 2:
            base["blockers"].append(
                f"Кандидат {candidate} поддержан {selected_signal_count} признаками, "
                f"но выборка для BET недостаточна: форма {games_a}/{games_b}, "
                f"Elo {elo_games_a}/{elo_games_b}; требуется минимум {MIN_TEAM_MAPS} на сторону."
            )
        else:
            base["blockers"].append(
                f"Предварительный кандидат {candidate} поддержан только одним признаком; "
                "нужно второе подтверждение."
            )
    else:
        base["confidence"] = "NONE"
        base["blockers"].append(
            "Нет согласованного направленного преимущества по доступным признакам."
        )
    return base
