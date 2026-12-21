"""Public Binance USDT-M market data. No API keys required for paper mode."""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx

REST = "https://fapi.binance.com"
SKIP = {
    "USDCUSDT",
    "FDUSDUSDT",
    "TUSDUSDT",
    "USDPUSDT",
    "BUSDUSDT",
    "EURUSDT",
    "BTCDOMUSDT",
}


class BinancePublic:
    def __init__(self, timeout: float = 12.0) -> None:
        self._client = httpx.Client(timeout=timeout, headers={"User-Agent": "trend-bot/1.0"})
        self._crypto: set[str] | None = None
        self._kline_cache: dict[tuple[str, str, int], tuple[float, list[dict]]] = {}
        self._cache_lock = threading.Lock()

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: dict | None = None) -> Any:
        r = self._client.get(REST + path, params=params)
        r.raise_for_status()
        return r.json()

    def crypto_perps(self) -> set[str]:
        if self._crypto is not None:
            return self._crypto
        info = self._get("/fapi/v1/exchangeInfo")
        allowed = set()
        for row in info.get("symbols") or []:
            if (
                row.get("status") == "TRADING"
                and row.get("contractType") == "PERPETUAL"
                and row.get("underlyingType") == "COIN"
                and row.get("quoteAsset") == "USDT"
            ):
                allowed.add(str(row.get("symbol") or ""))
        self._crypto = allowed
        return allowed

    def top_symbols(self, n: int = 30, min_quote_volume: float = 20_000_000) -> list[dict]:
        allowed = self.crypto_perps()
        rows = self._get("/fapi/v1/ticker/24hr")
        out = []
        for row in rows:
            sym = str(row.get("symbol") or "")
            if sym not in allowed or not sym.endswith("USDT") or sym in SKIP:
                continue
            qv = float(row.get("quoteVolume") or 0)
            if qv < min_quote_volume:
                continue
            out.append(
                {
                    "symbol": sym,
                    "price": float(row.get("lastPrice") or 0),
                    "change_pct": float(row.get("priceChangePercent") or 0),
                    "quote_volume": qv,
                }
            )
        out.sort(key=lambda x: x["quote_volume"], reverse=True)
        return out[:n]

    def top_movers(self, n: int = 10, min_quote_volume: float = 1_000_000, hot: int = 10) -> list[dict]:
        """Top n gainers, top n losers, then hot volume pairs not already listed."""
        allowed = self.crypto_perps()
        rows = self._get("/fapi/v1/ticker/24hr")
        pool = []
        for row in rows:
            sym = str(row.get("symbol") or "")
            if sym not in allowed or not sym.endswith("USDT") or sym in SKIP:
                continue
            qv = float(row.get("quoteVolume") or 0)
            if qv < min_quote_volume:
                continue
            pool.append(
                {
                    "symbol": sym,
                    "price": float(row.get("lastPrice") or 0),
                    "change_pct": float(row.get("priceChangePercent") or 0),
                    "quote_volume": qv,
                }
            )
        gainers = sorted((r for r in pool if r["change_pct"] > 0), key=lambda x: x["change_pct"], reverse=True)[:n]
        losers = sorted((r for r in pool if r["change_pct"] < 0), key=lambda x: x["change_pct"])[:n]
        for row in gainers:
            row["bucket"] = "GAINER"
        for row in losers:
            row["bucket"] = "LOSER"
        chosen = {row["symbol"] for row in gainers + losers}
        hot_rows = []
        for row in sorted(pool, key=lambda x: x["quote_volume"], reverse=True):
            if row["symbol"] in chosen:
                continue
            item = dict(row)
            item["bucket"] = "HOT"
            hot_rows.append(item)
            if len(hot_rows) >= hot:
                break
        return gainers + losers + hot_rows

    def klines(self, symbol: str, interval: str, limit: int = 250, max_age: float | None = None) -> list[dict]:
        ttl = 0.8 if interval == "15m" else 15.0
        if max_age is not None:
            ttl = max_age
        key = (symbol, interval, limit)
        now = time.time()
        with self._cache_lock:
            hit = self._kline_cache.get(key)
            if hit and now - hit[0] <= ttl:
                return hit[1]
        raw = self._get(
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
        bars = []
        for k in raw:
            bars.append(
                {
                    "time": int(k[0] // 1000),
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                }
            )
        with self._cache_lock:
            self._kline_cache[key] = (time.time(), bars)
        return bars

    def last_price(self, symbol: str) -> float:
        row = self._get("/fapi/v1/ticker/price", {"symbol": symbol})
        return float(row["price"])

    def ping(self) -> bool:
        try:
            self._get("/fapi/v1/ping")
            return True
        except Exception:
            return False
