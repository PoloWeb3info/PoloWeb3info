"""Step 6.1 — Position Sizing (Execution Brain).

Capital → risk % → dollar risk → size from stop-loss distance.
Leverage never increases risk; it only affects margin/notional capacity.
"""

from __future__ import annotations

from typing import Any


# Example table for $300 capital (documentation / UI)
EXAMPLE_CAPITAL_USDT = 300.0
EXAMPLE_RISK_TABLE = [
    {"risk_pct": 0.25, "dollar_risk": 0.75},
    {"risk_pct": 0.50, "dollar_risk": 1.50},
    {"risk_pct": 0.75, "dollar_risk": 2.25},
    {"risk_pct": 1.00, "dollar_risk": 3.00},
]

# Paper trading initial preference
DEFAULT_RISK_PER_TRADE_PCT = 0.5

ALLOWED_RISK_PRESETS = (0.25, 0.50, 0.75, 1.00)


def dollar_risk(capital: float, risk_per_trade_pct: float) -> float:
    return float(capital) * (float(risk_per_trade_pct) / 100.0)


def risk_table_for_capital(capital: float = EXAMPLE_CAPITAL_USDT) -> list[dict[str, float]]:
    return [
        {
            "risk_pct": pct,
            "dollar_risk": round(dollar_risk(capital, pct), 4),
        }
        for pct in ALLOWED_RISK_PRESETS
    ]


def size_from_stop(
    *,
    capital: float,
    entry: float,
    stop: float,
    risk_per_trade_pct: float = DEFAULT_RISK_PER_TRADE_PCT,
    risk_size_mult: float = 1.0,
    leverage: float = 1.0,
    max_margin_pct_of_capital: float = 1.0,
    max_notional_usdt: float | None = None,
) -> dict[str, Any]:
    """Size position so SL loss ≈ capital × risk% (leverage does not raise risk).

    qty = risk_usdt / |entry − stop|
    notional = qty × entry
    margin = notional / leverage  (capacity only)
    If margin exceeds allowed capital fraction, qty is scaled DOWN (risk shrinks).
    """
    mult = max(0.0, min(1.0, float(risk_size_mult)))
    risk_pct = float(risk_per_trade_pct)
    lev = max(1.0, float(leverage or 1.0))
    stop_dist = abs(float(entry) - float(stop))
    entry_f = float(entry)
    capital_f = float(capital)

    base = {
        "step": "6.1",
        "engine": "position_sizing_v1",
        "capital": capital_f,
        "risk_per_trade_pct": risk_pct,
        "risk_size_mult": mult,
        "leverage": lev,
        "leverage_increases_risk": False,
        "rule": "size_from_stop_loss_risk_budget",
        "note": (
            "Leverage ব্যবহার করে Risk বাড়ানো হবে না। "
            "Position Size = Stop Loss পর্যন্ত সম্ভাব্য ক্ষতির ভিত্তিতে।"
        ),
    }

    if entry_f <= 0 or stop_dist <= 0:
        return {**base, "ok": False, "error": "bad_entry_or_stop", "notional": 0.0, "qty": 0.0}

    if mult <= 0:
        return {
            **base,
            "ok": False,
            "error": "risk_size_mult_zero",
            "notional": 0.0,
            "qty": 0.0,
            "risk_usdt": 0.0,
        }

    risk_budget = dollar_risk(capital_f, risk_pct) * mult
    qty = risk_budget / stop_dist
    notional = qty * entry_f

    # Optional hard notional cap (safety) — never used to increase risk
    capped = False
    if max_notional_usdt is not None and notional > float(max_notional_usdt) * mult:
        notional = float(max_notional_usdt) * mult
        qty = notional / entry_f
        capped = True

    # Margin capacity: leverage cannot increase risk_budget; may force smaller size
    margin = notional / lev
    max_margin = capital_f * max(0.0, min(1.0, float(max_margin_pct_of_capital)))
    margin_scaled = False
    if margin > max_margin and max_margin > 0:
        scale = max_margin / margin
        qty *= scale
        notional *= scale
        margin = notional / lev
        margin_scaled = True

    realized_risk = qty * stop_dist

    return {
        **base,
        "ok": True,
        "entry": entry_f,
        "stop": float(stop),
        "stop_distance": round(stop_dist, 8),
        "risk_budget_usdt": round(risk_budget, 6),
        "risk_usdt": round(realized_risk, 6),
        "qty": round(qty, 8),
        "notional": round(notional, 4),
        "margin_usdt": round(margin, 4),
        "capped_by_max_notional": capped,
        "scaled_by_margin_capacity": margin_scaled,
        "example_table_300": EXAMPLE_RISK_TABLE,
    }
