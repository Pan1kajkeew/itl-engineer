from __future__ import annotations

import base64
import json
import re
import mimetypes
import os
import signal
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .collector import SnapshotCollector
from .fixtures import add_fixture, read_fixtures, remove_fixture, upcoming_fixtures
from .access import (
    admin_chat_ids, approve_user, authorized_chat_ids, get_user,
    initialize_auth, is_admin, is_authorized, list_users, register_contact, set_user_status,
)
from .export import build_analysis_bundle
from .identity import canonical_team, tracked_team_names, tracked_teams_by_tier
from .live_worker import start_live_monitor
from .scheduler_watchdog import start_watchdog_thread
from .providers.opendota import fetch_match_details
from .schedule import sync_pandascore_fixtures
from .store import Store
from .scheduler_health import evaluate_scheduler_health
from .scheduler_remote import fetch_authoritative_scheduler_health
from .runtime_health import register_worker_start, record_worker_heartbeat
from .source_freshness import enrich_source_health

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
BOOTSTRAP_ADMIN_PHONE = os.getenv("BOOTSTRAP_ADMIN_PHONE", "").strip()
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_INBOX_REPOSITORY = os.getenv("GITHUB_INBOX_REPOSITORY", "").strip()
GITHUB_INBOX_BRANCH = os.getenv("GITHUB_INBOX_BRANCH", "main").strip()
MAX_INBOX_UPLOAD_BYTES = 15 * 1024 * 1024
ALLOWED_CHAT_IDS = {
    x.strip() for x in os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if x.strip()
}
OFFSET_FILE = Path(os.getenv("TELEGRAM_OFFSET_FILE", str(Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "telegram_offset.json")))
API = "https://api.telegram.org/bot{token}/{method}"

STOP_EVENT = threading.Event()


def _request_shutdown(signum, frame):
    print("Telegram bot shutdown requested:", signum)
    STOP_EVENT.set()


def telegram_http_error_info(exc):
    """Extract a safe Telegram API error summary without logging the bot token URL."""
    code = getattr(exc, "code", None)
    description = str(getattr(exc, "reason", "") or "")
    retry_after = None
    try:
        body = exc.read()
        if body:
            payload = json.loads(body.decode("utf-8", errors="replace"))
            description = str(payload.get("description") or description)
            retry_after = (payload.get("parameters") or {}).get("retry_after")
    except Exception:
        pass
    return code, description[:180], retry_after


def telegram_error_is_retryable(exc, code=None):
    if code is None:
        code = getattr(exc, "code", None)
    if code is not None:
        return int(code) == 429 or 500 <= int(code) <= 599
    return isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError))


def _api_url(method):
    if not BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    return API.format(token=BOT_TOKEN, method=method)


def telegram_call(method, params=None, timeout=30):
    query = urllib.parse.urlencode(params or {})
    url = _api_url(method) + (("?" + query) if query else "")
    request = urllib.request.Request(url)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", f"Telegram {method} failed"))
    return payload.get("result")


def send_message(chat_id, text, reply_markup=None):
    params = {"chat_id": str(chat_id), "text": text}
    if reply_markup is not None:
        params["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    body = urllib.parse.urlencode(params).encode()
    request = urllib.request.Request(_api_url("sendMessage"), data=body)
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram sendMessage failed"))
    return payload.get("result")


def _inline_keyboard(rows):
    return {"inline_keyboard": rows}


def _contact_keyboard():
    return {
        "keyboard": [[{
            "text": "📱 Подтвердить номер телефона",
            "request_contact": True,
        }]],
        "resize_keyboard": True,
        "one_time_keyboard": True,
        "input_field_placeholder": "Подтвердите свой номер",
    }


def _main_keyboard(admin=False):
    rows = [
        [
            {"text": "📥 Получить снимок", "callback_data": "panel:snapshot"},
            {"text": "📦 Пакет для ChatGPT", "callback_data": "panel:bundle"},
        ],
        [
            {"text": "📅 Расписание", "callback_data": "panel:schedule"},
            {"text": "🩺 Статус системы", "callback_data": "panel:status"},
        ],
        [{"text": "📊 Отслеживаемые команды", "callback_data": "panel:teams"}],
    ]
    if admin:
        rows.extend([
            [
                {"text": "👥 Заявки доступа", "callback_data": "panel:requests"},
                {"text": "🔐 Пользователи", "callback_data": "panel:users"},
            ],
            [{"text": "⚙️ Админ-панель", "callback_data": "panel:admin"}],
        ])
    return _inline_keyboard(rows)


def _edit_message(chat_id, message_id, text, reply_markup=None):
    params = {"chat_id": str(chat_id), "message_id": int(message_id), "text": text}
    if reply_markup is not None:
        params["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    return telegram_call("editMessageText", params)


def _notify_pending_user(user):
    markup = _inline_keyboard([[
        {"text": "✅ Разрешить", "callback_data": f"access:approve:{user['telegram_user_id']}"},
        {"text": "⛔ Отклонить", "callback_data": f"access:reject:{user['telegram_user_id']}"},
    ]])
    message = (
        "🔔 ЗАПРОС ДОСТУПА\n"
        f"Имя: {user.get('display_name') or 'не указано'}\n"
        f"Телефон: {user.get('phone_e164')}\n"
        f"Telegram ID: {user.get('telegram_user_id')}\n"
        "Подтверди или отклони доступ."
    )
    for admin_chat in admin_chat_ids():
        try:
            send_message(admin_chat, message, reply_markup=markup)
        except Exception as exc:
            print("Admin access request delivery failed:", type(exc).__name__)


def _process_contact(message):
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    contact = message.get("contact") or {}
    chat_id = str(chat.get("id", ""))
    sender_id = sender.get("id")
    if chat.get("type") != "private":
        send_message(chat_id, "Авторизация доступна только в личном чате с ботом.")
        return
    if not sender_id or contact.get("user_id") is None or int(contact.get("user_id")) != int(sender_id):
        send_message(
            chat_id,
            "Нужен именно ваш собственный контакт. Нажмите кнопку подтверждения телефона и отправьте контакт Telegram.",
            reply_markup=_contact_keyboard(),
        )
        return

    display_name = " ".join(
        x for x in (sender.get("first_name"), sender.get("last_name")) if x
    )
    state, user = register_contact(
        sender_id,
        chat_id,
        contact.get("phone_number"),
        display_name,
        BOOTSTRAP_ADMIN_PHONE,
    )
    if state == "ADMIN_BOOTSTRAPPED":
        send_message(
            chat_id,
            "✅ Номер подтверждён. Вы назначены главным администратором.\n"
            "Откройте админ-панель ниже.",
            reply_markup={"remove_keyboard": True},
        )
        send_message(
            chat_id,
            "🎛 DOTA 2 INTELLIGENCE · ADMIN",
            reply_markup=_main_keyboard(admin=True),
        )
    elif state == "ALREADY_APPROVED":
        send_message(
            chat_id,
            "✅ Доступ уже подтверждён.",
            reply_markup={"remove_keyboard": True},
        )
        send_message(chat_id, "Главное меню", reply_markup=_main_keyboard(admin=is_admin(chat_id)))
    elif state == "PENDING":
        send_message(
            chat_id,
            "🕓 Номер получен. Запрос отправлен администратору. "
            "Доступ откроется после его подтверждения.",
            reply_markup={"remove_keyboard": True},
        )
        _notify_pending_user(user)
    elif state == "BLOCKED":
        send_message(chat_id, "⛔ Доступ заблокирован администратором.")
    else:
        send_message(
            chat_id,
            "Не удалось подтвердить номер. Отправьте собственный контакт Telegram.",
            reply_markup=_contact_keyboard(),
        )


def _scheduler_health_for_request(scheduler_snapshot, now=None):
    """Re-evaluate persisted schedule heartbeat at request time, not snapshot capture time."""
    source = scheduler_snapshot if isinstance(scheduler_snapshot, dict) else {}
    captured = now or datetime.now(timezone.utc).isoformat()
    return evaluate_scheduler_health(
        source.get("last_successful_run_at_utc"),
        captured,
        trigger_event=source.get("observed_trigger", "unknown"),
        run_id=source.get("current_run_id"),
        run_number=source.get("current_run_number"),
        expected_interval_seconds=source.get("expected_interval_seconds", 300),
        grace_intervals=source.get("grace_intervals", 3),
    )


def _scheduler_status_line(scheduler):
    scheduler = scheduler if isinstance(scheduler, dict) else {}
    age = scheduler.get("age_seconds")
    age_lower_bound = scheduler.get("last_successful_run_age_lower_bound_seconds")
    if age is not None:
        age_label = f"{int(age)}s"
    elif age_lower_bound is not None:
        age_label = f"≥{int(age_lower_bound)}s"
    else:
        age_label = "UNKNOWN"

    last_success = scheduler.get("last_successful_run_at_utc") or "UNKNOWN"
    missed = scheduler.get("estimated_missed_intervals")
    missed_lower_bound = scheduler.get("estimated_missed_intervals_lower_bound")
    if missed is not None:
        missed_label = str(int(missed))
    elif missed_lower_bound is not None:
        missed_label = f"≥{int(missed_lower_bound)}"
    else:
        missed_label = "UNKNOWN"
    status = scheduler.get("status", "UNKNOWN")
    trigger = scheduler.get("observed_trigger", "UNKNOWN")
    reason = scheduler.get("reason_code", "UNKNOWN")
    lookup = scheduler.get("remote_lookup_status", "UNKNOWN")
    native_status = scheduler.get("native_schedule_status", "UNKNOWN")
    fallback_status = scheduler.get("fallback_dispatch_status", "UNKNOWN")
    cadence_source = scheduler.get("effective_cadence_source", "UNKNOWN")
    latest_number = scheduler.get("latest_schedule_run_number")
    latest_status = scheduler.get("latest_schedule_run_status")
    latest_conclusion = scheduler.get("latest_schedule_run_conclusion")
    latest_label = (
        f"#{latest_number} {latest_status}/{latest_conclusion or 'in-progress'}"
        if latest_number is not None else "UNKNOWN"
    )
    return (
        f"Actions cadence: {status} · last source: {cadence_source} · "
        f"native schedule: {native_status} · fallback: {fallback_status} · "
        f"trigger: {trigger} · lookup: {lookup} · latest native: {latest_label} · "
        f"last success: {last_success} · "
        f"age: {age_label} · missed: {missed_label} · reason: {reason}"
    )


def _source_freshness_label(source_row):
    row = source_row if isinstance(source_row, dict) else {}
    freshness = row.get("freshness") if isinstance(row.get("freshness"), dict) else {}
    status = freshness.get("status") or row.get("status") or "UNKNOWN"
    age = freshness.get("age_seconds")
    threshold = freshness.get("stale_after_seconds")
    if age is None or threshold is None:
        age_label = "age UNKNOWN"
    else:
        age_label = f"age {int(age)}s / limit {int(threshold)}s"
    return f"{status} ({age_label})"


def _send_status(chat_id):
    path = _latest_snapshot()
    if not path:
        send_message(chat_id, "🩺 Система доступна. Снимков ещё нет. Нажмите «Получить снимок».")
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    health = enrich_source_health(data.get("source_health", {}))
    scheduler_snapshot = health.get("GitHubActionsScheduler") or data.get("scheduler_health") or {}
    # Render has a separate persistent disk and cannot read the GitHub runner's
    # encrypted SQLite heartbeat. Query the Actions workflow history directly.
    # An API/network failure returns UNKNOWN instead of trusting a stale local snapshot.
    scheduler = fetch_authoritative_scheduler_health()
    scheduler["snapshot_recorded_status"] = scheduler_snapshot.get("status", "UNKNOWN")
    scheduler_status_line = _scheduler_status_line(scheduler)
    q = data.get("data_quality", {})
    calibration = data.get("calibration") or {}
    calibration_counts = calibration.get("sample_counts") or {}
    calibration_metrics = calibration.get("metrics") or {}
    calibrated_holdout = calibration_metrics.get("calibrated_holdout") or {}
    failed_gates = calibration.get("failed_quality_gates") or []
    team_coverage = calibration.get("team_coverage") or {}
    owner_top10_coverage = (
        calibration.get("owner_team_coverage")
        or data.get("owner_top10_team_coverage")
        or {}
    )
    owner_top10_rows = owner_top10_coverage.get("teams") or []
    calibrated_team_universe = calibration.get("team_universe") or {}
    calibration_selection = calibration.get("calibration_selection") or {}
    map_probability_forecasts = data.get("map_probability_forecasts") or []
    calibrated_map_forecasts = [
        row for row in map_probability_forecasts
        if row.get("status") == "CALIBRATED"
        and row.get("radiant_win_probability") is not None
        and row.get("dire_win_probability") is not None
    ]
    store = Store()
    telegram_heartbeat = store.get_state("telegram_worker_heartbeat_utc")
    live_heartbeat = store.get_state("live_monitor_heartbeat_utc")
    render_runtime = store.get_state("render_worker_runtime", {}) or {}
    decision = data.get("decision") or {}
    series_pick = decision.get("recommended_team")
    series_market = decision.get("market") or "series_winner"
    series_decision = str(decision.get("series") or "WAIT").upper()
    fixture_row = None
    if decision.get("fixture_id"):
        fixture_row = next(
            (
                row for row in ((data.get("team_analysis") or {}).get("fixture_lean") or [])
                if str(row.get("fixture_id")) == str(decision.get("fixture_id"))
            ),
            None,
        )
    candidate = (fixture_row or {}).get("candidate_team") or decision.get("candidate_team")
    blockers = (fixture_row or {}).get("blockers") or []
    if series_decision == "BET" and series_pick:
        series_line = f"🎯 СЕРИЯ: BET — {series_pick} — {(fixture_row or {}).get('market_label') or series_market}"
    elif candidate:
        candidate_market = (fixture_row or {}).get("market_label") or decision.get("candidate_market_label") or "победитель серии"
        series_line = f"🟡 СЕРИЯ: WAIT — предварительный кандидат: {candidate} · {candidate_market}"
    else:
        series_line = "⏸ СЕРИЯ: WAIT — подтверждённой команды для сигнала пока нет"
    map_decision = decision.get("current_map") or "WAIT"
    map_team = decision.get("map_recommended_team")
    if map_decision == "BET" and map_team:
        map_line = f"🗺 КАРТА: BET — {map_team} — победитель текущей карты"
    else:
        map_line = "🗺 КАРТА: WAIT — нужен подтверждённый live match ID и драфт"
    if calibrated_map_forecasts:
        baseline_rows = calibrated_map_forecasts[:2]
        baseline_line = " · ".join(
            f"ID {row.get('match_id')}: {row.get('radiant_team')} "
            f"{float(row.get('radiant_win_probability')):.1%} / "
            f"{row.get('dire_team')} {float(row.get('dire_win_probability')):.1%}"
            for row in baseline_rows
        )
        map_probability_line = (
            f"Предматчевая базовая оценка карт (не live probability): {baseline_line}"
        )
    else:
        map_probability_line = (
            "Предматчевая оценка карты: WAIT — нет подтверждённой свежей карты "
            "с достаточной историей обеих команд."
        )
    reasons = decision.get("reason") or blockers
    reason_line = "; ".join(str(x) for x in reasons[:2]) if isinstance(reasons, list) else str(reasons)
    owner_top10_lines = []
    for row in owner_top10_rows:
        metrics = row.get("holdout_metrics") or {}
        accuracy_ci = metrics.get("accuracy_95_ci_wilson") or {}
        accuracy_ci_text = (
            f"{float(accuracy_ci['lower']):.1%}–{float(accuracy_ci['upper']):.1%}"
            if accuracy_ci.get("lower") is not None and accuracy_ci.get("upper") is not None
            else "n/a"
        )
        metrics_text = (
            f"Brier {metrics.get('brier_score', 'n/a')} · "
            f"BSkill {metrics.get('brier_skill_vs_constant_50', 'n/a')} · "
            f"LogLoss {metrics.get('log_loss', 'n/a')} · "
            f"ECE-5 {metrics.get('ece_5_bins', 'n/a')} · "
            f"Acc {float(metrics.get('accuracy_at_50pct')):.1%} "
            f"(95% CI {accuracy_ci_text})"
            if metrics.get("accuracy_at_50pct") is not None
            else "метрики holdout пока недостаточны"
        )
        owner_top10_lines.append(
            f"• {row.get('canonical_name', 'UNKNOWN')} "
            f"[rank {row.get('source_rank', '?')}] · "
            f"train/cal/test {row.get('train_maps', 0)}/"
            f"{row.get('calibration_maps', 0)}/{row.get('holdout_maps', 0)} · "
            f"{row.get('temporal_coverage_status', row.get('status', 'UNKNOWN'))}\n"
            f"  {metrics_text}"
        )
    owner_top10_text = (
        "ВЛАДЕЛЬЧЕСКИЙ TOP-10 · один общий map-model, не 10 отдельных моделей:\n"
        + "\n".join(owner_top10_lines)
        if owner_top10_lines
        else "ВЛАДЕЛЬЧЕСКИЙ TOP-10: диагностика отсутствует."
    )
    text = (
        "🩺 DOTA 2 INTELLIGENCE · STATUS\n"
        f"Telegram worker heartbeat: {telegram_heartbeat or 'UNKNOWN'}\n"
        f"Live monitor heartbeat: {live_heartbeat or 'UNKNOWN'}\n"
        "Runtime owner: GitHub Actions only · state: encrypted Actions artifact\n"
        f"OpenDota history: {_source_freshness_label(health.get('OpenDotaProMatches'))}\n"
        f"OpenDota live: {_source_freshness_label(health.get('OpenDotaLive'))}\n"
        f"OpenDota Teams: {_source_freshness_label(health.get('OpenDotaTeams'))}\n"
        f"PandaScore fixtures: {_source_freshness_label(health.get('PandaScoreSchedule'))}\n"
        f"OpenDota Match Details: {_source_freshness_label(health.get('OpenDotaMatchDetails'))}\n"
        f"{scheduler_status_line}\n"
        f"Core/extended: {len(tracked_team_names())} · OpenDota /teams: "
        f"{(data.get('team_universe') or {}).get('returned_count', 0)} "
        f"(active: {(data.get('team_universe') or {}).get('active_count', 0)})\n"
        f"Исторический Top-N: {calibrated_team_universe.get('team_count_returned', team_coverage.get('top_n_requested', 0))}/"
        f"{calibrated_team_universe.get('top_n_requested', 10)} · active ≤180d: "
        f"{calibrated_team_universe.get('active_180d_count', team_coverage.get('top_n_active', 0))} · "
        f"recent ≤365d: {calibrated_team_universe.get('recent_365d_count', team_coverage.get('top_n_recent_365d', 0))}\n"
        f"Карт в истории tracked: {q.get('tracked_history_maps', 0)} · Grade: {q.get('map_grade_counts', {})}\n"
        f"Историческая калибровка карт: {calibration.get('model_status', 'NOT_INITIALIZED')} · "
        f"выборка: {calibration_counts.get('total', 0)} · новых с последнего fit: "
        f"{calibration.get('new_maps_since_last_fit', 0)}\n"
        f"Метрики holdout: Brier {calibrated_holdout.get('brier_score', 'n/a')} · "
        f"LogLoss {calibrated_holdout.get('log_loss', 'n/a')} · ECE {calibrated_holdout.get('ece_10_bins', 'n/a')}\n"
        f"Проваленные пороги: {', '.join(failed_gates) if failed_gates else 'нет/не оценивались'}\n"
        f"Platt L2: {calibration_selection.get('selected_l2', 'n/a')} · "
        f"временных CV-folds: {calibration_selection.get('fold_count', 0)}\n"
        f"Top-N history coverage: история {team_coverage.get('top_n_with_lookback_history', 0)}/"
        f"{team_coverage.get('top_n_requested', 0)} · достаточный holdout "
        f"{team_coverage.get('top_n_with_minimum_holdout_sample', 0)} · active "
        f"{team_coverage.get('top_n_active', 0)}\n"
        f"Owner Top-10: история {owner_top10_coverage.get('top_n_with_lookback_history', 0)}/"
        f"{owner_top10_coverage.get('top_n_requested', 0)} · holdout ≥30 "
        f"{owner_top10_coverage.get('top_n_with_minimum_holdout_sample', 0)}/"
        f"{owner_top10_coverage.get('top_n_requested', 0)}\n"
        f"{owner_top10_text}\n"
        f"Live-игр: {q.get('live_games', 0)} · свежих: {q.get('live_fresh', 0)}\n"
        f"Снимок: {data.get('captured_at_utc')}\n"
        f"{series_line}\n"
        f"{map_line}\n"
        f"{map_probability_line}\n"
        f"Основание: {reason_line or 'Недостаточно данных.'}\n"
        "Серия: NOT_CALIBRATED. Калибровка карт сама по себе не разрешает BET по серии; "
        "численные вероятности и реальные BET-сигналы остаются заблокированы до отдельной проверки. "
        "Сравнение BetBoom/PARI — отдельный benchmark и пока не подключено."
    )
    # Keep each Telegram message below the Bot API's 4096-character text limit.
    message = ""
    for line in text.split("\n"):
        if len(message) + len(line) + 1 > 3800:
            send_message(chat_id, message.rstrip())
            message = ""
        message += line + "\n"
    if message.strip():
        send_message(chat_id, message.rstrip())


def _send_fixtures(chat_id):
    fixtures = upcoming_fixtures(hours=24 * 7)
    if not fixtures:
        send_message(chat_id, "📅 На ближайшие 7 дней подтверждённых серий среди отслеживаемых команд нет.")
        return
    path = _latest_snapshot()
    snapshot = {}
    if path:
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            snapshot = {}
    assessments = {
        str(row.get("fixture_id")): row
        for row in ((snapshot.get("team_analysis") or {}).get("fixture_lean") or [])
        if row.get("fixture_id") is not None
    }
    lines = ["📅 РАСПИСАНИЕ И НАПРАВЛЕНИЕ · UTC"]
    for row in fixtures[:15]:
        teams = " — ".join(row.get("teams") or [])
        assessment = assessments.get(str(row.get("id"))) or {}
        decision = str(assessment.get("decision") or "WAIT").upper()
        recommended = assessment.get("recommended_team")
        candidate = assessment.get("candidate_team")
        market = assessment.get("market_label") or f"победитель серии {row.get('series_format') or 'UNKNOWN'}"
        if decision == "BET" and recommended:
            verdict = f"✅ BET: {recommended} — {market}"
        elif candidate:
            verdict = f"🟡 WAIT: кандидат {candidate}"
        else:
            blockers = assessment.get("blockers") or ["нет подтверждённого направленного преимущества"]
            verdict = f"⏸ WAIT: {blockers[0]}"
        lines.append(
            f"• {teams}\n  {row.get('scheduled_start_utc')} · "
            f"{row.get('series_format', 'UNKNOWN')} · {row.get('status', 'scheduled')}\n  {verdict}"
        )
    send_message(chat_id, "\n".join(lines))


def _send_team_list(chat_id):
    groups = tracked_teams_by_tier()
    core = groups.get("core", [])
    extended = groups.get("extended", [])
    snapshot = {}
    path = _latest_snapshot()
    if path:
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            snapshot = {}
    top_rows = snapshot.get("top_150_teams") or []
    universe = snapshot.get("team_universe") or {}
    lines = [
        "📊 DOTA 2 INTELLIGENCE · TEAM UNIVERSE",
        f"Уникальных отслеживаемых команд: {len(tracked_team_names())}",
        f"OpenDota Top 150: {len(top_rows)} · статус: {universe.get('status', 'UNKNOWN')}",
        "",
        f"🎯 ЗАКРЕПЛЁННЫЙ ФОКУС ({len(core) + len(extended)}):",
    ]
    lines.extend(f"• {name}" for name in core + extended)
    lines.extend(["", "🏆 OPEN DOTA RATING · TOP 150:"])
    for row in top_rows:
        activity = row.get("activity_status") or "UNKNOWN"
        rating = row.get("rating")
        rating_text = f" · рейтинг {rating}" if rating is not None else ""
        lines.append(
            f"{row.get('rank', '?')}. {row.get('name', 'UNKNOWN')}"
            f"{rating_text} · {activity}"
        )
    if not top_rows:
        lines.append("Список рейтинга пока не получен; используется закреплённый список.")
    lines.extend([
        "",
        "Позиция в OpenDota — рейтинг источника, не наша вероятность победы.",
        "Неактивные/неизвестные команды сохраняются для истории, но требуют отдельной проверки формы и состава.",
        "Кандидат ≠ разрешение на ставку: BET заблокирован до калибровки модели.",
    ])
    message = ""
    chunks = []
    for line in lines:
        if len(message) + len(line) + 1 > 3500:
            chunks.append(message.rstrip())
            message = ""
        message += line + "\n"
    if message:
        chunks.append(message.rstrip())
    for index, chunk in enumerate(chunks):
        markup = _main_keyboard(admin=is_admin(chat_id)) if index == len(chunks) - 1 else None
        send_message(chat_id, chunk, reply_markup=markup)


def _send_pending_requests(chat_id):
    pending = list_users(status="pending")
    if not pending:
        send_message(chat_id, "👥 Новых запросов доступа нет.")
        return
    send_message(chat_id, f"👥 ОЖИДАЮТ ПОДТВЕРЖДЕНИЯ: {len(pending)}")
    for user in pending[:20]:
        markup = _inline_keyboard([[
            {"text": "✅ Разрешить", "callback_data": f"access:approve:{user['telegram_user_id']}"},
            {"text": "⛔ Отклонить", "callback_data": f"access:reject:{user['telegram_user_id']}"},
        ]])
        send_message(
            chat_id,
            f"{user.get('display_name') or 'Пользователь'} · {user.get('phone_e164')} · ID {user['telegram_user_id']}",
            reply_markup=markup,
        )


def _send_users(chat_id):
    users = list_users()
    if not users:
        send_message(chat_id, "Пользователей пока нет.")
        return
    send_message(chat_id, f"🔐 ПОЛЬЗОВАТЕЛИ · {len(users)}")
    for user in users[:30]:
        text = (
            f"{user.get('display_name') or 'Без имени'} · {user.get('phone_e164')}\n"
            f"Роль: {user.get('role')} · Статус: {user.get('status')} · ID: {user.get('telegram_user_id')}"
        )
        if user.get("role") != "admin" and user.get("status") == "approved":
            markup = _inline_keyboard([[
                {"text": "🚫 Заблокировать", "callback_data": f"user:block:{user['telegram_user_id']}"}
            ]])
        elif user.get("role") != "admin" and user.get("status") == "blocked":
            markup = _inline_keyboard([[
                {"text": "✅ Разблокировать", "callback_data": f"user:approve:{user['telegram_user_id']}"}
            ]])
        else:
            markup = None
        send_message(chat_id, text, reply_markup=markup)


def _handle_callback(query):
    query_id = query.get("id")
    sender = query.get("from") or {}
    sender_id = sender.get("id")
    message = query.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id", ""))
    data = str(query.get("data") or "")
    if not query_id or not sender_id:
        return
    if not is_authorized(chat_id):
        telegram_call("answerCallbackQuery", {"callback_query_id": query_id, "text": "Нет доступа"})
        return

    admin = is_admin(chat_id)
    parts = data.split(":")
    action = parts[0] if parts else ""

    if action == "access" and len(parts) == 3 and admin:
        target_id = int(parts[2])
        if parts[1] == "approve":
            changed = approve_user(target_id, sender_id)
            answer = "Доступ разрешён" if changed else "Заявка уже обработана"
            target_text = "✅ Администратор разрешил доступ. Напишите /start."
        elif parts[1] == "reject":
            changed = set_user_status(target_id, "blocked")
            answer = "Заявка отклонена" if changed else "Заявка уже обработана"
            target_text = "⛔ Доступ отклонён администратором."
        else:
            answer = "Неизвестное действие"
            target_text = ""
        if target_text:
            target = get_user(target_id)
            if target:
                try:
                    send_message(target["chat_id"], target_text)
                except Exception:
                    pass
        try:
            _edit_message(chat_id, message.get("message_id"), f"Заявка {target_id}: {answer}")
        except Exception:
            pass
        telegram_call("answerCallbackQuery", {"callback_query_id": query_id, "text": answer})
        return

    if action == "user" and len(parts) == 3 and admin:
        target_id = int(parts[2])
        status = "blocked" if parts[1] == "block" else "approved"
        changed = set_user_status(target_id, status)
        answer = ("Пользователь заблокирован" if status == "blocked" else "Доступ восстановлен") if changed else "Изменение не выполнено"
        target = get_user(target_id)
        if target:
            try:
                send_message(target["chat_id"], "⛔ Доступ заблокирован." if status == "blocked" else "✅ Доступ восстановлен.")
            except Exception:
                pass
        telegram_call("answerCallbackQuery", {"callback_query_id": query_id, "text": answer})
        return

    if action == "panel":
        panel_action = parts[1] if len(parts) > 1 else "home"
        if panel_action == "snapshot":
            telegram_call("answerCallbackQuery", {"callback_query_id": query_id, "text": "Собираю данные"})
            _send_snapshot(chat_id)
            return
        if panel_action == "bundle":
            telegram_call("answerCallbackQuery", {"callback_query_id": query_id, "text": "Формирую ZIP"})
            _send_bundle(chat_id)
            return
        if panel_action == "status":
            _send_status(chat_id)
        elif panel_action == "schedule":
            _send_fixtures(chat_id)
        elif panel_action == "teams":
            _send_team_list(chat_id)
        elif panel_action == "requests" and admin:
            _send_pending_requests(chat_id)
        elif panel_action == "users" and admin:
            _send_users(chat_id)
        elif panel_action == "admin" and admin:
            send_message(chat_id, "⚙️ АДМИНИСТРАТОР\nУправление запросами и доступом:", reply_markup=_main_keyboard(admin=True))
        else:
            send_message(chat_id, "Главное меню", reply_markup=_main_keyboard(admin=admin))
        telegram_call("answerCallbackQuery", {"callback_query_id": query_id})
        return

    telegram_call("answerCallbackQuery", {"callback_query_id": query_id, "text": "Команда не распознана"})



def send_document(chat_id, path, caption):
    boundary = "----ITL-Dota2-" + uuid.uuid4().hex
    fields = [("chat_id", str(chat_id)), ("caption", caption)]
    chunks = []
    for key, value in fields:
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
        )
    file_path = Path(path)
    mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    chunks.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{file_path.name}\"\r\nContent-Type: {mime_type}\r\n\r\n".encode()
    )
    chunks.extend([file_path.read_bytes(), b"\r\n", f"--{boundary}--\r\n".encode()])
    request = urllib.request.Request(
        _api_url("sendDocument"),
        data=b"".join(chunks),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram sendDocument failed"))
    return payload.get("result")


def _load_offset():
    try:
        return int(json.loads(OFFSET_FILE.read_text(encoding="utf-8")).get("offset", 0))
    except Exception:
        return 0


def _save_offset(offset):
    OFFSET_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = OFFSET_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps({"offset": offset}), encoding="utf-8")
    temp.replace(OFFSET_FILE)


def _help():
    return (
        "Dota 2 Team Intelligence\n"
        "/snapshot или /pull — собрать и отправить JSON-снимок\n"
        "/bundle — ZIP с последним снимком и свежими checkpoint-файлами для ChatGPT\n"
        "/last — отправить последний снимок\n"
        "/match MATCH_ID — подробный файл по конкретной карте\n"
        "/prompt — отправить инструкцию для анализа JSON в ChatGPT\n"
        "/status — состояние источников и решения\n"
        "/teams — список восьми отслеживаемых команд\n"
        "/fixtures или /schedule — список расписания\n"
        "/sync — обновить расписание из PandaScore\n"
        "/addfixture TEAM1|TEAM2|YYYY-MM-DDTHH:MM:SSZ|BO3|SOURCE|URL\n"
        "/removefixture ID — удалить расписание\n"
        "/id — показать chat ID\n"
        "Автоматические live checkpoint-файлы отправляются только при свежих данных. "
        "Букмекерские источники отключены."
    )


def _latest_snapshot():
    path = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "latest.json"
    return path if path.exists() else None


def _send_snapshot(chat_id):
    snapshot, path = SnapshotCollector().build()
    counts = snapshot.get("data_quality", {})
    forms = (snapshot.get("team_analysis") or {}).get("form") or {}

    def form_line(team):
        row = forms.get(team) or {}
        games = int(row.get("games") or 0)
        wins = int(row.get("wins") or 0)
        if not games:
            return f"{team}: нет валидной выборки"
        rate = round(wins / games * 100)
        filled = round(rate / 10)
        bar = "█" * filled + "░" * (10 - filled)
        return f"{team}: {bar} {wins}/{games} побед ({rate}%, описательно)"

    caption = (
        "🛰 DOTA 2 INTELLIGENCE · СНИМОК\n"
        f"⏱ {snapshot['captured_at_utc']}\n"
        f"📚 Исторических карт: {counts.get('tracked_history_maps', 0)}\n"
        f"🔴 Live-игр: {counts.get('live_games', 0)} · свежих: {counts.get('live_fresh', 0)}\n\n"
        "📊 ФОРМА ПОСЛЕДНИХ КАРТ\n"
        + chr(10).join(form_line(team) for team in tracked_team_names()) + "\n\n"
        "⛔ РЕШЕНИЕ: НЕ СТАВИТЬ СЕЙЧАС\n"
        "Причина: модель не прошла временную валидацию и калибровку.\n"
        "Букмекерские данные и коэффициенты не используются."
    )
    send_message(chat_id, caption, reply_markup=_main_keyboard(admin=is_admin(chat_id)))
    send_document(
        chat_id,
        path,
        "📦 JSON-снимок с источниками, качеством данных, сериями, картами и контрольными отметками.",
    )




def _send_bundle(chat_id):
    if not _latest_snapshot():
        SnapshotCollector().build()
    path, manifest = build_analysis_bundle()
    caption = (
        "Dota 2 analysis bundle\n"
        f"Snapshot: {manifest.get('snapshot_captured_at_utc')}\n"
        f"Files: {len(manifest.get('included_files', []))}\n"
        "Contains JSON evidence and analysis prompt; excludes tokens and SQLite."
    )
    send_document(chat_id, path, caption)

def is_target_match_details(match):
    if not isinstance(match, dict):
        return False
    return bool(
        canonical_team(match.get("radiant_name"))
        or canonical_team(match.get("dire_name"))
    )


def _send_match_details(chat_id, match_id):
    if not str(match_id).isdigit():
        send_message(chat_id, "Формат: /match 1234567890 — укажи числовой OpenDota match ID.")
        return

    result = fetch_match_details(int(match_id))
    if result.get("status") != "OK" or not isinstance(result.get("match"), dict):
        http_status = (result.get("meta") or {}).get("http_status")
        send_message(chat_id, f"OpenDota не вернул детали матча {match_id}. HTTP: {http_status or 'unknown'}.")
        return

    match = result["match"]
    if not is_target_match_details(match):
        send_message(chat_id, "Этот матч не относится ни к одной из восьми отслеживаемых команд. Файл не отправлен.")
        return

    captured = datetime.now(timezone.utc).isoformat()
    report = {
        "schema_version": 1,
        "report_type": "DOTA2_SINGLE_MAP_POSTMATCH_DETAILS",
        "captured_at_utc": captured,
        "source": "OpenDotaMatchDetails",
        "source_meta": result.get("meta"),
        "match_id": str(match.get("match_id") or match_id),
        "teams": [match.get("radiant_name"), match.get("dire_name")],
        "tracked_teams": [
            name for name in (canonical_team(match.get("radiant_name")), canonical_team(match.get("dire_name")))
            if name
        ],
        "match": match,
        "bookmaker_data_used": False,
        "decision": "NO_PICK",
        "decision_reason": "This is a post-match evidence file, not a calibrated prediction.",
    }
    output = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "maps"
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = output / f"map_{match_id}_{stamp}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    players = match.get("players") or []
    purchases = sum(
        len(player.get("purchase_log") or [])
        for player in players if isinstance(player, dict)
    )
    caption = (
        f"POST-MATCH MAP | {' — '.join(x for x in report['teams'] if x)}\\n"
        f"Match ID: {match_id} | Duration: {match.get('duration')}s\\n"
        f"Patch: {match.get('patch')} | Players: {len(players)} | Purchase events: {purchases}\\n"
        "Decision: NO_PICK"
    )
    send_document(chat_id, path, caption)


def _github_inbox_upload(filename, content):
    if not GITHUB_TOKEN:
        return None
    if not GITHUB_INBOX_REPOSITORY or "/" not in GITHUB_INBOX_REPOSITORY:
        return None

    # Reports may contain personal or proprietary information. Never upload
    # them to a public repository or an unverified destination.
    metadata_url = f"https://api.github.com/repos/{GITHUB_INBOX_REPOSITORY}"
    metadata_request = urllib.request.Request(
        metadata_url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ITL-Dota2-Telegram-Inbox",
        },
    )
    with urllib.request.urlopen(metadata_request, timeout=30) as response:
        metadata = json.loads(response.read().decode("utf-8"))
    if metadata.get("private") is not True:
        raise RuntimeError("GitHub inbox repository must be private")

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)[:100] or "telegram_upload.bin"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    relative_path = f"data/inbox/{stamp}_{uuid.uuid4().hex[:8]}_{safe_name}"
    url = f"https://api.github.com/repos/{GITHUB_INBOX_REPOSITORY}/contents/{relative_path}"
    payload = {
        "message": f"data: add Telegram inbox file {safe_name}",
        "content": base64.b64encode(content).decode("ascii"),
        "branch": GITHUB_INBOX_BRANCH,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "ITL-Dota2-Telegram-Inbox",
        },
        method="PUT",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))
    return result.get("content", {}).get("html_url")


def _receive_telegram_document(message):
    document = message.get("document") or {}
    file_id = document.get("file_id")
    original_name = Path(str(document.get("file_name") or "upload.bin")).name
    extension = Path(original_name).suffix.lower()
    allowed = {".json", ".zip", ".csv", ".txt", ".md"}
    if extension not in allowed:
        send_message(
            message["chat"]["id"],
            "⛔ Принимаю только .json, .zip, .csv, .txt и .md. "
            "Экспортируй отчёт в один из этих форматов.",
        )
        return
    try:
        reported_size = int(document.get("file_size") or 0)
    except (TypeError, ValueError):
        reported_size = 0
    if reported_size > MAX_INBOX_UPLOAD_BYTES:
        send_message(message["chat"]["id"], "Файл больше 15 МБ. Уменьши архив и отправь повторно.")
        return
    if not file_id:
        send_message(message["chat"]["id"], "Telegram не передал file_id документа.")
        return

    file_meta = telegram_call("getFile", {"file_id": file_id})
    file_path = file_meta.get("file_path")
    if not file_path:
        send_message(message["chat"]["id"], "Telegram не вернул путь к файлу.")
        return
    download_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    with urllib.request.urlopen(download_url, timeout=45) as response:
        content = response.read(MAX_INBOX_UPLOAD_BYTES + 1)
    if len(content) > MAX_INBOX_UPLOAD_BYTES:
        send_message(message["chat"]["id"], "Файл больше 15 МБ. Уменьши архив и отправь повторно.")
        return

    inbox = Path(os.getenv("DATA_DIR", "data/runtime")) / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", original_name)[:100] or "upload.bin"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    local_path = inbox / f"{stamp}_{message['from']['id']}_{safe_name}"
    local_path.write_bytes(content)

    try:
        github_url = _github_inbox_upload(original_name, content)
    except Exception as exc:
        print("GitHub inbox upload failed:", type(exc).__name__)
        github_url = None

    if github_url:
        send_message(
            message["chat"]["id"],
            "✅ ФАЙЛ ПЕРЕДАН В ЗАКРЫТЫЙ GITHUB INBOX\n"
            f"Имя: {safe_name}\n"
            f"Размер: {len(content)} байт\n"
            "Теперь открой этот диалог ChatGPT и напиши: «Забери последний файл из GitHub inbox и проанализируй».",
        )
    else:
        send_message(
            message["chat"]["id"],
            "✅ Файл принят Telegram-ботом в текущем запуске GitHub Actions.\n"
            f"Имя: {safe_name}\n"
            "Диск GitHub runner временный. Чтобы передать файл в текущий чат ChatGPT, скачай его из своего сообщения в Telegram и прикрепи здесь. "
            "Автопередача возможна только через отдельно настроенный PRIVATE GitHub inbox; в публичный репозиторий файлы не загружаются.",
        )


def _handle_message(message):
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    chat_id = str(chat.get("id", ""))
    sender_id = sender.get("id")
    text = (message.get("text") or "").strip()
    if not chat_id or not sender_id or chat.get("type") != "private":
        return

    if message.get("contact"):
        _process_contact(message)
        return

    user = get_user(sender_id)
    if not user or user.get("status") != "approved" or user.get("chat_id") != chat_id:
        if user and user.get("status") == "blocked":
            send_message(chat_id, "⛔ Доступ заблокирован администратором.")
        elif user and user.get("status") == "pending":
            send_message(chat_id, "🕓 Запрос доступа уже отправлен. Ожидайте подтверждения администратора.")
        else:
            send_message(
                chat_id,
                "🔐 Для доступа к аналитике подтвердите свой номер телефона кнопкой ниже. "
                "Администратор проверит новые заявки.",
                reply_markup=_contact_keyboard(),
            )
        return

    if message.get("document"):
        try:
            _receive_telegram_document(message)
        except Exception as exc:
            send_message(chat_id, f"Не удалось сохранить файл: {type(exc).__name__}")
        return

    command = text.split()[0].split("@", 1)[0].lower() if text else ""
    args = text[len(text.split()[0]):].strip() if text else ""

    if command in ("/start", "/help", "/panel"):
        send_message(
            chat_id,
            "🎛 DOTA 2 INTELLIGENCE\nВыберите действие:",
            reply_markup=_main_keyboard(admin=user.get("role") == "admin"),
        )
    elif command == "/id":
        send_message(chat_id, f"Telegram ID: {sender_id}\nChat ID: {chat_id}")
    elif command in ("/snapshot", "/pull", "/report"):
        try:
            _send_snapshot(chat_id)
        except Exception as exc:
            send_message(chat_id, f"Сбор снимка завершился ошибкой: {type(exc).__name__}")
    elif command == "/bundle":
        try:
            _send_bundle(chat_id)
        except Exception as exc:
            send_message(chat_id, f"Не удалось собрать ZIP: {type(exc).__name__}")
    elif command == "/last":
        path = _latest_snapshot()
        if path:
            send_document(chat_id, path, "Последний сохранённый Dota 2 JSON-снимок.")
        else:
            send_message(chat_id, "Снимков пока нет. Используйте /snapshot.")
    elif command == "/match":
        try:
            _send_match_details(chat_id, args)
        except Exception as exc:
            send_message(chat_id, f"Не удалось получить детали карты: {type(exc).__name__}")
    elif command == "/prompt":
        path = Path("dota2/ANALYSIS_PROMPT.md")
        if path.exists():
            send_document(chat_id, path, "Инструкция для анализа JSON-снимка в ChatGPT.")
        else:
            send_message(chat_id, "Файл ANALYSIS_PROMPT.md не найден.")
    elif command == "/status":
        _send_status(chat_id)
    elif command == "/teams":
        _send_team_list(chat_id)
    elif command in ("/fixtures", "/schedule"):
        _send_fixtures(chat_id)
    elif command == "/sync":
        if user.get("role") != "admin":
            send_message(chat_id, "Обновление источника расписания доступно только администратору.")
            return
        result = sync_pandascore_fixtures()
        send_message(
            chat_id,
            f"Расписание: {result.get('status')}. Найдено серий: {result.get('matches_seen', 0)}. "
            f"Добавлено: {result.get('created', 0)}. Обновлено: {result.get('updated', 0)}. "
            f"Удалено: {result.get('removed', 0)}.",
        )
    elif command == "/addfixture":
        if user.get("role") != "admin":
            send_message(chat_id, "Эта команда доступна администратору.")
            return
        parts = [x.strip() for x in args.split("|")]
        if len(parts) != 6:
            send_message(chat_id, "Формат: /addfixture Team Yandex|Opponent|2026-12-03T16:00:00Z|BO3|Tournament site|https://...")
            return
        try:
            fixture, created = add_fixture(*parts)
            send_message(
                chat_id,
                ("Добавлено: " if created else "Уже существует: ")
                + f"{fixture['id']} | {' — '.join(fixture['teams'])} | "
                + fixture["scheduled_start_utc"] + " | " + fixture["series_format"],
            )
        except Exception as exc:
            send_message(chat_id, f"Ошибка fixture: {type(exc).__name__}. Проверь дату, формат и ссылку.")
    elif command == "/removefixture":
        if user.get("role") != "admin":
            send_message(chat_id, "Эта команда доступна администратору.")
            return
        removed = remove_fixture(args)
        send_message(chat_id, "Fixture удалён." if removed else "Fixture ID не найден.")
    elif command == "/requests" and user.get("role") == "admin":
        _send_pending_requests(chat_id)
    elif command == "/users" and user.get("role") == "admin":
        _send_users(chat_id)
    else:
        send_message(chat_id, "Команда не распознана. Откройте /panel.")



def run_bot():
    if not BOT_TOKEN:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env")

    STOP_EVENT.clear()
    signal.signal(signal.SIGTERM, _request_shutdown)
    signal.signal(signal.SIGINT, _request_shutdown)

    # Long polling and an active webhook cannot be used simultaneously.
    # Preserve pending updates so commands sent during a restart are not discarded.
    try:
        telegram_call("deleteWebhook", {"drop_pending_updates": "false"})
        identity = telegram_call("getMe")
        try:
            telegram_call("setMyCommands", {"commands": json.dumps([
                {"command": "start", "description": "Открыть главное меню"},
                {"command": "help", "description": "Список команд"},
                {"command": "snapshot", "description": "Собрать свежий JSON-снимок"},
                {"command": "bundle", "description": "ZIP-пакет для анализа в ChatGPT"},
                {"command": "last", "description": "Последний сохранённый снимок"},
                {"command": "status", "description": "Состояние источников"},
                {"command": "teams", "description": "Восемь отслеживаемых команд"},
                {"command": "schedule", "description": "Расписание целевых серий"},
                {"command": "sync", "description": "Обновить расписание"},
                {"command": "match", "description": "Post-match details по match ID"},
                {"command": "prompt", "description": "Инструкция анализа для ChatGPT"},
                {"command": "panel", "description": "Открыть кнопочную панель"},
                {"command": "requests", "description": "Заявки доступа (администратор)"},
                {"command": "users", "description": "Пользователи (администратор)"},
                {"command": "id", "description": "Показать chat ID"},
            ], ensure_ascii=False)})
        except Exception as command_error:
            print("Telegram command menu setup failed:", type(command_error).__name__)
    except Exception as exc:
        raise SystemExit(f"Telegram startup check failed: {type(exc).__name__}") from exc

    print(
        "Telegram long-polling bot started:",
        identity.get("username", "unknown"),
        "| token is not logged."
    )
    initialize_auth()
    worker_store = Store()
    runtime_boot = register_worker_start(worker_store)
    print("RENDER WORKER BOOT:", json.dumps(runtime_boot, ensure_ascii=False))
    live_thread = start_live_monitor(send_document, send_message, [])
    for chat_id in authorized_chat_ids():
        try:
            send_message(
                chat_id,
                "✅ Dota 2 Intelligence запущен. Кнопочное меню готово:",
                reply_markup=_main_keyboard(admin=is_admin(chat_id)),
            )
        except Exception as exc:
            print("Startup panel delivery failed:", type(exc).__name__)
    # Start the schedule watchdog after the existing Render worker has completed
    # its normal startup path. It never participates in Telegram getUpdates.
    watchdog_thread = start_watchdog_thread(STOP_EVENT)
    offset = _load_offset()
    while not STOP_EVENT.is_set():
        try:
            if not live_thread.is_alive():
                print("Live monitor thread stopped; restarting it.")
                live_thread = start_live_monitor(send_document, send_message, [])
            params = urllib.parse.urlencode({
                "timeout": 25,
                "offset": offset,
                "allowed_updates": json.dumps(["message", "callback_query"]),
            })
            request = urllib.request.Request(_api_url("getUpdates") + "?" + params)
            with urllib.request.urlopen(request, timeout=35) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not payload.get("ok"):
                raise RuntimeError(payload.get("description", "Telegram getUpdates failed"))
            record_worker_heartbeat(worker_store, datetime.now(timezone.utc).isoformat())
            for update in payload.get("result", []):
                offset = max(offset, int(update["update_id"]) + 1)
                try:
                    if update.get("message"):
                        _handle_message(update["message"])
                    elif update.get("callback_query"):
                        _handle_callback(update["callback_query"])
                except Exception as exc:
                    if isinstance(exc, urllib.error.HTTPError):
                        code, description, retry_after = telegram_http_error_info(exc)
                        print(
                            "Telegram update HTTP error:",
                            code,
                            description or type(exc).__name__,
                        )
                        if telegram_error_is_retryable(exc, code):
                            # Do not advance offset; Telegram will redeliver this
                            # update after the transient error has cleared.
                            if retry_after:
                                time.sleep(min(max(int(retry_after), 1), 60))
                            else:
                                time.sleep(5)
                            break
                    else:
                        print("Telegram update handler failed:", type(exc).__name__)
                        chat = (update.get("message") or {}).get("chat") or {}
                        if chat.get("id"):
                            try:
                                send_message(chat["id"], f"Команда завершилась ошибкой: {type(exc).__name__}")
                            except Exception:
                                pass
                else:
                    _save_offset(offset)
                    if STOP_EVENT.is_set():
                        break
                    continue
                # Permanent 4xx handler failures are acknowledged to avoid a
                # poison update blocking the private chat queue indefinitely.
                if isinstance(exc, urllib.error.HTTPError) and telegram_error_is_retryable(exc, getattr(exc, "code", None)):
                    break
                _save_offset(offset)
                if STOP_EVENT.is_set():
                    break
        except KeyboardInterrupt:
            STOP_EVENT.set()
            break
        except Exception as exc:
            if STOP_EVENT.is_set():
                break
            code = getattr(exc, "code", None)
            print("Telegram polling error:", type(exc).__name__, f"HTTP {code}" if code else "")
            time.sleep(5)

    print("Telegram bot stopped cleanly; last confirmed update offset:", offset)


if __name__ == "__main__":
    run_bot()
