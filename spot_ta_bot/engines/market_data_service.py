"""Binance Market Data Service (Backend Engine B.1).

Uses Spot or USDT-M Futures public client based on MARKET_TYPE.
"""

from __future__ import annotations

from typing import Any

from spot_ta_bot.market_data.adapter import build_market_client
from spot_ta_bot.market_data.binance_public import ApiMonitor, BinancePublicClient


class BinanceMarketDataService:
    name = "Binance Market Data Service"
    engine_id = "market_data_service"

    def __init__(self, client: BinancePublicClient | None = None) -> None:
        self.client = client or build_market_client()

    @property
    def monitor(self) -> ApiMonitor:
        return self.client.monitor

    def snapshot(self, symbol: str, *, interval: str = "5m", limit: int = 200) -> dict[str, Any]:
        candles = self.client.fetch_klines(symbol, interval=interval, limit=limit)
        ticker = self.client.fetch_ticker(symbol)
        book = self.client.fetch_order_book(symbol, limit=20)
        return {
            "engine": self.engine_id,
            "ok": True,
            "symbol": symbol,
            "interval": interval,
            "candles": candles,
            "candle_count": len(candles),
            "ticker": ticker,
            "order_book": book,
            "active_base": getattr(self.client, "active_base", None),
            "api_monitor": self.monitor.as_dict(),
        }
