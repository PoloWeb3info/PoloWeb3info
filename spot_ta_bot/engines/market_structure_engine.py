"""Market Structure Engine (Backend Engine B.5 / PRD §7)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.market.engine import MarketEngine
from spot_ta_bot.modules.market.structure import MarketStructureConfig, analyze_market_structure


class MarketStructureEngine:
    name = "Market Structure Engine"
    engine_id = "market_structure_engine"

    def __init__(self, config: MarketStructureConfig | None = None) -> None:
        self.config = config or MarketStructureConfig()
        self._engine = MarketEngine(self.config)

    def evaluate(
        self,
        symbol: str,
        *,
        candles: list[dict[str, float]],
        order_book: dict[str, Any],
        ticker: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        snap = self._engine.evaluate(
            symbol, candles=candles, order_book=order_book, ticker=ticker or {}
        )
        ms = snap.market_structure or analyze_market_structure(candles, self.config)
        return {
            "engine": self.engine_id,
            "ok": snap.ready and bool(ms.get("ready")),
            "section": "7_automatic_market_structure_analysis",
            "structure": snap.structure,
            "support_resistance": snap.support_resistance,
            "volume": snap.volume,
            "volatility": snap.volatility,
            "order_book": snap.order_book,
            "market_structure": ms,
            "swing_high": ms.get("swing_high"),
            "swing_low": ms.get("swing_low"),
            "hh": ms.get("hh"),
            "hl": ms.get("hl"),
            "lh": ms.get("lh"),
            "ll": ms.get("ll"),
            "bos": ms.get("bos"),
            "choch": ms.get("choch"),
            "breakouts": ms.get("breakouts"),
            "retests": ms.get("retests"),
            "fake_breakouts": ms.get("fake_breakouts"),
            "drawings": ms.get("drawings"),
            "features": ms.get("features"),
            "rules": ms.get("rules"),
            "note": snap.note if snap.ready else (ms.get("reason") or snap.note),
        }
