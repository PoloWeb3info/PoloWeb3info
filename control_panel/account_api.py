"""Signed Binance spot account helpers: balances + myTrades (never logs secrets)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_ACCOUNT_URLS = (
    "https://api.binance.com/api/v3/account",
    "https://api1.binance.com/api/v3/account",
)
_MY_TRADES_URLS = (
    "https://api.binance.com/api/v3/myTrades",
    "https://api1.binance.com/api/v3/myTrades",
)
_OPEN_ORDERS_URLS = (
    "https://api.binance.com/api/v3/openOrders",
    "https://api1.binance.com/api/v3/openOrders",
)


def _sign(secret: str, query: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        query.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _signed_get(urls: tuple[str, ...], api_key: str, api_secret: str, params: dict[str, Any]) -> Any:
    key = (api_key or "").strip()
    secret = (api_secret or "").strip()
    if not key or not secret:
        raise ValueError("API key and secret required")
    params = {**params, "timestamp": int(time.time() * 1000), "recvWindow": 5000}
    query = urllib.parse.urlencode(params)
    signature = _sign(secret, query)
    full_query = f"{query}&signature={signature}"
    errors: list[str] = []
    for base in urls:
        url = f"{base}?{full_query}"
        req = urllib.request.Request(
            url,
            headers={
                "X-MBX-APIKEY": key,
                "User-Agent": "trading-bot-control-panel/0.1",
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            errors.append(f"{base}: {type(exc).__name__}")
    raise RuntimeError("Binance signed request failed: " + "; ".join(errors))


def fetch_spot_balances(api_key: str, api_secret: str) -> dict[str, float]:
    data = _signed_get(_ACCOUNT_URLS, api_key, api_secret, {})
    out: dict[str, float] = {}
    for bal in data.get("balances") or []:
        asset = str(bal.get("asset") or "")
        try:
            free = float(bal.get("free") or 0)
        except (TypeError, ValueError):
            continue
        if asset and free > 0:
            out[asset] = free
    return out


def available_for_symbol(balances: dict[str, float], symbol: str) -> dict[str, Any]:
    from .markets import normalize_ccxt_symbol

    sym = normalize_ccxt_symbol(symbol)
    base, quote = sym.split("/", 1)
    return {
        "symbol": sym,
        "base_asset": base,
        "quote_asset": quote,
        "base_free": float(balances.get(base, 0.0)),
        "quote_free": float(balances.get(quote, 0.0)),
        "all_nonzero": dict(sorted(balances.items())),
    }


def fetch_open_orders(
    api_key: str,
    api_secret: str,
    symbol: str,
) -> list[dict[str, Any]]:
    """Live open orders for a spot symbol (newest first)."""
    from .markets import ccxt_to_binance, normalize_ccxt_symbol

    sym = normalize_ccxt_symbol(symbol)
    binance = ccxt_to_binance(sym)
    raw = _signed_get(
        _OPEN_ORDERS_URLS,
        api_key,
        api_secret,
        {"symbol": binance},
    )
    if not isinstance(raw, list):
        raise RuntimeError("unexpected openOrders response")
    out: list[dict[str, Any]] = []
    for row in raw:
        try:
            price = float(row.get("price") or 0)
            amount = float(row.get("origQty") or 0)
            filled = float(row.get("executedQty") or 0)
        except (TypeError, ValueError):
            continue
        out.append(
            {
                "id": str(row.get("orderId") or ""),
                "client_order_id": str(row.get("clientOrderId") or ""),
                "symbol": sym,
                "side": str(row.get("side") or "").lower(),
                "type": str(row.get("type") or "").lower(),
                "price": price,
                "amount": amount,
                "filled": filled,
                "remaining": max(amount - filled, 0.0),
                "notional": price * amount,
                "status": str(row.get("status") or ""),
                "ts": float(row.get("time") or row.get("updateTime") or 0) / 1000.0,
                "source": "binance",
            }
        )
    out.sort(key=lambda o: o.get("ts") or 0, reverse=True)
    return out


def fetch_my_trades(
    api_key: str,
    api_secret: str,
    symbol: str,
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    from .markets import ccxt_to_binance, normalize_ccxt_symbol

    sym = normalize_ccxt_symbol(symbol)
    binance = ccxt_to_binance(sym)
    lim = max(1, min(int(limit), 1000))
    raw = _signed_get(
        _MY_TRADES_URLS,
        api_key,
        api_secret,
        {"symbol": binance, "limit": lim},
    )
    if not isinstance(raw, list):
        raise RuntimeError("unexpected myTrades response")
    out: list[dict[str, Any]] = []
    for row in raw:
        try:
            price = float(row.get("price") or 0)
            qty = float(row.get("qty") or 0)
            quote_qty = float(row.get("quoteQty") or price * qty)
            fee = float(row.get("commission") or 0)
        except (TypeError, ValueError):
            continue
        is_buyer = bool(row.get("isBuyer"))
        out.append(
            {
                "id": str(row.get("id") or row.get("orderId") or ""),
                "ts": float(row.get("time") or 0) / 1000.0,
                "symbol": sym,
                "side": "buy" if is_buyer else "sell",
                "price": price,
                "amount": qty,
                "notional": quote_qty,
                "fee": fee,
                "fee_asset": str(row.get("commissionAsset") or "USDT"),
                "source": "binance",
                "strategy": "exchange",
                "simulated": False,
                "order_id": str(row.get("orderId") or ""),
                "is_maker": bool(row.get("isMaker")),
            }
        )
    # newest first
    out.sort(key=lambda t: t.get("ts") or 0, reverse=True)
    return out
