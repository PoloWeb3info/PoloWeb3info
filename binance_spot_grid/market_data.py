"""Public market data helpers used by the bot (order book / ticker)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

_SPOT_DEPTH = (
    "https://data-api.binance.vision/api/v3/depth?symbol={symbol}&limit={limit}",
    "https://api.binance.com/api/v3/depth?symbol={symbol}&limit={limit}",
)
_ALPHA_DEPTH = (
    "https://www.binance.com/bapi/defi/v1/public/alpha-trade/fullDepth"
    "?symbol={symbol}&limit={limit}"
)
_ALPHA_TOKEN_LIST = (
    "https://www.binance.com/bapi/defi/v1/public/wallet-direct/buw/wallet/cex/alpha/all/token/list"
)


def _http_get_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "binance-spot-grid/0.1", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ccxt_to_binance(symbol: str) -> str:
    return symbol.strip().upper().replace("/", "").replace("-", "")


def _parse_book(bids_raw: list[Any], asks_raw: list[Any]) -> dict[str, Any]:
    bids = []
    for row in bids_raw or []:
        try:
            bids.append({"price": float(row[0]), "qty": float(row[1])})
        except (TypeError, ValueError, IndexError):
            continue
    asks = []
    for row in asks_raw or []:
        try:
            asks.append({"price": float(row[0]), "qty": float(row[1])})
        except (TypeError, ValueError, IndexError):
            continue
    bids.sort(key=lambda x: x["price"], reverse=True)
    asks.sort(key=lambda x: x["price"])
    best_bid = bids[0]["price"] if bids else None
    best_ask = asks[0]["price"] if asks else None
    mid = spread = spread_pct = None
    if best_bid and best_ask:
        mid = (best_bid + best_ask) / 2.0
        spread = best_ask - best_bid
        spread_pct = (spread / mid) * 100.0 if mid else None
    return {
        "bids": bids,
        "asks": asks,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid": mid,
        "spread": spread,
        "spread_pct": spread_pct,
    }


def fetch_spot_orderbook(symbol: str, *, limit: int = 20) -> dict[str, Any]:
    binance = ccxt_to_binance(symbol)
    last_err: Exception | None = None
    data = None
    for tmpl in _SPOT_DEPTH:
        try:
            data = _http_get_json(tmpl.format(symbol=binance, limit=limit))
            break
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc
    if data is None:
        raise RuntimeError(f"spot depth failed: {last_err}")
    book = _parse_book(data.get("bids") or [], data.get("asks") or [])
    book.update({"source": "spot", "symbol": symbol, "binance_symbol": binance})
    return book


def resolve_alpha_trade_symbol(display_symbol: str) -> str | None:
    """Map SHARE/USDT → ALPHA_1287USDT via public token list."""
    base = display_symbol.strip().upper().split("/")[0]
    if base.startswith("ALPHA_"):
        return f"{base}USDT" if not base.endswith("USDT") else base
    try:
        payload = _http_get_json(_ALPHA_TOKEN_LIST)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError):
        return None
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("symbol") or "").upper() == base:
            aid = str(item.get("alphaId") or "")
            if aid:
                return f"{aid}USDT"
    return None


def fetch_alpha_orderbook(trade_symbol: str, *, limit: int = 20) -> dict[str, Any]:
    payload = _http_get_json(_ALPHA_DEPTH.format(symbol=trade_symbol, limit=limit))
    if not payload.get("success") and str(payload.get("code")) != "000000":
        raise RuntimeError(f"alpha depth: {payload.get('code')} {payload.get('message')}")
    data = payload.get("data") or {}
    book = _parse_book(data.get("bids") or [], data.get("asks") or [])
    book.update({"source": "alpha", "symbol": trade_symbol, "alpha_trade_symbol": trade_symbol})
    return book


def fetch_orderbook_for_symbol(symbol: str, *, market_source: str = "spot", limit: int = 20) -> dict[str, Any]:
    src = (market_source or "spot").strip().lower()
    if src == "alpha":
        trade = resolve_alpha_trade_symbol(symbol)
        if not trade:
            raise RuntimeError(f"cannot resolve Alpha trade symbol for {symbol}")
        return fetch_alpha_orderbook(trade, limit=limit)
    return fetch_spot_orderbook(symbol, limit=limit)
