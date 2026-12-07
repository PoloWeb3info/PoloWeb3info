"""Binance Futures Copy Trading — Public Lead portfolio helpers.

Lead portfolio orders use the same fapi trade endpoints, but the API key
must be created under Futures → Copy Trading → My Lead → API (portfolio key).
Status / symbol whitelist live on sapi (api.binance.com).
"""

from __future__ import annotations

from typing import Any

from futures_ai_bot.market_data.binance_futures_public import normalize_fapi_symbol
from futures_ai_bot.market_data.http import build_url
from futures_ai_bot.market_data.signed_http import default_signed_call, now_ms, sign_query

SAPI_BASE = "https://api.binance.com"


def _sapi_call(
    method: str,
    path: str,
    *,
    api_key: str,
    api_secret: str,
    params: dict[str, Any] | None = None,
    recv_window: int = 5000,
    transport: Any | None = None,
) -> Any:
    payload = dict(params or {})
    payload.setdefault("timestamp", now_ms())
    payload.setdefault("recvWindow", int(recv_window))
    if transport is not None:
        return transport(method.upper(), path, payload)
    if not api_key or not api_secret:
        raise PermissionError("missing_binance_api_credentials")
    signed = sign_query(api_secret, payload)
    if method.upper() == "GET":
        url = build_url(SAPI_BASE, path) + "?" + signed
        return default_signed_call("GET", url, api_key=api_key, body=None)
    url = build_url(SAPI_BASE, path)
    return default_signed_call(
        method.upper(),
        url,
        api_key=api_key,
        body=signed.encode("utf-8"),
    )


def lead_trader_status(
    *,
    api_key: str,
    api_secret: str,
    transport: Any | None = None,
) -> dict[str, Any]:
    """GET /sapi/v1/copyTrading/futures/userStatus."""
    raw = _sapi_call(
        "GET",
        "/sapi/v1/copyTrading/futures/userStatus",
        api_key=api_key,
        api_secret=api_secret,
        transport=transport,
    )
    data = raw.get("data") if isinstance(raw, dict) else None
    is_lead = bool(isinstance(data, dict) and data.get("isLeadTrader"))
    return {
        "ok": bool(isinstance(raw, dict) and (raw.get("success") is True or raw.get("code") in {"000000", 0, "0"})),
        "is_lead_trader": is_lead,
        "raw": raw if isinstance(raw, dict) else {"payload": raw},
    }


def lead_symbol_whitelist(
    *,
    api_key: str,
    api_secret: str,
    transport: Any | None = None,
) -> list[str]:
    """GET /sapi/v1/copyTrading/futures/leadSymbol → normalized symbols."""
    raw = _sapi_call(
        "GET",
        "/sapi/v1/copyTrading/futures/leadSymbol",
        api_key=api_key,
        api_secret=api_secret,
        transport=transport,
    )
    data = raw.get("data") if isinstance(raw, dict) else None
    rows = data if isinstance(data, list) else []
    out: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        sym = normalize_fapi_symbol(str(row.get("symbol") or ""))
        if sym and sym not in out:
            out.append(sym)
    return out


def assert_public_lead_ready(
    *,
    api_key: str,
    api_secret: str,
    symbol: str | None = None,
    require_whitelist: bool = True,
    transport: Any | None = None,
) -> dict[str, Any]:
    """Raise PermissionError if not a lead trader / symbol not allowed."""
    status = lead_trader_status(api_key=api_key, api_secret=api_secret, transport=transport)
    if not status.get("is_lead_trader"):
        raise PermissionError(
            "not_public_lead_trader — save the Copy Trading Lead portfolio API key "
            "(Futures → Copy Trading → My Lead → API), not the regular Futures key"
        )
    info: dict[str, Any] = {"is_lead_trader": True, "symbol_ok": True, "whitelist_size": None}
    if symbol and require_whitelist:
        whitelist = lead_symbol_whitelist(
            api_key=api_key, api_secret=api_secret, transport=transport
        )
        info["whitelist_size"] = len(whitelist)
        sym = normalize_fapi_symbol(symbol)
        # Empty whitelist response = treat as unknown/allow with note (API may omit)
        if whitelist and sym not in whitelist:
            raise PermissionError(f"symbol_not_in_lead_whitelist:{sym}")
        info["symbol_ok"] = True
    return info
