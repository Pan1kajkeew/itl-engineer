from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .store import Store
from .telegram_bot import send_message

MODEL = os.getenv("OPENAI_MODEL", "gpt-6-luna")
MONTHLY_BUDGET_USD = float(os.getenv("OPENAI_MONTHLY_BUDGET_USD", "5"))
INPUT_USD_PER_MILLION = 0.10
OUTPUT_USD_PER_MILLION = 0.50
MAX_OUTPUT_TOKENS = 350
MIN_INTERVAL_SECONDS = int(os.getenv("OPENAI_LIVE_MIN_INTERVAL_SECONDS", "600"))
MAX_DATA_AGE_SECONDS = 60


def _utc_now():
    return datetime.now(timezone.utc)


def _cost(input_tokens: int, output_tokens: int) -> float:
    return (
        max(0, input_tokens) * INPUT_USD_PER_MILLION
        + max(0, output_tokens) * OUTPUT_USD_PER_MILLION
    ) / 1_000_000


def _response_text(payload: dict) -> str:
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"].strip()
    parts = []
    for item in payload.get("output") or []:
        for content in item.get("content") or []:
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(content["text"])
    return "\n".join(parts).strip()


def _reserve_budget(store: Store, estimated_cost: float) -> tuple[bool, str]:
    now = _utc_now()
    month = now.strftime("%Y-%m")
    day = now.strftime("%Y-%m-%d")
    ledger = store.get_state("openai_api_budget", {})
    if not isinstance(ledger, dict) or ledger.get("month") != month:
        ledger = {"month": month, "spent_usd": 0.0, "reserved_usd": 0.0, "calls": 0}
    daily = ledger.get("daily", {})
    if daily.get("date") != day:
        daily = {"date": day, "spent_usd": 0.0, "reserved_usd": 0.0}
    spent = float(ledger.get("spent_usd", 0.0))
    reserved = float(ledger.get("reserved_usd", 0.0))
    daily_spent = float(daily.get("spent_usd", 0.0))
    daily_reserved = float(daily.get("reserved_usd", 0.0))
    daily_limit = MONTHLY_BUDGET_USD / 30.0
    if spent + reserved + estimated_cost > MONTHLY_BUDGET_USD:
        return False, "monthly_budget_exhausted"
    if daily_spent + daily_reserved + estimated_cost > daily_limit:
        return False, "daily_budget_guard"
    ledger["reserved_usd"] = round(reserved + estimated_cost, 8)
    daily["reserved_usd"] = round(daily_reserved + estimated_cost, 8)
    ledger["daily"] = daily
    store.set_state("openai_api_budget", ledger)
    return True, "ok"


def _release_reservation(store: Store, amount: float):
    now = _utc_now()
    month = now.strftime("%Y-%m")
    day = now.strftime("%Y-%m-%d")
    ledger = store.get_state("openai_api_budget", {})
    if not isinstance(ledger, dict) or ledger.get("month") != month:
        return
    daily = ledger.get("daily", {})
    if daily.get("date") != day:
        daily = {"date": day, "spent_usd": 0.0, "reserved_usd": 0.0}
    ledger["reserved_usd"] = max(0.0, float(ledger.get("reserved_usd", 0.0)) - amount)
    daily["reserved_usd"] = max(0.0, float(daily.get("reserved_usd", 0.0)) - amount)
    ledger["daily"] = daily
    store.set_state("openai_api_budget", ledger)
def _record_cost(store: Store, amount: float, reservation: float):
    now = _utc_now()
    month = now.strftime("%Y-%m")
    day = now.strftime("%Y-%m-%d")
    ledger = store.get_state("openai_api_budget", {})
    if not isinstance(ledger, dict) or ledger.get("month") != month:
        ledger = {"month": month, "spent_usd": 0.0, "reserved_usd": 0.0, "calls": 0}
    daily = ledger.get("daily", {})
    if daily.get("date") != day:
        daily = {"date": day, "spent_usd": 0.0, "reserved_usd": 0.0}
    ledger["reserved_usd"] = max(0.0, float(ledger.get("reserved_usd", 0.0)) - reservation)
    daily["reserved_usd"] = max(0.0, float(daily.get("reserved_usd", 0.0)) - reservation)
    ledger["spent_usd"] = round(float(ledger.get("spent_usd", 0.0)) + amount, 8)
    ledger["calls"] = int(ledger.get("calls", 0)) + 1
    daily["spent_usd"] = round(float(daily.get("spent_usd", 0.0)) + amount, 8)
    ledger["daily"] = daily
    store.set_state("openai_api_budget", ledger)

