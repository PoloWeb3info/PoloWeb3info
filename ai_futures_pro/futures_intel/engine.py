"""Futures Intelligence — OI, funding, liquidation proxies.

Uses Binance public derivatives endpoints first; CoinGlass when API key set.
Refreshed on interval / selected-symbol events — never every tick.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.storage.cache import MemoryCache, RedisCache


class FuturesIntelligenceEngine:
    name = "futures_intelligence"

    def __init__(
        self,
        client: BinancePublicClient,
        cache: MemoryCache | RedisCache,
        *,
        coinglass_api_key: str = "",
        ttl_sec: float = 90.0,
    ):
        self.client = client
        self.cache = cache
        self.coinglass_api_key = coinglass_api_key
        self.ttl_sec = ttl_sec

    def snapshot(self, symbol: str) -> dict[str, Any]:
        key = f"fi:{symbol}"
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        data: dict[str, Any] = {
            "symbol": symbol,
            "source": "binance_public",
            "oi": None,
            "funding": None,
            "mark_price": None,
            "liquidations": None,
            "coinglass": None,
            "status": "ok",
        }
        try:
            prem = self.client.premium_index(symbol)
            data["funding"] = {
                "last_funding_rate": float(prem.get("lastFundingRate") or 0),
                "next_funding_time": prem.get("nextFundingTime"),
                "mark_price": float(prem.get("markPrice") or 0),
            }
            data["mark_price"] = data["funding"]["mark_price"]
        except Exception as exc:  # noqa: BLE001
            data["funding_error"] = f"{type(exc).__name__}"

        try:
            oi = self.client.open_interest(symbol)
            data["oi"] = {
                "open_interest": float(oi.get("openInterest") or 0),
                "symbol": oi.get("symbol") or symbol,
            }
        except Exception as exc:  # noqa: BLE001
            data["oi_error"] = f"{type(exc).__name__}"

        if self.coinglass_api_key:
            data["coinglass"] = {
                "status": "key_present_not_wired",
                "note": "Live CoinGlass HTTP wiring lands in a later phase",
            }
        else:
            data["coinglass"] = {
                "status": "stub",
                "note": "Set COINGLASS_API_KEY for derivatives enrichment",
            }

        # Liquidation stream needs authenticated/specialized feed — placeholder
        data["liquidations"] = {
            "status": "deferred",
            "note": "Interval fetch via CoinGlass/Binance forceOrder later",
        }
        self.cache.set(key, data, ttl_sec=self.ttl_sec)
        return data
