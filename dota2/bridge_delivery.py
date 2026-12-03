from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Iterable

from .access import authorized_chat_ids
from .store import Store

TELEGRAM_SAFE_LENGTH = 3900


def split_telegram_text(value: str, limit: int = TELEGRAM_SAFE_LENGTH) -> list[str]:
    """Split plain text without exceeding Telegram's message-length limit."""
    text = str(value or "").strip()
    if not text:
        return []
    chunks: list[str] = []
    while len(text) > limit:
        split_at = text.rfind("\n", 0, limit + 1)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(text[:split_at].strip())
        text = text[split_at:].lstrip()
    if text:
        chunks.append(text)
    return chunks


def deliver_analysis(
    analysis_path: str | Path,
    *,
    chats: Iterable[str] | None = None,
    sender: Callable[[str, str], object] | None = None,
    store: Store | None = None,
) -> dict:
    """Deliver one ChatGPT-authored report to approved users, with per-chat deduplication.

    The report is only sent when bridge/latest_analysis.json has status='ready'
    and a unique analysis_id. Delivery progress is persisted in the encrypted
    runtime SQLite state so retries do not resend chunks already delivered.
    """
    path = Path(analysis_path)
    if not path.is_file():
        return {"status": "skipped", "reason": "analysis_file_missing", "delivered": 0}

    try:
        analysis = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "invalid", "reason": type(exc).__name__, "delivered": 0}

    if not isinstance(analysis, dict) or str(analysis.get("status", "")).lower() != "ready":
        return {"status": "skipped", "reason": "analysis_not_ready", "delivered": 0}

    analysis_id = str(analysis.get("analysis_id") or "").strip()
    report_text = str(analysis.get("report_text") or "").strip()
    if not analysis_id or not report_text:
        return {"status": "invalid", "reason": "missing_id_or_report_text", "delivered": 0}

    chunks = split_telegram_text(report_text)
    if not chunks:
        return {"status": "invalid", "reason": "empty_report", "delivered": 0}

    recipients = [str(chat_id) for chat_id in (chats if chats is not None else authorized_chat_ids())]
    recipients = [chat_id for chat_id in recipients if chat_id]
    if not recipients:
        return {"status": "skipped", "reason": "no_approved_recipients", "delivered": 0}

    if sender is None:
        from .telegram_bot import send_message
        sender = send_message

    state_store = store or Store()
    state_key = f"chatgpt_bridge_delivery:{analysis_id}"
    progress = state_store.get_state(state_key, {})
    if not isinstance(progress, dict):
        progress = {}

    delivered = 0
    failed = 0
    sent_chunks = 0
    deduplicated_recipients = 0
    for chat_id in recipients:
        sent_indexes = {int(x) for x in progress.get(chat_id, [])}
        sent_for_recipient = 0
        try:
            for index, chunk in enumerate(chunks):
                if index in sent_indexes:
                    continue
                suffix = f"\n\n(часть {index + 1}/{len(chunks)})" if len(chunks) > 1 else ""
                sender(chat_id, chunk + suffix)
                sent_indexes.add(index)
                sent_for_recipient += 1
                sent_chunks += 1
                progress[chat_id] = sorted(sent_indexes)
                state_store.set_state(state_key, progress)
            delivered += 1
            if sent_for_recipient == 0:
                deduplicated_recipients += 1
        except Exception as exc:
            failed += 1
            print("ChatGPT report delivery failed:", "chat_id=", chat_id, "error=", type(exc).__name__)

    if failed:
        delivery_status = "partial"
    elif sent_chunks == 0:
        delivery_status = "deduplicated"
    else:
        delivery_status = "delivered"

    return {
        "status": delivery_status,
        "analysis_id": analysis_id,
        "recipients": len(recipients),
        "delivered": delivered,
        "failed": failed,
        "chunks": len(chunks),
        "sent_chunks": sent_chunks,
        "deduplicated_recipients": deduplicated_recipients,
    }


def main() -> None:
    path = Path(os.getenv("CHATGPT_ANALYSIS_PATH", "bridge/latest_analysis.json"))
    result = deliver_analysis(path)
    print("CHATGPT BRIDGE DELIVERY:", json.dumps(result, ensure_ascii=False))
    if result.get("status") == "invalid":
        raise RuntimeError(f"Invalid ChatGPT bridge report: {result.get('reason')}")


if __name__ == "__main__":
    main()
