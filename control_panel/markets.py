"""Fetch Binance spot pairs for the control-panel typeahead."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

# Prefer public data endpoint (works from restricted regions); fall back to main API.
_EXCHANGE_INFO_URLS = (
    "https://data-api.binance.vision/api/v3/exchangeInfo",
    "https://api.binance.com/api/v3/exchangeInfo",
)
_TICKER_URLS = (
    "https://data-api.binance.vision/api/v3/ticker/price?symbol={symbol}",
    "https://api.binance.com/api/v3/ticker/price?symbol={symbol}",
)

_CACHE_TTL_SEC = 60 * 30  # 30 minutes
_pairs_cache: dict[str, Any] = {"fetched_at": 0.0, "pairs": []}


def _http_get_json(url: str, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "trading-bot-control-panel/0.1", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _first_ok(urls: list[str] | tuple[str, ...]) -> Any:
    errors: list[str] = []
    for url in urls:
        try:
            return _http_get_json(url)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            errors.append(f"{url}: {exc}")
    raise RuntimeError("; ".join(errors) or "all Binance endpoints failed")


def binance_to_ccxt(symbol: str) -> str:
    """BTCUSDT -> BTC/USDT (spot)."""
    s = symbol.strip().upper().replace("-", "").replace("_", "").replace("/", "")
    # Common quote suffixes longest-first
    for quote in ("USDT", "USDC", "BUSD", "FDUSD", "TUSD", "BTC", "ETH", "BNB", "EUR", "TRY", "BRL"):
        if s.endswith(quote) and len(s) > len(quote):
            return f"{s[: -len(quote)]}/{quote}"
    if "/" in symbol:
        return symbol.strip().upper()
    raise ValueError(f"cannot parse Binance symbol: {symbol}")


def ccxt_to_binance(symbol: str) -> str:
    return symbol.strip().upper().replace("/", "").replace("-", "").replace("_", "")


def normalize_ccxt_symbol(symbol: str) -> str:
    raw = symbol.strip().upper().replace("-", "/").replace("_", "/")
    if "/" in raw:
        base, quote = raw.split("/", 1)
        if not base or not quote:
            raise ValueError("invalid symbol")
        return f"{base}/{quote}"
    return binance_to_ccxt(raw)


def list_spot_pairs(*, force: bool = False) -> list[dict[str, str]]:
    """Return sorted spot TRADING pairs as CCXT symbols + base/quote."""
    now = time.time()
    if (
        not force
        and _pairs_cache["pairs"]
        and now - float(_pairs_cache["fetched_at"]) < _CACHE_TTL_SEC
    ):
        return list(_pairs_cache["pairs"])

    data = _first_ok(_EXCHANGE_INFO_URLS)
    symbols = data.get("symbols") or []
    pairs: list[dict[str, str]] = []
    for item in symbols:
        if item.get("status") != "TRADING":
            continue
        if item.get("isSpotTradingAllowed") is False:
            continue
        # Spot-only: skip if permissions explicitly exclude SPOT
        perms = item.get("permissions")
        if isinstance(perms, list) and perms and "SPOT" not in perms:
            continue
        base = str(item.get("baseAsset") or "")
        quote = str(item.get("quoteAsset") or "")
        if not base or not quote:
            continue
        ccxt = f"{base}/{quote}"
        pairs.append(
            {
                "symbol": ccxt,
                "binance": str(item.get("symbol") or ccxt_to_binance(ccxt)),
                "base": base,
                "quote": quote,
            }
        )

    pairs.sort(key=lambda p: (p["quote"] != "USDT", p["symbol"]))
    _pairs_cache["pairs"] = pairs
    _pairs_cache["fetched_at"] = now
    return list(pairs)


def pair_exists(ccxt_symbol: str) -> bool:
    target = normalize_ccxt_symbol(ccxt_symbol)
    return any(p["symbol"] == target for p in list_spot_pairs())


def fetch_last_price(ccxt_symbol: str) -> float:
    binance = ccxt_to_binance(normalize_ccxt_symbol(ccxt_symbol))
    urls = [u.format(symbol=binance) for u in _TICKER_URLS]
    data = _first_ok(urls)
    return float(data["price"])


def suggest_grid(price: float, pct: float = 0.10) -> tuple[float, float]:
    """±pct band around mid, rounded sensibly."""
    if price <= 0:
        raise ValueError("price must be positive")
    lower = price * (1.0 - pct)
    upper = price * (1.0 + pct)
    # Round to keep knobs readable
    if price >= 1000:
        return round(lower, 0), round(upper, 0)
    if price >= 10:
        return round(lower, 2), round(upper, 2)
    if price >= 0.1:
        return round(lower, 4), round(upper, 4)
    return round(lower, 8), round(upper, 8)
