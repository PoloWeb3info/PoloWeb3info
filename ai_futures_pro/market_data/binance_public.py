"""Binance USDT-M (+ Spot) public REST — no legacy client code."""

from __future__ import annotations

import time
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
        headers = {"User-Agent": "ai-futures-pro/0.9.1"}
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, headers=headers)
        self._spot = httpx.Client(base_url=self.spot_base_url, timeout=timeout, headers=headers)

    def _get(self, path: str, params: dict[str, Any] | None = None, *, retries: int = 2) -> Any:
        last_exc: Exception | None = None
        for attempt in range(max(1, retries)):
            try:
                r = self._client.get(path, params=params or {})
                if r.status_code in {418, 429, 403, 451}:
                    # Fail fast under IP ban — long sleeps freeze admin Scan/Market
                    time.sleep(0.25 * (attempt + 1))
                    last_exc = httpx.HTTPStatusError(
                        f"binance_{r.status_code}", request=r.request, response=r
                    )
                    continue
                r.raise_for_status()
                return r.json()
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                time.sleep(0.2 * (attempt + 1))
        if last_exc:
            raise last_exc
        return None

    def close(self) -> None:
        self._client.close()
        self._spot.close()

    def exchange_info(self) -> dict[str, Any]:
        data = self._get("/fapi/v1/exchangeInfo")
        return data if isinstance(data, dict) else {}

    def ticker_24hr(self) -> list[dict[str, Any]]:
        data = self._get("/fapi/v1/ticker/24hr")
        return data if isinstance(data, list) else []

    def klines(self, symbol: str, interval: str = "15m", limit: int = 120) -> list[list[Any]]:
        data = self._get(
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
        return data if isinstance(data, list) else []

    def premium_index(self, symbol: str) -> dict[str, Any]:
        data = self._get("/fapi/v1/premiumIndex", {"symbol": symbol})
        return data if isinstance(data, dict) else {}

    def open_interest(self, symbol: str) -> dict[str, Any]:
        data = self._get("/fapi/v1/openInterest", {"symbol": symbol})
        return data if isinstance(data, dict) else {}

    def open_interest_hist(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        data = self._get(
            "/futures/data/openInterestHist",
            {"symbol": symbol, "period": period, "limit": limit},
        )
        return data if isinstance(data, list) else []

    def funding_rate_hist(self, symbol: str, limit: int = 20) -> list[dict[str, Any]]:
        data = self._get("/fapi/v1/fundingRate", {"symbol": symbol, "limit": limit})
        return data if isinstance(data, list) else []

    def global_long_short_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        data = self._get(
            "/futures/data/globalLongShortAccountRatio",
            {"symbol": symbol, "period": period, "limit": limit},
        )
        return data if isinstance(data, list) else []


    def top_long_short_account_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        data = self._get(
            "/futures/data/topLongShortAccountRatio",
            {"symbol": symbol, "period": period, "limit": limit},
        )
        return data if isinstance(data, list) else []


    def top_long_short_position_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        data = self._get(
            "/futures/data/topLongShortPositionRatio",
            {"symbol": symbol, "period": period, "limit": limit},
        )
        return data if isinstance(data, list) else []


    def taker_long_short_ratio(
        self, symbol: str, period: str = "15m", limit: int = 30
    ) -> list[dict[str, Any]]:
        data = self._get(
            "/futures/data/takerlongshortRatio",
            {"symbol": symbol, "period": period, "limit": limit},
        )
        return data if isinstance(data, list) else []


    def depth(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        data = self._get("/fapi/v1/depth", {"symbol": symbol, "limit": limit})
        return data if isinstance(data, dict) else {}

    def agg_trades(self, symbol: str, limit: int = 500) -> list[dict[str, Any]]:
        data = self._get("/fapi/v1/aggTrades", {"symbol": symbol, "limit": limit})
        return data if isinstance(data, list) else []

    def spot_price(self, symbol: str) -> dict[str, Any]:
        r = self._spot.get("/api/v3/ticker/price", params={"symbol": symbol})
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def top_usdt_perp_by_quote_volume(
        self, n: int = 40, min_quote: float = 1_000_000.0
    ) -> list[dict[str, Any]]:
        # Prefer ticker first — exchangeInfo alone can 418 and blank the whole pair list
        try:
            tickers = self.ticker_24hr()
        except Exception:  # noqa: BLE001
            tickers = []
        tradable: set[str] | None = None
        try:
            info = self.exchange_info()
            tradable = {
                s["symbol"]
                for s in info.get("symbols", [])
                if s.get("contractType") == "PERPETUAL"
                and s.get("quoteAsset") == "USDT"
                and s.get("status") == "TRADING"
            }
            if not tradable:
                tradable = None
        except Exception:  # noqa: BLE001
            tradable = None
        rows = []
        for t in tickers:
            sym = str(t.get("symbol") or "")
            if tradable is not None:
                if sym not in tradable:
                    continue
            else:
                # Fallback without exchangeInfo: USDT-quoted linear symbols only
                if not sym.endswith("USDT") or "_" in sym or sym.endswith("USDTUSDT"):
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
