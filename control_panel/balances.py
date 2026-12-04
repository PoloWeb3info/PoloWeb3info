"""Fetch live Binance spot free balances (signed). Never logs secrets."""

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


def _sign(secret: str, query: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        query.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def fetch_spot_balances(api_key: str, api_secret: str) -> dict[str, float]:
    """Return {ASSET: free_balance} for spot wallet. Raises RuntimeError on failure."""
    key = (api_key or "").strip()
    secret = (api_secret or "").strip()
    if not key or not secret:
        raise ValueError("API key and secret required")

    params = {"timestamp": int(time.time() * 1000), "recvWindow": 5000}
    query = urllib.parse.urlencode(params)
    signature = _sign(secret, query)
    full_query = f"{query}&signature={signature}"

    errors: list[str] = []
    for base in _ACCOUNT_URLS:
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
                data = json.loads(resp.read().decode("utf-8"))
            break
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            # Do not include request URL with signature in long-lived logs via message reuse
            errors.append(f"{base.split('?')[0]}: {type(exc).__name__}")
            data = None
    else:
        raise RuntimeError("Binance account balance unavailable: " + "; ".join(errors))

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


def available_for_symbol(
    balances: dict[str, float],
    symbol: str,
) -> dict[str, Any]:
    """Summarize free base/quote for a CCXT symbol like BTC/USDT."""
    from .markets import normalize_ccxt_symbol

    sym = normalize_ccxt_symbol(symbol)
    base, quote = sym.split("/", 1)
    base_free = float(balances.get(base, 0.0))
    quote_free = float(balances.get(quote, 0.0))
    return {
        "symbol": sym,
        "base_asset": base,
        "quote_asset": quote,
        "base_free": base_free,
        "quote_free": quote_free,
    }
