"""Market-data adapter: Spot or USDT-M Futures based on MARKET_TYPE."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.market_data.binance_futures_public import BinanceFuturesPublicClient
from spot_ta_bot.market_data.binance_public import ApiMonitor, BinancePublicClient
from spot_ta_bot.modules.futures.config import market_type_is_futures


class FuturesPublicAdapter:
    """Present fapi public endpoints with the same method names as BinancePublicClient."""

    def __init__(self, client: BinanceFuturesPublicClient | None = None) -> None:
        self._f = client or BinanceFuturesPublicClient()
        self.active_base = getattr(self._f, "active_base", "https://fapi.binance.com")

    @property
    def monitor(self) -> ApiMonitor:
        return self._f.monitor

    @staticmethod
    def to_binance_symbol(symbol: str) -> str:
        return symbol.replace("/", "").replace("-", "").upper()

    def ping(self) -> bool:
        return self._f.ping()

    def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200) -> list[dict[str, float]]:
        raw = self._f.klines(symbol, interval=interval, limit=limit)
        out: list[dict[str, float]] = []
        for row in raw:
            out.append(
                {
                    "ts": float(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                    "quote_volume": float(row[7]) if len(row) > 7 else 0.0,
                }
            )
        return out

    def fetch_ticker(self, symbol: str) -> dict[str, float]:
        sym = self.to_binance_symbol(symbol)
        # fapi 24hr single symbol
        data = self._f._get("/fapi/v1/ticker/24hr", {"symbol": sym})  # noqa: SLF001
        if isinstance(data, list):
            data = next((x for x in data if str(x.get("symbol")) == sym), {}) or {}
        return {
            "last": float(data.get("lastPrice") or 0),
            "bid": float(data.get("bidPrice") or 0),
            "ask": float(data.get("askPrice") or 0),
            "quote_volume": float(data.get("quoteVolume") or 0),
            "price_change_pct": float(data.get("priceChangePercent") or 0),
        }

    def fetch_all_usdt_tickers_24h(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for item in self._f.ticker_24hr():
            sym = str(item.get("symbol") or "").upper()
            if not sym.endswith("USDT") or "_" in sym:
                continue
            rows.append(
                {
                    "symbol": sym,
                    "last": float(item.get("lastPrice") or 0),
                    "quote_volume": float(item.get("quoteVolume") or 0),
                    "price_change_pct": float(item.get("priceChangePercent") or 0),
                    "bid": float(item.get("bidPrice") or 0),
                    "ask": float(item.get("askPrice") or 0),
                }
            )
        rows.sort(key=lambda r: -float(r["quote_volume"]))
        return rows

    def fetch_order_book(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        raw = self._f._get(  # noqa: SLF001
            "/fapi/v1/depth",
            {"symbol": self.to_binance_symbol(symbol), "limit": int(limit)},
        )
        bids = [(float(p), float(q)) for p, q in raw.get("bids") or []]
        asks = [(float(p), float(q)) for p, q in raw.get("asks") or []]
        best_bid = bids[0][0] if bids else 0.0
        best_ask = asks[0][0] if asks else 0.0
        mid = (best_bid + best_ask) / 2.0 if best_bid and best_ask else 0.0
        spread_bps = ((best_ask - best_bid) / mid * 10_000.0) if mid > 0 else 0.0
        bid_depth = sum(p * q for p, q in bids[:10])
        ask_depth = sum(p * q for p, q in asks[:10])
        return {
            "bids": bids[:10],
            "asks": asks[:10],
            "best_bid": best_bid,
            "best_ask": best_ask,
            "mid": mid,
            "spread_bps": spread_bps,
            "bid_depth_quote": bid_depth,
            "ask_depth_quote": ask_depth,
            "depth_quote": bid_depth + ask_depth,
            "liquidity_quote": bid_depth + ask_depth,
        }


def build_market_client() -> BinancePublicClient | FuturesPublicAdapter:
    if market_type_is_futures():
        return FuturesPublicAdapter()
    return BinancePublicClient()
