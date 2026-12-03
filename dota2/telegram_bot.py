from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .collector import SnapshotCollector
from .store import Store


BOT_API = "https://api.telegram.org/bot{token}/{method}"


class TelegramClient:
    def __init__(self, token: str):
        if not token:
            raise ValueError("TELEGRAM_BOT_TOKEN is required")
        self.token = token

    def call(self, method: str, payload: dict | None = None, timeout: int = 35):
        body = json.dumps(payload or {}).encode("utf-8")
        request = urllib.request.Request(
            BOT_API.format(token=self.token, method=method),
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError(f"Telegram API {method} failed: {result.get('description', 'unknown error')}")
        return result.get("result")

    def send_message(self, chat_id: int | str, text: str, reply_markup: dict | None = None):
        payload = {"chat_id": chat_id, "text": text[:3900], "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self.call("sendMessage", payload, timeout=20)

    def send_document(self, chat_id: int | str, path: str | Path, caption: str = ""):
        path = Path(path)
        boundary = "----ITLDotaBoundary7MA4YWxkTrZu0gW"
        chunks = []
        def field(name, value):
            chunks.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
            )
        field("chat_id", str(chat_id))
        if caption:
            field("caption", caption[:900])
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{path.name}\"\r\nContent-Type: application/json\r\n\r\n".encode()
        )
        chunks.append(path.read_bytes())
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        request = urllib.request.Request(
            BOT_API.format(token=self.token, method="sendDocument"),
            data=b"".join(chunks),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError(f"Telegram sendDocument failed: {result.get('description', 'unknown error')}")
        return result.get("result")


class TelegramBot:
    def __init__(self, collector: SnapshotCollector | None = None, store: Store | None = None):
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.api = TelegramClient(self.token)
        self.collector = collector or SnapshotCollector()
        self.store = store or Store()
        self.allowed_chat_ids = {
            value.strip() for value in os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",")
            if value.strip()
        }
        self.bot_username = ""

    @staticmethod
    def _commands(text: str) -> str:
        value = (text or "").strip().split()[0].lower()
        return value.split("@", 1)[0]

    def _keyboard(self):
        return {
            "keyboard": [
                [{"text": "📦 Снимок"}, {"text": "📅 Матчи"}],
                [{"text": "🔴 LIVE"}, {"text": "🧪 Источники"}],
                [{"text": "📄 Последний файл"}, {"text": "❔ Помощь"}],
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _is_allowed(self, chat_id) -> bool:
        return str(chat_id) in self.allowed_chat_ids

    def _help(self):
        return (
            "Dota 2 Intelligence — Team Yandex / Team Liquid\n\n"
            "/snapshot — собрать и отправить полный JSON\n"
            "/matches — расписание и результаты + JSON\n"
            "/live — текущие live-данные + JSON\n"
            "/last — отправить последний файл\n"
            "/health — состояние источников\n"
            "/help — эта справка\n\n"
            "Серии и карты учитываются отдельно. Букмекерские данные запрещены. "
            "Пока модель не откалибрована, решение остаётся NO_PICK."
        )

    def _start_message(self, message: dict):
        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        chat_id = chat.get("id")
        user_id = sender.get("id")
        if not self._is_allowed(chat_id):
            return (
                "Бот запущен. Для первоначальной настройки сохрани эти идентификаторы:\n"
                f"TELEGRAM_ALLOWED_CHAT_IDS={chat_id}\n"
                f"Telegram user ID: {user_id}\n\n"
                "Добавь chat ID в .env на своём сервере и перезапусти бота. "
                "До добавления ID доступ к файлам и аналитике закрыт."
            )
        return "Dota 2 Intelligence подключён. Выбери команду в меню."

    def _send_snapshot(self, chat_id, mode="full"):
        snapshot, path = self.collector.build()
        counts = {
            "series": len(snapshot.get("series", [])),
            "maps": len(snapshot.get("maps", [])),
            "live": len(snapshot.get("live_games", [])),
        }
        caption = (
            f"Снимок {snapshot['captured_at_utc']} UTC\n"
            f"Серии: {counts['series']} | Карты: {counts['maps']} | LIVE: {counts['live']}\n"
            "Решение: NO_PICK | Bookmaker data: disabled"
        )
        self.api.send_document(chat_id, path, caption)
        return caption

    def _last(self, chat_id):
        row = self.store.latest_snapshot()
        if not row:
            self.api.send_message(chat_id, "Снимков пока нет. Отправь /snapshot.")
            return
        path, payload = row
        target = Path(path)
        if not target.exists():
            target = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "latest.json"
        if target.exists():
            self.api.send_document(chat_id, target, "Последний сохранённый аналитический снимок.")
        else:
            self.api.send_message(chat_id, "Файл снимка не найден в хранилище. Отправь /snapshot.")

    def _health(self, chat_id):
        row = self.store.latest_snapshot()
        if not row:
            self.api.send_message(chat_id, "Нет снимков. Отправь /snapshot.")
            return
        _, raw = row
        snapshot = json.loads(raw)
        lines = [f"Снимок: {snapshot.get('captured_at_utc')}"]
        for name, info in (snapshot.get("source_health") or {}).items():
            lines.append(f"{name}: {info.get('status')}")
        lines.append(f"Серии: {len(snapshot.get('series', []))}; карты: {len(snapshot.get('maps', []))}; live: {len(snapshot.get('live_games', []))}")
        lines.append("Решение: NO_PICK; модель не откалибрована.")
        self.api.send_message(chat_id, "\n".join(lines))

    def handle_update(self, update: dict):
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        text = (message.get("text") or "").strip()
        if not chat_id or not text:
            return

        command = self._commands(text)
        if command in ("/start", "/help") and not self._is_allowed(chat_id):
            self.api.send_message(chat_id, self._start_message(message))
            return
        if not self._is_allowed(chat_id):
            # Do not expose snapshots or source details to unapproved chats.
            return

        if command == "/start":
            self.api.send_message(chat_id, self._start_message(message), self._keyboard())
        elif command in ("/help", "❔"):
            self.api.send_message(chat_id, self._help(), self._keyboard())
        elif command in ("/snapshot", "📦"):
            self._send_snapshot(chat_id)
        elif command in ("/matches", "📅"):
            snapshot, path = self.collector.build()
            rows = snapshot.get("series", [])
            lines = ["Team Yandex / Team Liquid — расписание:"]
            for item in rows[:20]:
                lines.append(
                    f"{item.get('begin_at') or 'время не указано'} | "
                    f"{' vs '.join(item.get('teams') or [])} | {item.get('status')}"
                )
            if len(lines) == 1:
                lines.append("В текущем ответе поставщика целевые матчи не найдены.")
            self.api.send_message(chat_id, "\n".join(lines))
            self.api.send_document(chat_id, path, "JSON со свежими расписанием, сериями, картами и состоянием источников.")
        elif command in ("/live", "🔴"):
            self._send_snapshot(chat_id, "live")
        elif command in ("/last", "📄"):
            self._last(chat_id)
        elif command in ("/health", "🧪"):
            self._health(chat_id)
        else:
            self.api.send_message(chat_id, "Команда не распознана. Отправь /help.", self._keyboard())

    def run(self):
        me = self.api.call("getMe", {}, timeout=20)
        self.bot_username = me.get("username", "")
        print(f"Telegram bot started: @{self.bot_username or 'unknown'}")
        print(f"Allowlisted chats: {len(self.allowed_chat_ids)}")
        offset = int(self.store.get_state("telegram_update_offset", 0))
        while True:
            try:
                updates = self.api.call(
                    "getUpdates",
                    {"offset": offset, "timeout": 25, "limit": 50, "allowed_updates": ["message"]},
                    timeout=35,
                ) or []
                for update in updates:
                    try:
                        self.handle_update(update)
                    except Exception as exc:
                        print("Telegram update error:", type(exc).__name__, str(exc)[:240])
                    offset = max(offset, int(update.get("update_id", 0)) + 1)
                    self.store.set_state("telegram_update_offset", offset)
            except Exception as exc:
                print("Telegram polling error:", type(exc).__name__, str(exc)[:240])
                time.sleep(5)
