"""Step 4.2 — Special Signal Detection (context interpretations, not place signals).

Combinations of Price + OI and extreme Funding are explained as market context.
They must never alone produce LONG/SHORT placement decisions.
"""

from __future__ import annotations

from typing import Any


SIGNAL_TABLE: list[dict[str, str]] = [
    {
        "id": "price_up_oi_up",
        "condition": "Price ↑ + OI ↑",
        "interpretation": "নতুন Position দিয়ে Trend Support / new positions supporting the trend",
    },
    {
        "id": "price_up_oi_down",
        "condition": "Price ↑ + OI ↓",
        "interpretation": "Short Covering হতে পারে / possible short covering",
    },
    {
        "id": "price_down_oi_up",
        "condition": "Price ↓ + OI ↑",
        "interpretation": "নতুন Short Position হতে পারে / possible new short positioning",
    },
    {
        "id": "price_down_oi_down",
        "condition": "Price ↓ + OI ↓",
        "interpretation": "Long Liquidation/Position Closing / longs closing or liquidating",
    },
    {
        "id": "funding_very_positive",
        "condition": "Funding খুব Positive",
        "interpretation": "Long Crowding Risk",
    },
    {
        "id": "funding_very_negative",
        "condition": "Funding খুব Negative",
        "interpretation": "Short Crowding Risk",
    },
]


def price_direction_from_closes(
    closes: list[float],
    *,
    lookback: int = 4,
    min_move_pct: float = 0.05,
) -> str:
    """Return up / down / flat from recent closes."""
    if len(closes) < 2:
        return "unknown"
    n = min(lookback, len(closes) - 1)
    a = float(closes[-(n + 1)])
    b = float(closes[-1])
    if a <= 0:
        return "unknown"
    pct = (b - a) / a * 100.0
    if pct >= min_move_pct:
        return "up"
    if pct <= -min_move_pct:
        return "down"
    return "flat"


def price_direction_from_oi_hist(hist: list[dict[str, Any]] | None) -> str:
    """Fallback: implied price ≈ sumOpenInterestValue / sumOpenInterest."""
    hist = hist or []
    if len(hist) < 2:
        return "unknown"
    prices: list[float] = []
    for row in hist[-6:]:
        oi = float(row.get("sumOpenInterest") or 0)
        val = float(row.get("sumOpenInterestValue") or 0)
        if oi > 0 and val > 0:
            prices.append(val / oi)
    return price_direction_from_closes(prices, lookback=min(3, max(1, len(prices) - 1)))


def detect_special_signals(
    *,
    price_dir: str,
    oi_dir: str,
    funding_rate: float | None,
    funding_extreme: float = 0.0005,
    funding_very: float = 0.001,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Detect Price+OI / Funding crowding interpretations.

    Returns context-only signals. ``places_trade`` is always False.
    """
    active: list[dict[str, Any]] = []
    risks: list[str] = []

    combo_id = None
    if price_dir == "up" and oi_dir == "increasing":
        combo_id = "price_up_oi_up"
    elif price_dir == "up" and oi_dir == "decreasing":
        combo_id = "price_up_oi_down"
    elif price_dir == "down" and oi_dir == "increasing":
        combo_id = "price_down_oi_up"
    elif price_dir == "down" and oi_dir == "decreasing":
        combo_id = "price_down_oi_down"

    meta = {row["id"]: row for row in SIGNAL_TABLE}
    if combo_id and combo_id in meta:
        row = meta[combo_id]
        active.append(
            {
                "id": combo_id,
                "kind": "price_oi",
                "condition": row["condition"],
                "interpretation": row["interpretation"],
                "price_dir": price_dir,
                "oi_dir": oi_dir,
                "places_trade": False,
            }
        )

    fr = float(funding_rate) if funding_rate is not None else None
    if fr is not None:
        if fr >= funding_very:
            row = meta["funding_very_positive"]
            active.append(
                {
                    "id": "funding_very_positive",
                    "kind": "funding_crowd",
                    "condition": row["condition"],
                    "interpretation": row["interpretation"],
                    "funding_rate": fr,
                    "severity": "high",
                    "places_trade": False,
                }
            )
            risks.append("long_crowding")
        elif fr >= funding_extreme:
            active.append(
                {
                    "id": "funding_positive_elevated",
                    "kind": "funding_crowd",
                    "condition": "Funding Positive (elevated)",
                    "interpretation": "Long Crowding Risk (elevated, not extreme)",
                    "funding_rate": fr,
                    "severity": "elevated",
                    "places_trade": False,
                }
            )
            risks.append("long_crowding_elevated")
        elif fr <= -funding_very:
            row = meta["funding_very_negative"]
            active.append(
                {
                    "id": "funding_very_negative",
                    "kind": "funding_crowd",
                    "condition": row["condition"],
                    "interpretation": row["interpretation"],
                    "funding_rate": fr,
                    "severity": "high",
                    "places_trade": False,
                }
            )
            risks.append("short_crowding")
        elif fr <= -funding_extreme:
            active.append(
                {
                    "id": "funding_negative_elevated",
                    "kind": "funding_crowd",
                    "condition": "Funding Negative (elevated)",
                    "interpretation": "Short Crowding Risk (elevated, not extreme)",
                    "funding_rate": fr,
                    "severity": "elevated",
                    "places_trade": False,
                }
            )
            risks.append("short_crowding_elevated")

    primary = active[0] if active else None
    return {
        "step": "4.2",
        "engine": "special_signal_v1",
        "table": SIGNAL_TABLE,
        "price_dir": price_dir,
        "oi_dir": oi_dir,
        "funding_rate": fr,
        "signals": active,
        "primary": primary,
        "crowding_risks": risks,
        "context": context or {},
        "places_trade": False,
        "rule": "special_signals_are_context_not_entry",
        "note": "এগুলো এককভাবে LONG/SHORT Signal নয়; Context অনুযায়ী ব্যাখ্যা",
    }
