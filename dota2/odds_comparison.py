from __future__ import annotations

from math import isfinite


SUPPORTED_BOOKMAKERS = ("BetBoom", "PARI")


def _valid_decimal_odds(value):
    if isinstance(value, bool):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return isfinite(number) and number > 1.0


def compare_two_way_prices(
    team_a: str,
    team_b: str,
    bookmaker_prices: dict,
    model_probability_a: float | None = None,
    model_status: str = "NOT_CALIBRATED",
) -> dict:
    """Compare two-way decimal odds with a model estimate; never feeds odds into model.

    bookmaker_prices: {"BetBoom": {"team_a": 1.8, "team_b": 2.0}, ...}
    """
    if not team_a or not team_b or team_a == team_b:
        raise ValueError("Two distinct team names are required.")
    if not isinstance(bookmaker_prices, dict):
        raise TypeError("bookmaker_prices must be a mapping.")

    model_p = None
    if model_probability_a is not None:
        if isinstance(model_probability_a, bool):
            raise ValueError("Model probability must be numeric.")
        model_p = float(model_probability_a)
        if not isfinite(model_p) or not 0.0 < model_p < 1.0:
            raise ValueError("Model probability must be strictly between 0 and 1.")

    rows = {}
    for bookmaker, prices in bookmaker_prices.items():
        if not isinstance(prices, dict):
            continue
        odds_a = prices.get("team_a")
        odds_b = prices.get("team_b")
        if not _valid_decimal_odds(odds_a) or not _valid_decimal_odds(odds_b):
            rows[str(bookmaker)] = {
                "status": "INVALID_OR_MISSING_ODDS",
                "team_a": team_a,
                "team_b": team_b,
            }
            continue

        odds_a, odds_b = float(odds_a), float(odds_b)
        implied_a, implied_b = 1.0 / odds_a, 1.0 / odds_b
        total = implied_a + implied_b
        fair_a, fair_b = implied_a / total, implied_b / total
        row = {
            "status": "OK",
            "team_a": team_a,
            "team_b": team_b,
            "decimal_odds": {"team_a": odds_a, "team_b": odds_b},
            "raw_implied_probability": {
                "team_a": round(implied_a, 6),
                "team_b": round(implied_b, 6),
            },
            "overround": round(total - 1.0, 6),
            "devig_probability": {
                "team_a": round(fair_a, 6),
                "team_b": round(fair_b, 6),
            },
            "used_by_model": False,
        }
        if model_status == "CALIBRATED" and model_p is not None:
            row["model_comparison"] = {
                "model_probability": round(model_p, 6),
                "model_fair_odds": round(1.0 / model_p, 4),
                "market_edge_percentage_points": round((model_p - fair_a) * 100, 2),
                "expected_return_per_unit": round(model_p * odds_a - 1.0, 6),
            }
        else:
            row["model_comparison"] = None
            row["action_gate"] = "WAIT_MODEL_NOT_CALIBRATED"
        rows[str(bookmaker)] = row

    return {
        "team_a": team_a,
        "team_b": team_b,
        "model_status": model_status,
        "bookmaker_data_role": "EXTERNAL_BENCHMARK_ONLY",
        "bookmaker_data_used_by_model": False,
        "prices": rows,
        "note": (
            "Devig values are a proportional two-way market benchmark, not true probabilities. "
            "They must not be used as model inputs or training labels."
        ),
    }
