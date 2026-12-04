"""Binance Alpha program token list (not the ALPHA/USDT spot ticker).

Source (public, no auth):
  GET https://www.binance.com/bapi/defi/v1/public/wallet-direct/buw/wallet/cex/alpha/all/token/list
Docs:
  https://developers.binance.com/en/docs/catalog/advanced-trading-alpha-trading/api/rest-api/market-data

Alpha venue trade symbols look like ALPHA_<id>USDT (e.g. ALPHA_175USDT).
This spot grid bot can paper-simulate Alpha tokens via price from this list;
live Alpha-venue trading is a separate API and is NOT wired into the bot yet.
Tokens with listingCex=true may also appear on regular spot under cexCoinName.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

_TOKEN_LIST_URLS = (
    "https://www.binance.com/bapi/defi/v1/public/wallet-direct/buw/wallet/cex/alpha/all/token/list",
)
_TICKER_URL = "https://www.binance.com/bapi/defi/v1/public/alpha-trade/ticker?symbol={symbol}"

_CACHE_TTL_SEC = 60 * 10  # 10 minutes
_cache: dict[str, Any] = {"fetched_at": 0.0, "tokens": []}


def _http_get_json(url: str, timeout: float = 25.0) -> Any:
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


def list_alpha_tokens(*, force: bool = False, include_offline: bool = False) -> list[dict[str, Any]]:
    """Return normalized Alpha-listed tokens for the control panel."""
    now = time.time()
    if (
        not force
        and _cache["tokens"]
        and now - float(_cache["fetched_at"]) < _CACHE_TTL_SEC
    ):
        tokens = list(_cache["tokens"])
    else:
        last_err: Exception | None = None
        payload = None
        for url in _TOKEN_LIST_URLS:
            try:
                payload = _http_get_json(url)
                break
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
                last_err = exc
        if payload is None:
            raise RuntimeError(f"Binance Alpha token list unavailable: {last_err}")
        if not payload.get("success") and str(payload.get("code")) != "000000":
            raise RuntimeError(f"Alpha token list error: {payload.get('code')} {payload.get('message')}")

        raw = payload.get("data") or []
        tokens = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            alpha_id = str(item.get("alphaId") or "").strip()
            sym = str(item.get("symbol") or "").strip()
            if not alpha_id or not sym:
                continue
            # Numeric id from ALPHA_175
            num = alpha_id.replace("ALPHA_", "")
            display = sym.upper()
            try:
                price = float(item.get("price") or 0)
            except (TypeError, ValueError):
                price = 0.0
            tokens.append(
                {
                    "symbol": f"{display}/USDT",
                    "base": display,
                    "quote": "USDT",
                    "name": str(item.get("name") or display),
                    "alpha_id": alpha_id,
                    "alpha_trade_symbol": f"{alpha_id}USDT",
                    "binance": f"{alpha_id}USDT",
                    "chain": str(item.get("chainName") or ""),
                    "price": price,
                    "percent_change_24h": item.get("percentChange24h"),
                    "volume_24h": item.get("volume24h"),
                    "listing_cex": bool(item.get("listingCex")),
                    "cex_coin_name": str(item.get("cexCoinName") or "").strip().upper(),
                    "offline": bool(item.get("offline")),
                    "offsell": bool(item.get("offsell")),
                    "listing_time": item.get("listingTime"),
                    "tradable_alpha": not bool(item.get("offline")) and not bool(item.get("offsell")),
                    "source": "binance_alpha",
                    "status": "ALPHA",
                    "tradable": False,  # not regular spot TRADING unless graduated
                }
            )
        tokens.sort(
            key=lambda t: (
                t["offline"],
                -(float(t["volume_24h"]) if str(t.get("volume_24h") or "").replace(".", "", 1).isdigit() else 0),
                t["symbol"],
            )
        )
        # volume sort: many are strings — safer secondary by listing_time
        tokens.sort(key=lambda t: (t["offline"], -(int(t.get("listing_time") or 0)), t["symbol"]))
        _cache["tokens"] = tokens
        _cache["fetched_at"] = now
        tokens = list(tokens)

    if not include_offline:
        tokens = [t for t in tokens if not t.get("offline")]
    return tokens


def find_alpha_token(query: str) -> dict[str, Any] | None:
    raw = query.strip().upper()
    # Keep ALPHA_175 intact (do not turn into ALPHA/175)
    q = raw.replace("-", "/")
    tokens = list_alpha_tokens(include_offline=True)

    # ALPHA_175 / ALPHA_175USDT forms
    if "ALPHA_" in q.replace("/", "_"):
        compact = q.replace("/", "_")
        bare = compact.replace("USDT", "").replace("USDC", "")
        if not bare.startswith("ALPHA_"):
            bare = f"ALPHA_{bare}" if bare.isdigit() else bare
        for t in tokens:
            if t["alpha_id"] == bare or t["alpha_trade_symbol"] == compact.replace("/", ""):
                return t

    if "/" in q and not q.startswith("ALPHA_"):
        base = q.split("/", 1)[0]
    else:
        base = q.replace("USDT", "").replace("USDC", "")
        if base.startswith("ALPHA_"):
            base = ""  # already handled
    if base:
        for t in tokens:
            if t["base"] == base or t["symbol"] == f"{base}/USDT":
                return t
            if t.get("cex_coin_name") == base:
                return t
    return None


def fetch_alpha_ticker_price(alpha_trade_symbol: str) -> float:
    """Price from Alpha venue ticker; falls back to token-list price."""
    url = _TICKER_URL.format(symbol=alpha_trade_symbol)
    try:
        data = _http_get_json(url)
        # Response shapes vary; try common fields
        if isinstance(data, dict):
            inner = data.get("data") if isinstance(data.get("data"), dict) else data
            for key in ("lastPrice", "price", "c", "close"):
                if inner and inner.get(key) not in (None, ""):
                    return float(inner[key])
            # list of tickers
            if isinstance(data.get("data"), list) and data["data"]:
                row = data["data"][0]
                for key in ("lastPrice", "price", "c"):
                    if row.get(key) not in (None, ""):
                        return float(row[key])
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, TypeError, ValueError):
        pass
    # Fallback: token list cached price
    for t in list_alpha_tokens(include_offline=True):
        if t["alpha_trade_symbol"] == alpha_trade_symbol or t["alpha_id"] in alpha_trade_symbol:
            if t["price"] > 0:
                return float(t["price"])
    raise RuntimeError(f"Alpha ticker unavailable for {alpha_trade_symbol}")
