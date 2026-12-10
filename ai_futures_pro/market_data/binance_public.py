"""Binance USDT-M (+ Spot) public REST — no legacy client code."""

from __future__ import annotations

import time
from typing import Any

import httpx

# Equity / commodity / leveraged / stock-token bases — never in "top 100 crypto"
_NON_CRYPTO_BASES = {
    "SOXL",
    "SOXS",
    "SOXLB",
    "SOXSB",
    "NVDA",
    "NVDAB",
    "TSLA",
    "TSLAB",
    "AAPL",
    "AAPLB",
    "AMZN",
    "AMZNB",
    "META",
    "METAB",
    "GOOG",
    "GOOGL",
    "GOOGLB",
    "MSFT",
    "MSFTB",
    "COIN",
    "COINB",
    "MSTR",
    "MSTRB",
    "SNDK",
    "SNDKB",
    "CRCL",
    "CRCLB",
    "SPCX",
    "SPCXB",
    "KORU",
    "KORUB",
    "ANT",
    "ANTB",
    "MU",
    "MUB",
    "HOOD",
    "HOODB",
    "PLTR",
    "PLTRB",
    "XAU",
    "XAG",
    "XPT",
    "XPD",
    "XAUT",
    "PAXG",
    "SLV",
    "GLD",
    "QQQ",
    "QQQB",
    "SPY",
    "SPYB",
    "IWM",
    "IWMB",
}
# Stablecoin bases — not directional crypto setups for our scanner
_STABLE_BASES = {
    "USDC",
    "FDUSD",
    "TUSD",
    "USDP",
    "DAI",
    "EUR",
    "GBP",
    "AEUR",
    "BFUSD",
    "USD1",
    "RLUSD",
    "RWUSD",
    "USDE",
    "USDD",
    "PYUSD",
    "GUSD",
    "BUSD",
    "TUSD",
    "USTC",
    "EURC",
}

# Hard fallback when both fapi + spot ranking are unavailable (crypto USDT only)
FALLBACK_TOP_CRYPTO_USDT = [
    "BTCUSDT",
    "ETHUSDT",
    "BNBUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "TRXUSDT",
    "TONUSDT",
    "DOTUSDT",
    "MATICUSDT",
    "POLUSDT",
    "LTCUSDT",
    "BCHUSDT",
    "NEARUSDT",
    "UNIUSDT",
    "APTUSDT",
    "ATOMUSDT",
    "FILUSDT",
    "ARBUSDT",
    "OPUSDT",
    "SUIUSDT",
    "INJUSDT",
    "AAVEUSDT",
    "ENAUSDT",
    "WLDUSDT",
    "SEIUSDT",
    "TIAUSDT",
    "PEPEUSDT",
    "SHIBUSDT",
    "WIFUSDT",
    "BONKUSDT",
    "FETUSDT",
    "RENDERUSDT",
    "TAOUSDT",
    "HBARUSDT",
    "ICPUSDT",
    "IMXUSDT",
    "STXUSDT",
    "ALGOUSDT",
    "ETCUSDT",
    "XLMUSDT",
    "VETUSDT",
    "GRTUSDT",
    "SANDUSDT",
    "MANAUSDT",
    "AXSUSDT",
    "CRVUSDT",
]


def _is_crypto_usdt_symbol(sym: str) -> bool:
    s = (sym or "").upper()
    if not s.endswith("USDT") or "_" in s:
        return False
    base = s[: -len("USDT")]
    if not base or not base.isalnum():
        return False
    if base in _NON_CRYPTO_BASES or base in _STABLE_BASES:
        return False
    # Binance stock tokens often append B to an equity ticker (NVDAB, MSTRB…)
    if base.endswith("B") and len(base) > 2 and base[:-1] in _NON_CRYPTO_BASES:
        return False
    # Leveraged tokens often end with UP/DOWN/BULL/BEAR
    for suffix in ("UP", "DOWN", "BULL", "BEAR"):
        if base.endswith(suffix) and len(base) > len(suffix):
            return False
    return True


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
        headers = {"User-Agent": "ai-futures-pro/0.9.3"}
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, headers=headers)
        self._spot = httpx.Client(base_url=self.spot_base_url, timeout=timeout, headers=headers)
        self._vision = httpx.Client(
            base_url="https://data-api.binance.vision", timeout=timeout, headers=headers
        )
        self._fapi_ban_until = 0.0
        self.last_klines_source: str | None = None
        self.last_universe_source: str | None = None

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
        self._vision.close()

    def _mark_fapi_ban(self, response: httpx.Response | None = None) -> None:
        until = time.time() + 60.0
        if response is not None:
            try:
                msg = (response.json() or {}).get("msg") or ""
                # "... banned until 1796858968159"
                if "banned until" in msg:
                    tail = msg.split("banned until", 1)[1].strip().split()[0]
                    ms = int("".join(ch for ch in tail if ch.isdigit()) or "0")
                    if ms > 1_000_000_000_000:
                        until = max(until, ms / 1000.0)
            except Exception:  # noqa: BLE001
                pass
        self._fapi_ban_until = max(float(self._fapi_ban_until or 0), until)

    def _fapi_banned(self) -> bool:
        return time.time() < float(self._fapi_ban_until or 0)

    def _spot_klines(
        self, symbol: str, interval: str, limit: int, *, client: httpx.Client, source: str
    ) -> list[list[Any]]:
        r = client.get(
            "/api/v3/klines",
            params={"symbol": symbol, "interval": interval, "limit": limit},
        )
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list) and data:
            self.last_klines_source = source
            return data
        return []

    def exchange_info(self) -> dict[str, Any]:
        if self._fapi_banned():
            return {}
        try:
            data = self._get("/fapi/v1/exchangeInfo", retries=1)
            return data if isinstance(data, dict) else {}
        except Exception as exc:  # noqa: BLE001
            if "418" in str(exc) or "429" in str(exc):
                self._mark_fapi_ban()
            return {}

    def ticker_24hr(self) -> list[dict[str, Any]]:
        if not self._fapi_banned():
            try:
                r = self._client.get("/fapi/v1/ticker/24hr")
                if r.status_code in {418, 429, 451}:
                    self._mark_fapi_ban(r)
                else:
                    r.raise_for_status()
                    data = r.json()
                    if isinstance(data, list) and data:
                        return data
            except Exception:  # noqa: BLE001
                pass
        # Spot / vision ticker while futures REST banned or geo-blocked
        for client in (self._spot, self._vision):
            try:
                r = client.get("/api/v3/ticker/24hr")
                if r.status_code in {418, 429, 451}:
                    continue
                r.raise_for_status()
                data = r.json()
                if isinstance(data, list) and data:
                    return data
            except Exception:  # noqa: BLE001
                continue
        return []

    def klines(self, symbol: str, interval: str = "15m", limit: int = 120) -> list[list[Any]]:
        """Futures klines with spot/data-api fallback when fapi IP-banned (418)."""
        self.last_klines_source = None
        params = {"symbol": symbol, "interval": interval, "limit": limit}
        if not self._fapi_banned():
            try:
                r = self._client.get("/fapi/v1/klines", params=params)
                if r.status_code in {418, 429}:
                    self._mark_fapi_ban(r)
                else:
                    r.raise_for_status()
                    data = r.json()
                    if isinstance(data, list) and data:
                        self.last_klines_source = "fapi"
                        return data
            except Exception:  # noqa: BLE001
                pass
        # Free fallbacks — keep Analysis candles alive while futures REST is banned
        for client, source in (
            (self._spot, "spot_api"),
            (self._vision, "data_api_binance_vision"),
        ):
            try:
                rows = self._spot_klines(symbol, interval, limit, client=client, source=source)
                if rows:
                    return rows
            except Exception:  # noqa: BLE001
                continue
        return []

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

    def spot_agg_trades(self, symbol: str, limit: int = 1000) -> list[dict[str, Any]]:
        """Free spot aggregate trades — trade-frequency / breakout tape confirm."""
        try:
            r = self._spot.get(
                "/api/v3/aggTrades",
                params={"symbol": symbol, "limit": max(1, min(1000, int(limit)))},
            )
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else []
        except Exception:  # noqa: BLE001
            # Vision mirror when api.binance.com is blocked
            try:
                r = self._vision.get(
                    "/api/v3/aggTrades",
                    params={"symbol": symbol, "limit": max(1, min(1000, int(limit)))},
                )
                r.raise_for_status()
                data = r.json()
                return data if isinstance(data, list) else []
            except Exception:  # noqa: BLE001
                return []

    def spot_price(self, symbol: str) -> dict[str, Any]:
        r = self._spot.get("/api/v3/ticker/price", params={"symbol": symbol})
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def top_usdt_perp_by_quote_volume(
        self, n: int = 40, min_quote: float = 1_000_000.0
    ) -> list[dict[str, Any]]:
        """Top-N crypto USDT pairs by quote volume (futures preferred, spot fallback)."""
        self.last_universe_source = None
        try:
            tickers = self.ticker_24hr()
        except Exception:  # noqa: BLE001
            tickers = []
        tradable: set[str] | None = None
        info = self.exchange_info()
        if info:
            tradable = {
                s["symbol"]
                for s in info.get("symbols", [])
                if s.get("contractType") == "PERPETUAL"
                and s.get("quoteAsset") == "USDT"
                and s.get("status") == "TRADING"
            }
            if not tradable:
                tradable = None
            else:
                self.last_universe_source = "fapi_perp"
        rows = []
        for t in tickers:
            sym = str(t.get("symbol") or "")
            # Always drop equity/commodity/stable noise — even when exchangeInfo is up
            if not _is_crypto_usdt_symbol(sym):
                continue
            if tradable is not None and sym not in tradable:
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
        if rows:
            if self.last_universe_source is None:
                self.last_universe_source = "spot_crypto_usdt"
            return rows[:n]
        # Absolute fallback — known crypto USDT set (volume unknown)
        self.last_universe_source = "fallback_top_crypto"
        out = []
        for sym in FALLBACK_TOP_CRYPTO_USDT[:n]:
            out.append(
                {
                    "symbol": sym,
                    "last": 0.0,
                    "quote_volume": float(n - len(out)) * 1_000_000.0,
                    "change_pct": 0.0,
                }
            )
        return out
