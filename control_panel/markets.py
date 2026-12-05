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

# Include halted/break markets so paper sim can still target e.g. ALPHA/USDT
_INCLUDE_STATUSES = frozenset({"TRADING", "BREAK", "HALT", "END_OF_DAY", "AUCTION_MATCH"})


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


def _spot_permission_ok(item: dict[str, Any]) -> bool:
    if item.get("isSpotTradingAllowed") is False:
        return False
    perms = item.get("permissions")
    if isinstance(perms, list) and perms and "SPOT" not in perms:
        # Some symbols only list permissionSets
        sets = item.get("permissionSets")
        if isinstance(sets, list) and sets:
            flat = {p for group in sets if isinstance(group, list) for p in group}
            if flat and "SPOT" not in flat:
                return False
        elif "SPOT" not in perms:
            return False
    return True


def list_spot_pairs(*, force: bool = False, trading_only: bool = False) -> list[dict[str, Any]]:
    """Return spot pairs (CCXT symbol + metadata). Includes BREAK/HALT unless trading_only."""
    now = time.time()
    if (
        not force
        and _pairs_cache["pairs"]
        and now - float(_pairs_cache["fetched_at"]) < _CACHE_TTL_SEC
    ):
        pairs = list(_pairs_cache["pairs"])
    else:
        data = _first_ok(_EXCHANGE_INFO_URLS)
        symbols = data.get("symbols") or []
        pairs = []
        for item in symbols:
            status = str(item.get("status") or "")
            if status not in _INCLUDE_STATUSES:
                continue
            if not _spot_permission_ok(item):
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
                    "status": status,
                    "tradable": status == "TRADING",
                }
            )
        pairs.sort(
            key=lambda p: (
                not p["tradable"],
                p["quote"] != "USDT",
                p["symbol"],
            )
        )
        _pairs_cache["pairs"] = pairs
        _pairs_cache["fetched_at"] = now
        pairs = list(pairs)

    if trading_only:
        return [p for p in pairs if p.get("tradable")]
    return pairs


def find_pair(ccxt_symbol: str) -> dict[str, Any] | None:
    target = normalize_ccxt_symbol(ccxt_symbol)
    for p in list_spot_pairs():
        if p["symbol"] == target:
            return p
    return None


def pair_exists(ccxt_symbol: str, *, require_trading: bool = False) -> bool:
    p = find_pair(ccxt_symbol)
    if not p:
        # Fallback: ticker still works for some BREAK symbols (e.g. ALPHA/USDT)
        try:
            fetch_last_price(ccxt_symbol)
            return not require_trading
        except (ValueError, RuntimeError):
            return False
    if require_trading:
        return bool(p.get("tradable"))
    return True


def fetch_last_price(ccxt_symbol: str) -> float:
    binance = ccxt_to_binance(normalize_ccxt_symbol(ccxt_symbol))
    urls = [u.format(symbol=binance) for u in _TICKER_URLS]
    data = _first_ok(urls)
    return float(data["price"])


def suggest_grid(price: float, pct: float = 0.02) -> tuple[float, float]:
    """±pct band around mid (default 2% — tight enough for live fills)."""
    if price <= 0:
        raise ValueError("price must be positive")
    lower = price * (1.0 - pct)
    upper = price * (1.0 + pct)
    if price >= 1000:
        return round(lower, 0), round(upper, 0)
    if price >= 10:
        return round(lower, 2), round(upper, 2)
    if price >= 0.1:
        return round(lower, 4), round(upper, 4)
    return round(lower, 8), round(upper, 8)
