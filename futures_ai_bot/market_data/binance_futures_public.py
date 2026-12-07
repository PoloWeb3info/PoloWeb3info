"""Binance USDT-M Futures public REST client (fapi)."""

from __future__ import annotations

from typing import Any

from futures_ai_bot.market_data.http import JsonGetter, build_url, default_json_get

DEFAULT_FAPI_BASE = "https://fapi.binance.com"


class BinanceFuturesPublicClient:
    """Public market-data endpoints only — no signing / no orders."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_FAPI_BASE,
        json_get: JsonGetter | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._json_get = json_get or (lambda url: default_json_get(url, timeout=timeout))

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = build_url(self.base_url, path, params)
        return self._json_get(url)

    def exchange_info(self) -> dict[str, Any]:
        data = self._get("/fapi/v1/exchangeInfo")
        if not isinstance(data, dict):
            raise RuntimeError("exchangeInfo_invalid_payload")
        return data

    def ticker_24hr(self, symbol: str | None = None) -> list[dict[str, Any]] | dict[str, Any]:
        params = {"symbol": normalize_fapi_symbol(symbol)} if symbol else None
        data = self._get("/fapi/v1/ticker/24hr", params)
        if symbol:
            if not isinstance(data, dict):
                raise RuntimeError("ticker24hr_invalid_payload")
            return data
        if not isinstance(data, list):
            raise RuntimeError("ticker24hr_invalid_payload")
        return [row for row in data if isinstance(row, dict)]

    def premium_index(self, symbol: str | None = None) -> dict[str, Any] | list[dict[str, Any]]:
        params = {"symbol": normalize_fapi_symbol(symbol)} if symbol else None
        data = self._get("/fapi/v1/premiumIndex", params)
        if symbol:
            if not isinstance(data, dict):
                raise RuntimeError("premiumIndex_invalid_payload")
            return data
        if not isinstance(data, list):
            raise RuntimeError("premiumIndex_invalid_payload")
        return [row for row in data if isinstance(row, dict)]

    def klines(
        self,
        symbol: str,
        interval: str,
        *,
        limit: int = 200,
    ) -> list[list[Any]]:
        sym = normalize_fapi_symbol(symbol)
        data = self._get(
            "/fapi/v1/klines",
            {
                "symbol": sym,
                "interval": interval,
                "limit": int(limit),
            },
        )
        if not isinstance(data, list):
            raise RuntimeError("klines_invalid_payload")
        return [row for row in data if isinstance(row, list)]


def normalize_fapi_symbol(symbol: str) -> str:
    return str(symbol or "").replace("/", "").replace("-", "").replace("_", "").upper()


def parse_kline_rows(rows: list[list[Any]]) -> list[dict[str, Any]]:
    """Normalize Binance kline arrays into dict candles (closed bars only if caller filters)."""
    out: list[dict[str, Any]] = []
    for row in rows:
        if len(row) < 6:
            continue
        try:
            out.append(
                {
                    "open_time": int(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                    "close_time": int(row[6]) if len(row) > 6 else None,
                }
            )
        except (TypeError, ValueError):
            continue
    return out
