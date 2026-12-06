"""Market Structure Engine (Backend Engine B.5)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.market.engine import MarketEngine


class MarketStructureEngine:
    name = "Market Structure Engine"
    engine_id = "market_structure_engine"

    def __init__(self) -> None:
        self._engine = MarketEngine()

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
        return {
            "engine": self.engine_id,
            "ok": snap.ready,
            "structure": snap.structure,
            "support_resistance": snap.support_resistance,
            "volume": snap.volume,
            "volatility": snap.volatility,
            "order_book": snap.order_book,
            "note": snap.note,
        }
