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
_SPOT_TRADES = (
    "https://data-api.binance.vision/api/v3/trades?symbol={symbol}&limit={limit}",
    "https://api.binance.com/api/v3/trades?symbol={symbol}&limit={limit}",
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


def fetch_recent_trades(symbol: str, *, limit: int = 80) -> list[dict[str, Any]]:
    """Public recent trades (tape). isBuyerMaker=False → aggressive buy."""
    binance = ccxt_to_binance(symbol)
    last_err: Exception | None = None
    data = None
    for tmpl in _SPOT_TRADES:
        try:
            data = _http_get_json(tmpl.format(symbol=binance, limit=limit))
            break
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc
    if data is None:
        raise RuntimeError(f"spot trades failed: {last_err}")
    out: list[dict[str, Any]] = []
    for row in data or []:
        try:
            qty = float(row.get("qty") or 0)
            px = float(row.get("price") or 0)
            if qty <= 0 or px <= 0:
                continue
            buyer_maker = bool(row.get("isBuyerMaker"))
            out.append(
                {
                    "price": px,
                    "qty": qty,
                    "notional": px * qty,
                    # aggressor buy if seller was maker
                    "aggressor": "sell" if buyer_maker else "buy",
                    "ts": float(row.get("time") or 0) / 1000.0,
                    "id": row.get("id"),
                }
            )
        except (TypeError, ValueError):
            continue
    return out


def summarize_trade_flow(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """CVD-style aggressor imbalance + large-print flag from recent tape."""
    buy_n = sell_n = 0.0
    sizes: list[float] = []
    for t in trades:
        n = float(t.get("notional") or 0)
        sizes.append(n)
        if t.get("aggressor") == "buy":
            buy_n += n
        else:
            sell_n += n
    total = buy_n + sell_n
    flow = 0.0 if total <= 0 else max(-1.0, min(1.0, (buy_n - sell_n) / total))
    median = 0.0
    if sizes:
        s = sorted(sizes)
        median = s[len(s) // 2]
    large = [t for t in trades if float(t.get("notional") or 0) >= max(median * 4, 50.0)]
    large_buy = sum(float(t["notional"]) for t in large if t.get("aggressor") == "buy")
    large_sell = sum(float(t["notional"]) for t in large if t.get("aggressor") == "sell")
    large_flow = 0.0
    lt = large_buy + large_sell
    if lt > 0:
        large_flow = max(-1.0, min(1.0, (large_buy - large_sell) / lt))
    return {
        "flow": flow,
        "buy_notional": buy_n,
        "sell_notional": sell_n,
        "trade_count": len(trades),
        "large_count": len(large),
        "large_flow": large_flow,
        "median_notional": median,
    }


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


_BYBIT_TICKER = (
    "https://api.bybit.com/v5/market/tickers?category=spot&symbol={symbol}",
    "https://api.bybit.com/v5/market/tickers?category=linear&symbol={symbol}",
)


def fetch_bybit_mid(symbol: str, *, timeout: float = 4.0) -> dict[str, Any]:
    """Public Bybit mid for cross-exchange lead (no Bybit keys needed).

    Prefers spot ticker; falls back to linear perp if spot missing.
    """
    bybit_sym = ccxt_to_binance(symbol)
    last_err: Exception | None = None
    for tmpl in _BYBIT_TICKER:
        try:
            data = _http_get_json(tmpl.format(symbol=bybit_sym), timeout=timeout)
            # retCode 0 is success — do not use `or 1` (0 is falsy in Python)
            rc = data.get("retCode")
            if rc is None or int(rc) != 0:
                last_err = RuntimeError(str(data.get("retMsg") or data))
                continue
            rows = (data.get("result") or {}).get("list") or []
            if not rows:
                last_err = RuntimeError("empty bybit ticker list")
                continue
            row = rows[0]
            bid = float(row.get("bid1Price") or 0)
            ask = float(row.get("ask1Price") or 0)
            last = float(row.get("lastPrice") or 0)
            mid = 0.0
            if bid > 0 and ask > 0:
                mid = 0.5 * (bid + ask)
            elif last > 0:
                mid = last
            if mid <= 0:
                last_err = RuntimeError("bybit mid missing")
                continue
            cat = "spot" if "category=spot" in tmpl else "linear"
            return {
                "source": f"bybit_{cat}",
                "symbol": symbol,
                "bybit_symbol": bybit_sym,
                "bid": bid or None,
                "ask": ask or None,
                "last": last or None,
                "mid": mid,
            }
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, TypeError, ValueError) as exc:
            last_err = exc
    raise RuntimeError(f"bybit ticker failed: {last_err}")
