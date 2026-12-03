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
        ledger = {"month": month, "spent_usd": 0.0, "calls": 0}
    daily = ledger.get("daily", {})
    if daily.get("date") != day:
        daily = {"date": day, "spent_usd": 0.0}
    spent = float(ledger.get("spent_usd", 0.0))
    daily_spent = float(daily.get("spent_usd", 0.0))
    daily_limit = MONTHLY_BUDGET_USD / 30.0
    if spent + estimated_cost > MONTHLY_BUDGET_USD:
        return False, "monthly_budget_exhausted"
    if daily_spent + estimated_cost > daily_limit:
        return False, "daily_budget_guard"
    ledger["daily"] = daily
    store.set_state("openai_api_budget", ledger)
    return True, "ok"


def _record_cost(store: Store, amount: float):
    now = _utc_now()
    month = now.strftime("%Y-%m")
    day = now.strftime("%Y-%m-%d")
    ledger = store.get_state("openai_api_budget", {})
    if not isinstance(ledger, dict) or ledger.get("month") != month:
        ledger = {"month": month, "spent_usd": 0.0, "calls": 0}
    daily = ledger.get("daily", {})
    if daily.get("date") != day:
        daily = {"date": day, "spent_usd": 0.0}
    ledger["spent_usd"] = round(float(ledger.get("spent_usd", 0.0)) + amount, 8)
    ledger["calls"] = int(ledger.get("calls", 0)) + 1
    daily["spent_usd"] = round(float(daily.get("spent_usd", 0.0)) + amount, 8)
    ledger["daily"] = daily
    store.set_state("openai_api_budget", ledger)


def _call_openai(api_key: str, game: dict, snapshot_time: str) -> tuple[str, float]:
    evidence = {
        "captured_at_utc": snapshot_time,
        "source": "OpenDotaLive",
        "data_age_seconds": game.get("data_age_seconds"),
        "freshness": game.get("freshness"),
        "match_id": str(game.get("match_id") or game.get("map_id") or ""),
        "radiant_team": game.get("radiant_team"),
        "dire_team": game.get("dire_team"),
        "tracked_teams": game.get("tracked_teams") or [],
        "game_time_seconds": game.get("game_time_seconds"),
        "radiant_score": game.get("radiant_score"),
        "dire_score": game.get("dire_score"),
        "radiant_net_worth_lead": game.get("radiant_lead"),
        "players": game.get("players") or [],
        "picks_bans": game.get("picks_bans") or [],
        "bookmaker_data_used": False,
    }
    instructions = (
        "Ты — аналитик live Dota 2. Анализируй только предоставленные факты. "
        "Не используй букмекерские рынки, коэффициенты или внешние предположения. "
        "Не выдумывай предметы, тайминги, кулдауны или вероятности. "
        "Если данных недостаточно, верни WATCH или NO_BET. "
        "Не называй LEAN гарантией и не приравнивай игровое преимущество к выгодной ставке. "
        "Верни краткий русский разбор: STATUS (NO_BET/WATCH/LEAN), TEAM, "
        "CONFIDENCE (LOW/MEDIUM בלבד), REASONS, RISKS, CANCEL_IF, DATA_LIMITATIONS. "
        "Численную вероятность победы не выдавай: модель не откалибрована."
    )
    body = {
        "model": MODEL,
        "instructions": instructions,
        "input": json.dumps(evidence, ensure_ascii=False, separators=(",", ":")),
        "max_output_tokens": MAX_OUTPUT_TOKENS,
    }
    request_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
    estimated_input_tokens = max(1, len(request_bytes) // 3)
    estimated_cost = _cost(estimated_input_tokens, MAX_OUTPUT_TOKENS)
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=request_bytes,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "ITL-Dota2-Live-Analyst/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=35) as response:
        result = json.loads(response.read().decode("utf-8"))
    usage = result.get("usage") or {}
    actual_cost = _cost(
        int(usage.get("input_tokens", estimated_input_tokens)),
        int(usage.get("output_tokens", MAX_OUTPUT_TOKENS)),
    )
    return _response_text(result), actual_cost


def analyze_live_games(snapshot: dict, store: Store, recipients: list[str]) -> int:
    """Budget-limited GPT live review. Rule engine remains the fallback authority."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        print("OPENAI LIVE: disabled; OPENAI_API_KEY is not configured")
        return 0
    enabled = os.getenv("OPENAI_LIVE_ENABLED", "true").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        print("OPENAI LIVE: disabled by configuration")
        return 0
    if not recipients:
        print("OPENAI LIVE: no approved Telegram recipients")
        return 0

    sent = 0
    captured_at = snapshot.get("captured_at_utc") or _utc_now().isoformat()
    for game in snapshot.get("live_games") or []:
        if game.get("signal_eligible") is not True or game.get("freshness") != "FRESH":
            continue
        age = game.get("data_age_seconds")
        if not isinstance(age, (int, float)) or age < 0 or age > MAX_DATA_AGE_SECONDS:
            continue
        match_id = str(game.get("match_id") or game.get("map_id") or "")
        if not match_id:
            continue
        last_call = store.get_state(f"openai_live_last:{match_id}")
        previous_time = None
        if isinstance(last_call, dict):
            try:
                previous_time = datetime.fromisoformat(last_call.get("at", "").replace("Z", "+00:00"))
            except (TypeError, ValueError):
                previous_time = None
        now = _utc_now()
        if previous_time and (now - previous_time).total_seconds() < MIN_INTERVAL_SECONDS:
            continue

        # Conservative reservation: 4k input tokens plus the full output cap.
        estimate = _cost(4000, MAX_OUTPUT_TOKENS)
        allowed, reason = _reserve_budget(store, estimate)
        if not allowed:
            print("OPENAI LIVE: budget guard stopped request:", reason)
            continue
        try:
            report, actual_cost = _call_openai(api_key, game, captured_at)
            if not report:
                raise RuntimeError("OpenAI returned an empty analysis")
            _record_cost(store, actual_cost)
            store.set_state(f"openai_live_last:{match_id}", {"at": now.isoformat()})
            for chat_id in recipients:
                try:
                    send_message(
                        chat_id,
                        "🤖 GPT LIVE · " + str(game.get("radiant_team")) + " — "
                        + str(game.get("dire_team")) + "\n"
                        + f"Матч: {match_id} · данные: {age} сек\n"
                        + report
                        + "\n\nAPI-модель: " + MODEL
                        + f" · оценка стоимости запроса: ${actual_cost:.6f}"
                        + "\nЭто аналитический сигнал, не автоматическая ставка.",
                    )
                    sent += 1
                except Exception as exc:
                    print("OPENAI LIVE Telegram delivery failed:", type(exc).__name__)
            print("OPENAI LIVE: analysis completed; cost_usd=", round(actual_cost, 8))
        except urllib.error.HTTPError as exc:
            print("OPENAI LIVE HTTP ERROR:", exc.code)
        except Exception as exc:
            print("OPENAI LIVE ERROR:", type(exc).__name__, str(exc)[:180])
    return sent
