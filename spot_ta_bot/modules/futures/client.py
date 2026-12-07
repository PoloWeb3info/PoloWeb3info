"""Signed Binance USDT-M Futures REST helpers (same API key vault as spot)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from spot_ta_bot.modules import exchange_credentials as creds
from spot_ta_bot.modules.futures.config import FuturesConfig, load_futures_config


FAPI_BASE = (os.getenv("BINANCE_FAPI_BASE") or "https://fapi.binance.com").rstrip("/")


def _signed_request(method: str, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    plain = creds._get_plain_credentials()  # noqa: SLF001 — shared vault
    if not plain:
        raise RuntimeError("credentials_missing")
    api_key, api_secret = plain
    q = dict(params or {})
    q["timestamp"] = int(time.time() * 1000)
    q.setdefault("recvWindow", 5000)
    query = urllib.parse.urlencode(q, doseq=True)
    sig = hmac.new(api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
    url = f"{FAPI_BASE}{path}?{query}&signature={sig}"
    req = urllib.request.Request(
        url,
        data=b"" if method.upper() == "POST" else None,
        headers={"X-MBX-APIKEY": api_key, "User-Agent": "futures-ta-bot/0.1"},
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"fapi_http_{exc.code}:{body[:400]}") from exc


def futures_balance_usdt() -> float:
    data = _signed_request("GET", "/fapi/v2/balance")
    if isinstance(data, list):
        for row in data:
            if str(row.get("asset") or "") == "USDT":
                return float(row.get("availableBalance") or row.get("balance") or 0)
    return 0.0


def set_leverage(symbol: str, leverage: int) -> dict[str, Any]:
    return _signed_request(
        "POST",
        "/fapi/v1/leverage",
        {"symbol": symbol.replace("/", "").upper(), "leverage": int(leverage)},
    )


def set_margin_type(symbol: str, margin_type: str = "CROSSED") -> dict[str, Any]:
    try:
        return _signed_request(
            "POST",
            "/fapi/v1/marginType",
            {"symbol": symbol.replace("/", "").upper(), "marginType": margin_type},
        )
    except RuntimeError as exc:
        # -4046 already set
        if "4046" in str(exc) or "No need to change" in str(exc):
            return {"ok": True, "note": "margin_type_unchanged"}
        raise


def place_market_order(
    *,
    symbol: str,
    side: str,
    quantity: float,
    reduce_only: bool = False,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "symbol": symbol.replace("/", "").upper(),
        "side": side.upper(),  # BUY / SELL
        "type": "MARKET",
        "quantity": quantity,
    }
    if reduce_only:
        params["reduceOnly"] = "true"
    return _signed_request("POST", "/fapi/v1/order", params)


def place_algo_conditional(
    *,
    symbol: str,
    side: str,
    order_type: str,
    trigger_price: float,
    quantity: float,
    working_type: str = "MARK_PRICE",
    close_position: bool = False,
) -> dict[str, Any]:
    """Place conditional SL/TP via Algo Order API (required after Binance -4120).

    ``STOP_MARKET`` / ``TAKE_PROFIT_MARKET`` must use ``POST /fapi/v1/algoOrder``
    with ``algoType=CONDITIONAL`` and ``triggerPrice`` (not ``/fapi/v1/order``).
    """
    params: dict[str, Any] = {
        "algoType": "CONDITIONAL",
        "symbol": symbol.replace("/", "").upper(),
        "side": side.upper(),
        "type": str(order_type).upper(),
        "triggerPrice": trigger_price,
        "workingType": working_type,
    }
    if close_position:
        # Close-all: do not send quantity / reduceOnly together with closePosition.
        params["closePosition"] = "true"
    else:
        params["quantity"] = quantity
        params["reduceOnly"] = "true"
    return _signed_request("POST", "/fapi/v1/algoOrder", params)


def place_stop_market(
    *,
    symbol: str,
    side: str,
    stop_price: float,
    quantity: float,
    working_type: str = "MARK_PRICE",
) -> dict[str, Any]:
    return place_algo_conditional(
        symbol=symbol,
        side=side,
        order_type="STOP_MARKET",
        trigger_price=stop_price,
        quantity=quantity,
        working_type=working_type,
        close_position=False,
    )


def place_take_profit_market(
    *,
    symbol: str,
    side: str,
    stop_price: float,
    quantity: float,
    working_type: str = "MARK_PRICE",
) -> dict[str, Any]:
    return place_algo_conditional(
        symbol=symbol,
        side=side,
        order_type="TAKE_PROFIT_MARKET",
        trigger_price=stop_price,
        quantity=quantity,
        working_type=working_type,
        close_position=False,
    )


def prepare_symbol(symbol: str, cfg: FuturesConfig | None = None) -> dict[str, Any]:
    cfg = cfg or load_futures_config()
    sym = symbol.replace("/", "").upper()
    lev = set_leverage(sym, int(cfg.default_leverage))
    margin = set_margin_type(sym, cfg.margin_type)
    return {"symbol": sym, "leverage": lev, "margin": margin}
