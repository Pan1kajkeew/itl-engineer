from __future__ import annotations

import json
import mimetypes
import os
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .collector import SnapshotCollector
from .fixtures import add_fixture, read_fixtures, remove_fixture, upcoming_fixtures
from .export import build_analysis_bundle
from .identity import canonical_team
from .live_worker import start_live_monitor
from .providers.opendota import fetch_match_details
from .schedule import sync_pandascore_fixtures

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_CHAT_IDS = {
    x.strip() for x in os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if x.strip()
}
OFFSET_FILE = Path("dota2/output/telegram_offset.json")
API = "https://api.telegram.org/bot{token}/{method}"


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


def send_message(chat_id, text):
    body = urllib.parse.urlencode({"chat_id": str(chat_id), "text": text}).encode()
    request = urllib.request.Request(_api_url("sendMessage"), data=body)
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram sendMessage failed"))
    return payload.get("result")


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
        "/fixtures или /schedule — список расписания\n"
        "/sync — обновить расписание из PandaScore\n"
        "/addfixture TEAM1|TEAM2|YYYY-MM-DDTHH:MM:SSZ|BO3|SOURCE|URL\n"
        "/removefixture ID — удалить расписание\n"
        "/id — показать chat ID\n"
        "Автоматические live checkpoint-файлы отправляются только при свежих данных. "
        "Букмекерские источники отключены."
    )


def _latest_snapshot():
    path = Path("dota2/output/latest.json")
    return path if path.exists() else None


def _send_snapshot(chat_id):
    snapshot, path = SnapshotCollector().build()
    counts = snapshot.get("data_quality", {})
    caption = (
        f"Dota 2 snapshot | {snapshot['captured_at_utc']}\n"
        f"OpenDota history maps: {counts.get('tracked_history_maps', 0)}\n"
        f"Live target games: {counts.get('live_games', 0)}\n"
        f"Fresh live: {counts.get('live_fresh', 0)} | stale: {counts.get('live_stale', 0)}\n"
        "Decision: NO_PICK (model not calibrated)"
    )
    send_document(chat_id, path, caption)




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
        send_message(chat_id, "Этот матч не относится к Team Yandex или Team Liquid. Файл не отправлен.")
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
    output = Path("dota2/output/maps")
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

def _handle_message(message):
    chat_id = str((message.get("chat") or {}).get("id", ""))
    text = (message.get("text") or "").strip()
    if not chat_id or not text:
        return
    first = text.split()[0]
    command = first.split("@", 1)[0].lower()
    args = text[len(first):].strip()

    if not ALLOWED_CHAT_IDS:
        if command in ("/start", "/id", "/help"):
            send_message(
                chat_id,
                f"Режим первичной настройки. Твой numeric chat ID: {chat_id}\n"
                "Добавь его в TELEGRAM_ALLOWED_CHAT_IDS в .env и перезапусти бота. "
                "До этого выдача аналитических файлов отключена."
            )
        return
    if chat_id not in ALLOWED_CHAT_IDS:
        send_message(chat_id, "Доступ запрещён.")
        return

    if command in ("/start", "/help"):
        send_message(chat_id, _help())
    elif command == "/id":
        send_message(chat_id, f"Chat ID: {chat_id}")
    elif command in ("/snapshot", "/pull", "/report"):
        try:
            _send_snapshot(chat_id)
        except Exception as exc:
            send_message(chat_id, f"Сбор снимка завершился ошибкой: {type(exc).__name__}")
    elif command == "/bundle":
        try:
            _send_bundle(chat_id)
        except Exception as exc:
            send_message(chat_id, f"Не удалось собрать ZIP-пакет: {type(exc).__name__}")
    elif command == "/last":
        path = _latest_snapshot()
        if path:
            send_document(chat_id, path, "Последний сохранённый Dota 2 JSON-снимок.")
        else:
            send_message(chat_id, "Снимков пока нет. Используй /snapshot.")
    elif command == "/match":
        try:
            _send_match_details(chat_id, args)
        except Exception as exc:
            send_message(chat_id, f"Не удалось получить детали карты: {type(exc).__name__}")
    elif command == "/prompt":
        path = Path("dota2/ANALYSIS_PROMPT.md")
        if path.exists():
            send_document(chat_id, path, "Инструкция для анализа Dota 2 JSON-снимка в ChatGPT.")
        else:
            send_message(chat_id, "Файл ANALYSIS_PROMPT.md не найден в репозитории.")
    elif command == "/status":
        path = _latest_snapshot()
        if not path:
            send_message(chat_id, "Бот запущен. Снимков ещё нет. OpenDota будет проверен при /snapshot.")
        else:
            data = json.loads(path.read_text(encoding="utf-8"))
            health = data.get("source_health", {})
            send_message(
                chat_id,
                f"Bot: running\nOpenDota proMatches: {health.get('OpenDotaProMatches', {}).get('status')}\n"
                f"OpenDota live: {health.get('OpenDotaLive', {}).get('status')}\n"
                f"PandaScore schedule: {health.get('PandaScoreSchedule', {}).get('status')}\n"
                f"Live games: {len(data.get('live_games', []))}\n"
                f"Fixtures: {len(data.get('series_fixtures', []))}\n"
                f"Decision: {data.get('decision', {}).get('series', 'NO_PICK')}"
            )
    elif command == "/sync":
        result = sync_pandascore_fixtures()
        if result.get("status") == "SKIPPED_NO_TOKEN":
            send_message(chat_id, "PandaScore не подключён: добавь PANDASCORE_TOKEN в .env и перезапусти контейнер. Ручные fixtures продолжают работать.")
        elif result.get("status") == "PARTIAL":
            send_message(chat_id, "PandaScore ответил частично. Старое расписание сохранено; повтори /sync позже.")
        elif result.get("status") != "OK":
            send_message(chat_id, "Не удалось обновить расписание из PandaScore. Проверь токен, тариф и доступность API.")
        else:
            send_message(chat_id, f"Расписание синхронизировано. Найдено: {result.get('matches_seen', 0)}; добавлено: {result.get('created', 0)}; обновлено: {result.get('updated', 0)}; удалено устаревших: {result.get('removed', 0)}.")
    elif command in ("/fixtures", "/schedule"):
        fixtures = upcoming_fixtures(hours=24 * 7)
        if not fixtures:
            send_message(chat_id, "Нет подтверждённых fixtures. Добавь расписание через /addfixture и ссылку на источник.")
        else:
            lines = [
                f"{x.get('id')} | {' — '.join(x.get('teams', []))} | "
                f"{x.get('scheduled_start_utc')} | {x.get('series_format')} | {x.get('source_name')}"
                for x in fixtures[-20:]
            ]
            send_message(chat_id, "\n".join(lines))
    elif command == "/addfixture":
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
                + fixture["scheduled_start_utc"] + " | " + fixture["series_format"]
            )
        except Exception as exc:
            send_message(chat_id, f"Ошибка fixture: {type(exc).__name__}: проверь дату, формат, команды и ссылку.")
    elif command == "/removefixture":
        removed = remove_fixture(args)
        send_message(chat_id, "Fixture удалён." if removed else "Fixture ID не найден.")
    else:
        send_message(chat_id, "Неизвестная команда. Используй /help.")


def run_bot():
    if not BOT_TOKEN:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env")

    # Long polling and an active webhook cannot be used simultaneously.
    # Preserve pending updates so commands sent during a restart are not discarded.
    try:
        telegram_call("deleteWebhook", {"drop_pending_updates": "false"})
        identity = telegram_call("getMe")
        try:
            telegram_call("setMyCommands", {"commands": json.dumps([
                {"command": "snapshot", "description": "Собрать свежий JSON-снимок"},
                {"command": "bundle", "description": "ZIP-пакет для анализа в ChatGPT"},
                {"command": "last", "description": "Последний сохранённый снимок"},
                {"command": "status", "description": "Состояние источников"},
                {"command": "schedule", "description": "Расписание целевых серий"},
                {"command": "sync", "description": "Обновить расписание"},
                {"command": "match", "description": "Post-match details по match ID"},
                {"command": "prompt", "description": "Инструкция анализа для ChatGPT"},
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
    if ALLOWED_CHAT_IDS:
        start_live_monitor(send_document, send_message, sorted(ALLOWED_CHAT_IDS))
    offset = _load_offset()
    while True:
        try:
            params = urllib.parse.urlencode({
                "timeout": 25,
                "offset": offset,
                "allowed_updates": json.dumps(["message"]),
            })
            request = urllib.request.Request(_api_url("getUpdates") + "?" + params)
            with urllib.request.urlopen(request, timeout=35) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not payload.get("ok"):
                raise RuntimeError(payload.get("description", "Telegram getUpdates failed"))
            for update in payload.get("result", []):
                offset = max(offset, int(update["update_id"]) + 1)
                try:
                    if update.get("message"):
                        _handle_message(update["message"])
                except Exception as exc:
                    chat = (update.get("message") or {}).get("chat") or {}
                    if chat.get("id"):
                        try:
                            send_message(chat["id"], f"Команда завершилась ошибкой: {type(exc).__name__}")
                        except Exception:
                            pass
                _save_offset(offset)
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            code = getattr(exc, "code", None)
            print("Telegram polling error:", type(exc).__name__, f"HTTP {code}" if code else "")
            time.sleep(5)


if __name__ == "__main__":
    run_bot()
