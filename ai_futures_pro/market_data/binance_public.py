"""Binance USDT-M (+ Spot) public REST — no legacy client code."""

from __future__ import annotations

from typing import Any

import httpx


class BinancePublicClient:
    def __init__(
        self,
        base_url: str = "https://fapi.binance.com",
        *,
        spot_base_url: str = "https://api.binance.com",
        timeout: float = 20.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.spot_base_url = spot_base_url.rstrip("/")
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout)
        self._spot = httpx.Client(base_url=self.spot_base_url, timeout=timeout)

    def close(self) -> None:
        self._client.close()
        self._spot.close()

    def exchange_info(self) -> dict[str, Any]:
        r = self._client.get("/fapi/v1/exchangeInfo")
        r.raise_for_status()
        return r.json()

    def ticker_24hr(self) -> list[dict[str, Any]]:
        r = self._client.get("/fapi/v1/ticker/24hr")
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def klines(self, symbol: str, interval: str = "15m", limit: int = 120) -> list[list[Any]]:
        r = self._client.get(
            "/fapi/v1/klines",
            params={"symbol": symbol, "interval": interval, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def premium_index(self, symbol: str) -> dict[str, Any]:
        r = self._client.get("/fapi/v1/premiumIndex", params={"symbol": symbol})
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def open_interest(self, symbol: str) -> dict[str, Any]:
        r = self._client.get("/fapi/v1/openInterest", params={"symbol": symbol})
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def open_interest_hist(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        r = self._client.get(
            "/futures/data/openInterestHist",
            params={"symbol": symbol, "period": period, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def funding_rate_hist(self, symbol: str, limit: int = 20) -> list[dict[str, Any]]:
        r = self._client.get(
            "/fapi/v1/fundingRate",
            params={"symbol": symbol, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def global_long_short_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        r = self._client.get(
            "/futures/data/globalLongShortAccountRatio",
            params={"symbol": symbol, "period": period, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def top_long_short_account_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        r = self._client.get(
            "/futures/data/topLongShortAccountRatio",
            params={"symbol": symbol, "period": period, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def top_long_short_position_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        r = self._client.get(
            "/futures/data/topLongShortPositionRatio",
            params={"symbol": symbol, "period": period, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def taker_long_short_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        r = self._client.get(
            "/futures/data/takerlongshortRatio",
            params={"symbol": symbol, "period": period, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def depth(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        r = self._client.get(
            "/fapi/v1/depth",
            params={"symbol": symbol, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def agg_trades(self, symbol: str, limit: int = 500) -> list[dict[str, Any]]:
        r = self._client.get(
            "/fapi/v1/aggTrades",
            params={"symbol": symbol, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def spot_price(self, symbol: str) -> dict[str, Any]:
        r = self._spot.get("/api/v3/ticker/price", params={"symbol": symbol})
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def top_usdt_perp_by_quote_volume(
        self, n: int = 40, min_quote: float = 1_000_000.0
    ) -> list[dict[str, Any]]:
        info = self.exchange_info()
        tradable = {
            s["symbol"]
            for s in info.get("symbols", [])
            if s.get("contractType") == "PERPETUAL"
            and s.get("quoteAsset") == "USDT"
            and s.get("status") == "TRADING"
        }
        rows = []
        for t in self.ticker_24hr():
            sym = t.get("symbol") or ""
            if sym not in tradable:
                continue
            try:
                qv = float(t.get("quoteVolume") or 0)
            except (TypeError, ValueError):
                continue
            if qv < min_quote:
                continue
            rows.append(
                {
                    "symbol": sym,
                    "last": float(t.get("lastPrice") or 0),
                    "quote_volume": qv,
                    "change_pct": float(t.get("priceChangePercent") or 0),
                }
            )
        rows.sort(key=lambda x: x["quote_volume"], reverse=True)
        return rows[:n]
