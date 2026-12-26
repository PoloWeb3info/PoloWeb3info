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
INTERVAL_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "2h": 7200, "4h": 14400}


class BinancePublic:
    def __init__(self, timeout: float = 12.0) -> None:
        self._client = httpx.Client(timeout=timeout, headers={"User-Agent": "trend-bot/1.0"})
        self._crypto: set[str] | None = None
        self._kline_cache: dict[tuple[str, str, int], tuple[float, list[dict]]] = {}
        self._ticker_cache: tuple[float, list] | None = None
        self._cache_lock = threading.Lock()

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: dict | None = None, tries: int = 4) -> Any:
        delay = 0.8
        last_error: Exception | None = None
        for _ in range(tries):
            r = self._client.get(REST + path, params=params)
            if r.status_code == 429:
                last_error = httpx.HTTPStatusError(
                    f"Too many requests for {path}",
                    request=r.request,
                    response=r,
                )
                time.sleep(delay)
                delay = min(delay * 2, 4)
                continue
            r.raise_for_status()
            return r.json()
        if last_error:
            raise last_error
        raise RuntimeError(f"Binance request failed for {path}")

    def _tickers(self) -> list:
        now = time.time()
        with self._cache_lock:
            hit = self._ticker_cache
            if hit and now - hit[0] <= 3:
                return hit[1]
        rows = self._get("/fapi/v1/ticker/24hr")
        with self._cache_lock:
            self._ticker_cache = (time.time(), rows)
        return rows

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
        rows = self._tickers()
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

    def top_movers(self, n: int = 10, min_quote_volume: float = 20_000_000) -> list[dict]:
        """Top n gainers and top n losers on USDT-M crypto perpetuals."""
        allowed = self.crypto_perps()
        rows = self._tickers()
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
        return gainers + losers

    def klines(self, symbol: str, interval: str, limit: int = 250, max_age: float | None = None, tries: int = 4) -> list[dict]:
        ttl = 0.8 if interval == "15m" else 15.0
        if max_age is not None:
            ttl = max_age
        key = (symbol, interval, limit)
        now = time.time()
        with self._cache_lock:
            hit = self._kline_cache.get(key)
            if hit and now - hit[0] <= ttl:
                bars = hit[1]
                step = INTERVAL_SEC.get(interval)
                # Keep the cache until this candle closes, even if the age limit is long.
                if not step or not bars or bars[-1]["time"] + step > now:
                    return bars
        raw = self._get(
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": limit},
            tries,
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
                    "quote_volume": float(k[7]),
                }
            )
        with self._cache_lock:
            self._kline_cache[key] = (time.time(), bars)
        return bars

    def last_price(self, symbol: str) -> float:
        row = self._get("/fapi/v1/ticker/price", {"symbol": symbol})
        return float(row["price"])

    def mark_price(self, symbol: str) -> float:
        row = self._get("/fapi/v1/premiumIndex", {"symbol": symbol})
        return float(row.get("markPrice") or 0)

    def ticker_row(self, symbol: str) -> dict:
        row = self._get("/fapi/v1/ticker/24hr", {"symbol": symbol})
        return {
            "symbol": symbol,
            "price": float(row.get("lastPrice") or 0),
            "change_pct": float(row.get("priceChangePercent") or 0),
            "quote_volume": float(row.get("quoteVolume") or 0),
            "bucket": "OPEN",
        }

    def ping(self) -> bool:
        try:
            self._get("/fapi/v1/ping")
            return True
        except Exception:
            return False
