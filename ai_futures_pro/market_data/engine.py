"""Market Data Engine — live collection via public REST (WS hook ready)."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.storage.cache import MemoryCache, RedisCache


class MarketDataEngine:
    name = "market_data_engine"

    def __init__(
        self,
        client: BinancePublicClient,
        cache: MemoryCache | RedisCache,
        *,
        kline_ttl_sec: float = 45.0,
        ticker_ttl_sec: float = 45.0,
    ):
        self.client = client
        self.cache = cache
        self.kline_ttl_sec = kline_ttl_sec
        self.ticker_ttl_sec = ticker_ttl_sec

    def universe(self, n: int, min_quote: float) -> list[dict[str, Any]]:
        key = f"md:universe:{n}:{int(min_quote)}"
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        try:
            rows = self.client.top_usdt_perp_by_quote_volume(n, min_quote)
        except Exception:  # noqa: BLE001
            rows = []
        if rows:
            self.cache.set(key, rows, ttl_sec=self.ticker_ttl_sec)
        return rows

    def klines(self, symbol: str, interval: str, limit: int = 120) -> list[list[Any]]:
        key = f"md:klines:{symbol}:{interval}:{limit}"
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        try:
            rows = self.client.klines(symbol, interval, limit)
        except Exception:  # noqa: BLE001 — never break admin /api/state on ban/timeout
            return []
        if rows:
            # Tag source for Analysis UI (spot fallback when fapi banned)
            src = getattr(self.client, "last_klines_source", None) or "unknown"
            meta_key = f"md:klines_src:{symbol}:{interval}:{limit}"
            self.cache.set(meta_key, src, ttl_sec=self.kline_ttl_sec)
            self.cache.set(key, rows, ttl_sec=self.kline_ttl_sec)
        return rows

    def klines_source(self, symbol: str, interval: str, limit: int = 120) -> str | None:
        return self.cache.get(f"md:klines_src:{symbol}:{interval}:{limit}")

    def mark_price(self, symbol: str) -> float | None:
        """Lightweight mark for position manager — not a full analysis trigger."""
        key = f"md:mark:{symbol}"
        hit = self.cache.get(key)
        if hit is not None:
            return float(hit)
        try:
            px = self.client.premium_index(symbol)
            last = float(px.get("markPrice") or px.get("lastPrice") or 0) or None
            if last:
                self.cache.set(key, last, ttl_sec=8.0)
            return last
        except Exception:  # noqa: BLE001
            return None
