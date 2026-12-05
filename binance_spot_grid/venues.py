"""Multi-venue public mids for consensus lead (research-backed).

Hedonist Research: ms-scale cross-exchange lead is NOT tradeable on public API
(100–400ms RTT). HSE/CFA practice: use multi-venue agreement for quote/inventory
skew and adverse-selection filters — smaller edge, higher reliability.

We poll Bybit + MEXC + OKX + Coinbase (when listed) and require ≥N venues to
agree before momentum IOC fires.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .market_data import (
    _http_get_json,
    ccxt_to_binance,
    fetch_bybit_mid,
)

logger = logging.getLogger(__name__)


def fetch_mexc_mid(symbol: str, *, timeout: float = 4.0) -> dict[str, Any]:
    sym = ccxt_to_binance(symbol)
    data = _http_get_json(
        f"https://api.mexc.com/api/v3/ticker/bookTicker?symbol={sym}",
        timeout=timeout,
    )
    bid = float(data.get("bidPrice") or 0)
    ask = float(data.get("askPrice") or 0)
    if bid <= 0 or ask <= 0:
        raise RuntimeError(f"mexc book empty: {data}")
    return {"source": "mexc", "mid": 0.5 * (bid + ask), "bid": bid, "ask": ask}


def fetch_okx_mid(symbol: str, *, timeout: float = 4.0) -> dict[str, Any]:
    base = symbol.strip().upper().replace("/", "-").replace("_", "-")
    if "-" not in base:
        # XPLUSDT → XPL-USDT
        binance = ccxt_to_binance(symbol)
        if binance.endswith("USDT"):
            base = f"{binance[:-4]}-USDT"
        else:
            base = binance
    data = _http_get_json(
        f"https://www.okx.com/api/v5/market/ticker?instId={base}",
        timeout=timeout,
    )
    if str(data.get("code")) != "0":
        raise RuntimeError(f"okx ticker: {data}")
    rows = data.get("data") or []
    if not rows:
        raise RuntimeError("okx empty")
    row = rows[0]
    bid = float(row.get("bidPx") or 0)
    ask = float(row.get("askPx") or 0)
    last = float(row.get("last") or 0)
    mid = 0.5 * (bid + ask) if bid > 0 and ask > 0 else last
    if mid <= 0:
        raise RuntimeError("okx mid missing")
    return {"source": "okx", "mid": mid, "bid": bid or None, "ask": ask or None}


def fetch_coinbase_mid(symbol: str, *, timeout: float = 4.0) -> dict[str, Any]:
    """Coinbase often lists alts as *-USD (stable ≈ USDT for signal)."""
    raw = symbol.strip().upper().replace("/", "-")
    if raw.endswith("USDT"):
        product = raw[:-4] + "USD" if "-" not in raw else raw.replace("USDT", "USD")
    elif "-" in raw:
        product = raw.replace("USDT", "USD")
    else:
        binance = ccxt_to_binance(symbol)
        product = (binance[:-4] + "-USD") if binance.endswith("USDT") else f"{binance}-USD"
    # normalize XPLUSD → XPL-USD
    if "-" not in product and product.endswith("USD"):
        product = product[:-3] + "-USD"
    last_err: Exception | None = None
    for prod in (product, product.replace("-USDT", "-USD")):
        try:
            data = _http_get_json(
                f"https://api.exchange.coinbase.com/products/{prod}/ticker",
                timeout=timeout,
            )
            if data.get("message"):
                last_err = RuntimeError(str(data.get("message")))
                continue
            bid = float(data.get("bid") or 0)
            ask = float(data.get("ask") or 0)
            last = float(data.get("price") or 0)
            mid = 0.5 * (bid + ask) if bid > 0 and ask > 0 else last
            if mid <= 0:
                last_err = RuntimeError("coinbase mid missing")
                continue
            return {
                "source": "coinbase",
                "mid": mid,
                "bid": bid or None,
                "ask": ask or None,
                "product": prod,
            }
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(f"coinbase ticker failed: {last_err}")


def fetch_multi_venue_mids(symbol: str, *, timeout: float = 4.0) -> dict[str, float]:
    """Parallel public mids. Missing venues are omitted (not zero)."""
    fetchers = {
        "bybit": lambda: float(fetch_bybit_mid(symbol, timeout=timeout)["mid"]),
        "mexc": lambda: float(fetch_mexc_mid(symbol, timeout=timeout)["mid"]),
        "okx": lambda: float(fetch_okx_mid(symbol, timeout=timeout)["mid"]),
        "coinbase": lambda: float(fetch_coinbase_mid(symbol, timeout=timeout)["mid"]),
    }
    out: dict[str, float] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(fn): name for name, fn in fetchers.items()}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                mid = float(fut.result())
                if mid > 0:
                    out[name] = mid
            except Exception as exc:  # noqa: BLE001
                logger.debug("venue %s unavailable: %s", name, exc)
    return out
