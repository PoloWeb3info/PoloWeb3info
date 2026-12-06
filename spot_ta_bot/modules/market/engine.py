"""Market structure / S/R / order book (PRD §2 #1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class MarketSnapshot:
    symbol: str
    structure: dict[str, Any] = field(default_factory=dict)
    support_resistance: dict[str, Any] = field(default_factory=dict)
    order_book: dict[str, Any] = field(default_factory=dict)
    volume: dict[str, Any] = field(default_factory=dict)
    volatility: dict[str, Any] = field(default_factory=dict)
    ticker: dict[str, Any] = field(default_factory=dict)
    ready: bool = False
    note: str = ""


class MarketEngine:
    name = "market"

    def evaluate(
        self,
        symbol: str,
        *,
        candles: list[dict[str, float]] | None = None,
        order_book: dict[str, Any] | None = None,
        ticker: dict[str, Any] | None = None,
    ) -> MarketSnapshot:
        candles = candles or []
        order_book = order_book or {}
        ticker = ticker or {}
        if len(candles) < 30 or not order_book.get("mid"):
            return MarketSnapshot(symbol=symbol, ready=False, note="market_data_incomplete")

        closes = [c["close"] for c in candles]
        highs = [c["high"] for c in candles]
        lows = [c["low"] for c in candles]
        vols = [c["volume"] for c in candles]
        # simple swing S/R from last 50 bars
        window = min(50, len(candles))
        support = min(lows[-window:])
        resistance = max(highs[-window:])
        # structure: higher-highs / lower-lows over last 3 swings (approx via thirds)
        third = window // 3 or 1
        seg = closes[-window:]
        m1 = sum(seg[:third]) / third
        m2 = sum(seg[third : 2 * third]) / max(1, len(seg[third : 2 * third]))
        m3 = sum(seg[2 * third :]) / max(1, len(seg[2 * third :]))
        if m3 > m2 > m1:
            structure = "uptrend"
        elif m3 < m2 < m1:
            structure = "downtrend"
        else:
            structure = "range"

        vol_now = vols[-1]
        vol_ma = sum(vols[-20:]) / min(20, len(vols))
        atr_proxy = sum(highs[i] - lows[i] for i in range(-14, 0)) / 14.0

        return MarketSnapshot(
            symbol=symbol,
            structure={"trend": structure, "m1": m1, "m2": m2, "m3": m3},
            support_resistance={"support": support, "resistance": resistance},
            order_book={
                "mid": order_book.get("mid"),
                "spread_bps": order_book.get("spread_bps"),
                "best_bid": order_book.get("best_bid"),
                "best_ask": order_book.get("best_ask"),
            },
            volume={"last": vol_now, "ma20": vol_ma, "ratio": vol_now / vol_ma if vol_ma else 0},
            volatility={"atr_proxy": atr_proxy, "atr_pct": atr_proxy / closes[-1] * 100 if closes[-1] else 0},
            ticker=ticker,
            ready=True,
            note="ok",
        )
