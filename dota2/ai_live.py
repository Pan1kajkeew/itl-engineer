from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .store import Store
from .telegram_bot import send_message

MODEL = os.getenv("OPENAI_MODEL", "gpt-6-luna")
MONTHLY_BUDGET_USD = float(os.getenv("OPENAI_MONTHLY_BUDGET_USD", "5"))
INPUT_USD_PER_MILLION = 0.10
OUTPUT_USD_PER_MILLION = 0.50
MAX_OUTPUT_TOKENS = 350
MIN_INTERVAL_SECONDS = int(os.getenv("OPENAI_LIVE_MIN_INTERVAL_SECONDS", "600"))
MAX_DATA_AGE_SECONDS = 60
RESERVATION_USD = (20000 * INPUT_USD_PER_MILLION + MAX_OUTPUT_TOKENS * OUTPUT_USD_PER_MILLION) / 1_000_000


def _utc_now():
    return datetime.now(timezone.utc)


def _cost(input_tokens: int, output_tokens: int) -> float:
    return (max(0, input_tokens) * INPUT_USD_PER_MILLION + max(0, output_tokens) * OUTPUT_USD_PER_MILLION) / 1_000_000


def _response_text(payload: dict) -> str:
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"].strip()
    parts = []
    for item in payload.get("output") or []:
        for content in item.get("content") or []:
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(content["text"])
    return "\\n".join(parts).strip()


def _load_ledger(store: Store, now: datetime):
    month, day = now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")
    ledger = store.get_state("openai_api_budget", {})
    if not isinstance(ledger, dict) or ledger.get("month") != month:
        ledger = {"month": month, "spent_usd": 0.0, "reserved_usd": 0.0, "calls": 0}
    daily = ledger.get("daily", {})
    if daily.get("date") != day:
        daily = {"date": day, "spent_usd": 0.0, "reserved_usd": 0.0}
    return ledger, daily


def _reserve_budget(store: Store, amount: float) -> tuple[bool, str]:
    now = _utc_now()
    ledger, daily = _load_ledger(store, now)
    spent, reserved = float(ledger.get("spent_usd", 0)), float(ledger.get("reserved_usd", 0))
    day_spent, day_reserved = float(daily.get("spent_usd", 0)), float(daily.get("reserved_usd", 0))
    if spent + reserved + amount > MONTHLY_BUDGET_USD:
        return False, "monthly_budget_exhausted"
    if day_spent + day_reserved + amount > MONTHLY_BUDGET_USD / 30:
        return False, "daily_budget_guard"
    ledger["reserved_usd"] = round(reserved + amount, 8)
    daily["reserved_usd"] = round(day_reserved + amount, 8)
    ledger["daily"] = daily
    store.set_state("openai_api_budget", ledger)
    return True, "ok"


def _settle_budget(store: Store, reservation: float, actual: float | None):
    now = _utc_now()
    ledger, daily = _load_ledger(store, now)
    ledger["reserved_usd"] = max(0.0, float(ledger.get("reserved_usd", 0)) - reservation)
    daily["reserved_usd"] = max(0.0, float(daily.get("reserved_usd", 0)) - reservation)
    if actual is not None:
        ledger["spent_usd"] = round(float(ledger.get("spent_usd", 0)) + actual, 8)
        daily["spent_usd"] = round(float(daily.get("spent_usd", 0)) + actual, 8)
        ledger["calls"] = int(ledger.get("calls", 0)) + 1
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
        "players": (game.get("players") or [])[:10],
        "picks_bans": (game.get("picks_bans") or [])[:20],
        "bookmaker_data_used": False,
    }
    instructions = (
        "Ты — аналитик live Dota 2. Анализируй только предоставленные факты. "
        "Не используй букмекерские рынки, коэффициенты или внешние предположения. "
        "Не выдумывай предметы, тайминги, кулдауны или вероятности. "
        "Если данных недостаточно, верни WATCH или NO_BET. "
        "Не называй LEAN гарантией и не приравнивай игровое преимущество к выгодной ставке. "
        "Верни краткий русский разбор: STATUS (NO_BET/WATCH/LEAN), TEAM, "
        "CONFIDENCE (LOW/MEDIUM), REASONS, RISKS, CANCEL_IF, DATA_LIMITATIONS. "
        "Численную вероятность победы не выдавай: модель не откалибрована."
    )
    body = {
        "model": MODEL,
        "instructions": instructions,
        "input": json.dumps(evidence, ensure_ascii=False, separators=(",", ":")),
        "max_output_tokens": MAX_OUTPUT_TOKENS,
    }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=data,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=35) as response:
        result = json.loads(response.read().decode("utf-8"))
    usage = result.get("usage") or {}
    # Missing usage is charged at the conservative reservation, never assumed free.
    actual = _cost(int(usage["input_tokens"]), int(usage["output_tokens"])) if "input_tokens" in usage and "output_tokens" in usage else RESERVATION_USD
    return _response_text(result), actual


def analyze_live_games(snapshot: dict, store: Store, recipients: list[str]) -> int:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key or os.getenv("OPENAI_LIVE_ENABLED", "true").lower() not in {"1", "true", "yes", "on"}:
        print("OPENAI LIVE: disabled or API key not configured")
        return 0
    if not recipients:
        return 0

    sent = 0
    captured_at = snapshot.get("captured_at_utc") or _utc_now().isoformat()
    for game in snapshot.get("live_games") or []:
        age = game.get("data_age_seconds")
        if game.get("signal_eligible") is not True or game.get("freshness") != "FRESH":
            continue
        if not isinstance(age, (int, float)) or age < 0 or age > MAX_DATA_AGE_SECONDS:
            continue
        match_id = str(game.get("match_id") or game.get("map_id") or "")
        if not match_id:
            continue
        last = store.get_state(f"openai_live_last:{match_id}")
        try:
            last_at = datetime.fromisoformat(last["at"]) if isinstance(last, dict) else None
        except (KeyError, TypeError, ValueError):
            last_at = None
        now = _utc_now()
        if last_at and (now - last_at).total_seconds() < MIN_INTERVAL_SECONDS:
            continue
        allowed, reason = _reserve_budget(store, RESERVATION_USD)
        if not allowed:
            print("OPENAI LIVE budget guard:", reason)
            continue
        try:
            report, actual_cost = _call_openai(api_key, game, captured_at)
            if not report:
                raise RuntimeError("OpenAI returned an empty analysis")
            _settle_budget(store, RESERVATION_USD, actual_cost)
            store.set_state(f"openai_live_last:{match_id}", {"at": now.isoformat()})
            for chat_id in recipients:
                try:
                    send_message(
                        chat_id,
                        "🤖 GPT LIVE · " + str(game.get("radiant_team")) + " — " + str(game.get("dire_team"))
                        + f"\\nМатч: {match_id} · возраст данных: {age} сек\\n"
                        + report + f"\\n\\nМодель: {MODEL} · стоимость запроса: ${actual_cost:.6f}"
                        + "\\nАналитический сигнал, не автоматическая ставка.",
                    )
                    sent += 1
                except Exception as exc:
                    print("OPENAI LIVE Telegram delivery failed:", type(exc).__name__)
            print("OPENAI LIVE completed; cost_usd=", round(actual_cost, 8))
        except urllib.error.HTTPError as exc:
            _settle_budget(store, RESERVATION_USD, None)
            print("OPENAI LIVE HTTP ERROR:", exc.code)
        except Exception as exc:
            _settle_budget(store, RESERVATION_USD, None)
            print("OPENAI LIVE ERROR:", type(exc).__name__, str(exc)[:160])
    return sent
