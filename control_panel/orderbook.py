"""Live order book fetch for Spot and Binance Alpha.

Spot depth:
  https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=20
  (falls back to api.binance.com)

Alpha full depth:
  https://www.binance.com/bapi/defi/v1/public/alpha-trade/fullDepth?symbol=ALPHA_<id>USDT&limit=20
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from . import alpha_markets
from . import markets

_SPOT_DEPTH_URLS = (
    "https://data-api.binance.vision/api/v3/depth?symbol={symbol}&limit={limit}",
    "https://api.binance.com/api/v3/depth?symbol={symbol}&limit={limit}",
)
_ALPHA_DEPTH_URL = (
    "https://www.binance.com/bapi/defi/v1/public/alpha-trade/fullDepth"
    "?symbol={symbol}&limit={limit}"
)

_VALID_LIMITS = (5, 10, 20, 50, 100)


def _http_get_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "trading-bot-control-panel/0.1",
            "Accept": "application/json",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _clamp_limit(limit: int) -> int:
    lim = int(limit or 20)
    for v in _VALID_LIMITS:
        if lim <= v:
            return v
    return _VALID_LIMITS[-1]


def _levels(raw: list[Any], *, reverse: bool) -> list[dict[str, float]]:
    out: list[dict[str, float]] = []
    for row in raw or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        try:
            price = float(row[0])
            qty = float(row[1])
        except (TypeError, ValueError):
            continue
        if price <= 0 or qty < 0:
            continue
        out.append({"price": price, "qty": qty})
    out.sort(key=lambda x: x["price"], reverse=reverse)
    return out


def _spread_metrics(bids: list[dict[str, float]], asks: list[dict[str, float]]) -> dict[str, float | None]:
    best_bid = bids[0]["price"] if bids else None
    best_ask = asks[0]["price"] if asks else None
    if best_bid is None or best_ask is None or best_bid <= 0 or best_ask <= 0:
        return {
            "best_bid": best_bid,
            "best_ask": best_ask,
            "mid": None,
            "spread": None,
            "spread_pct": None,
        }
    mid = (best_bid + best_ask) / 2.0
    spread = best_ask - best_bid
    spread_pct = (spread / mid) * 100.0 if mid else None
    return {
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid": mid,
        "spread": spread,
        "spread_pct": spread_pct,
    }


def fetch_spot_orderbook(ccxt_symbol: str, *, limit: int = 20) -> dict[str, Any]:
    sym = markets.ccxt_to_binance(markets.normalize_ccxt_symbol(ccxt_symbol))
    lim = _clamp_limit(limit)
    errors: list[str] = []
    data = None
    for tmpl in _SPOT_DEPTH_URLS:
        url = tmpl.format(symbol=sym, limit=lim)
        try:
            data = _http_get_json(url)
            break
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            errors.append(f"{url}: {exc}")
    if data is None:
        raise RuntimeError("; ".join(errors) or "spot depth unavailable")
    bids = _levels(data.get("bids") or [], reverse=True)
    asks = _levels(data.get("asks") or [], reverse=False)
    metrics = _spread_metrics(bids, asks)
    return {
        "source": "spot",
        "symbol": markets.normalize_ccxt_symbol(ccxt_symbol),
        "binance_symbol": sym,
        "bids": bids[:lim],
        "asks": asks[:lim],
        "ts": time.time(),
        **metrics,
    }


def fetch_alpha_orderbook(query: str, *, limit: int = 20) -> dict[str, Any]:
    tok = alpha_markets.find_alpha_token(query)
    if not tok:
        raise ValueError(f"Unknown Alpha token: {query}")
    trade_sym = tok["alpha_trade_symbol"]
    lim = _clamp_limit(limit)
    url = _ALPHA_DEPTH_URL.format(symbol=trade_sym, limit=lim)
    payload = _http_get_json(url)
    if not payload.get("success") and str(payload.get("code")) != "000000":
        raise RuntimeError(f"Alpha depth error: {payload.get('code')} {payload.get('message')}")
    data = payload.get("data") or {}
    bids = _levels(data.get("bids") or [], reverse=True)
    asks = _levels(data.get("asks") or [], reverse=False)
    metrics = _spread_metrics(bids, asks)
    return {
        "source": "alpha",
        "symbol": tok["symbol"],
        "alpha_id": tok["alpha_id"],
        "alpha_trade_symbol": trade_sym,
        "name": tok.get("name"),
        "bids": bids[:lim],
        "asks": asks[:lim],
        "ts": time.time(),
        "last_update_id": data.get("lastUpdateId"),
        **metrics,
    }


def fetch_orderbook(
    symbol: str,
    *,
    source: str = "spot",
    limit: int = 20,
) -> dict[str, Any]:
    src = (source or "spot").strip().lower()
    if src == "alpha":
        return fetch_alpha_orderbook(symbol, limit=limit)
    return fetch_spot_orderbook(symbol, limit=limit)


def spread_within_limit(book: dict[str, Any], max_spread_pct: float) -> bool:
    sp = book.get("spread_pct")
    if sp is None:
        return False
    return float(sp) <= float(max_spread_pct)
