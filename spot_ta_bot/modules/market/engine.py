"""Market structure / S/R / order book (PRD §2 #1 + §7)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.market.structure import MarketStructureConfig, analyze_market_structure


@dataclass
class MarketSnapshot:
    symbol: str
    structure: dict[str, Any] = field(default_factory=dict)
    support_resistance: dict[str, Any] = field(default_factory=dict)
    order_book: dict[str, Any] = field(default_factory=dict)
    volume: dict[str, Any] = field(default_factory=dict)
    volatility: dict[str, Any] = field(default_factory=dict)
    ticker: dict[str, Any] = field(default_factory=dict)
    market_structure: dict[str, Any] = field(default_factory=dict)
    ready: bool = False
    note: str = ""


class MarketEngine:
    name = "market"

    def __init__(self, structure_cfg: MarketStructureConfig | None = None) -> None:
        self.structure_cfg = structure_cfg or MarketStructureConfig()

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

        ms = analyze_market_structure(candles, self.structure_cfg)
        trend = (ms.get("trend") if ms.get("ready") else None) or "range"

        # Legacy simple S/R fallback levels + §7 zones
        window = min(50, len(candles))
        legacy_support = min(lows[-window:])
        legacy_resistance = max(highs[-window:])
        supports = list((ms.get("drawings") or {}).get("supports") or [])
        resistances = list((ms.get("drawings") or {}).get("resistances") or [])
        if not supports:
            supports = [legacy_support]
        if not resistances:
            resistances = [legacy_resistance]

        vol_now = vols[-1]
        vol_ma = sum(vols[-20:]) / min(20, len(vols))
        atr_proxy = float(ms.get("atr") or 0) or (
            sum(highs[i] - lows[i] for i in range(-14, 0)) / 14.0
        )

        structure = {
            "trend": trend,
            "section": "7_automatic_market_structure_analysis",
            "bos_count": len(ms.get("bos") or []),
            "choch_count": len(ms.get("choch") or []),
            "last_event": (ms.get("structure_events") or [None])[-1] if ms.get("ready") else None,
            "active_event": ms.get("active_event"),
            "confirmed_pivots": len(ms.get("pivots") or []),
            "rules": ms.get("rules"),
        }

        return MarketSnapshot(
            symbol=symbol,
            structure=structure,
            support_resistance={
                "support": supports[0] if supports else legacy_support,
                "resistance": resistances[0] if resistances else legacy_resistance,
                "supports": supports,
                "resistances": resistances,
                "support_zones": ms.get("support_zones") or [],
                "resistance_zones": ms.get("resistance_zones") or [],
                "drawings": ms.get("drawings") or {},
            },
            order_book={
                "mid": order_book.get("mid"),
                "spread_bps": order_book.get("spread_bps"),
                "best_bid": order_book.get("best_bid"),
                "best_ask": order_book.get("best_ask"),
                "bid_depth_quote": order_book.get("bid_depth_quote"),
                "ask_depth_quote": order_book.get("ask_depth_quote"),
                "depth_quote": order_book.get("depth_quote")
                or (
                    float(order_book.get("bid_depth_quote") or 0)
                    + float(order_book.get("ask_depth_quote") or 0)
                )
                or None,
                "liquidity_quote": order_book.get("liquidity_quote")
                or order_book.get("depth_quote")
                or (
                    float(order_book.get("bid_depth_quote") or 0)
                    + float(order_book.get("ask_depth_quote") or 0)
                )
                or None,
            },
            volume={
                "last": vol_now,
                "ma20": vol_ma,
                "ratio": vol_now / vol_ma if vol_ma else 0,
                # 24h change from ticker — Strategy C / VBR late-pump filters need this.
                "change_24h_pct": float(
                    ticker.get("price_change_pct")
                    or ticker.get("change_24h_pct")
                    or 0
                ),
            },
            volatility={"atr_proxy": atr_proxy, "atr_pct": atr_proxy / closes[-1] * 100 if closes[-1] else 0},
            ticker=ticker,
            market_structure=ms if ms.get("ready") else {"ready": False, "reason": ms.get("reason")},
            ready=True,
            note="ok",
        )
