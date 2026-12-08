"""Strict Top-100 liquid Binance USDT-M perpetual universe.

Hard rule for this rebuild: symbols outside the ranked Top-N are rejected.
There is no soft "tradable perp outside Top 100" bypass (unlike prior PR #10).
"""

from __future__ import annotations

from typing import Any

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.market_data.binance_futures_public import (
    BinanceFuturesPublicClient,
    normalize_fapi_symbol,
)
from futures_ai_bot.universe.symbols import iter_tradable_perpetuals


def fetch_top100_usdtm_symbols(
    *,
    settings: FuturesSettings | None = None,
    client: BinanceFuturesPublicClient | None = None,
    size: int | None = None,
) -> list[dict[str, Any]]:
    """Return Top-N USDT-M perps by 24h quote volume (≥ min floor)."""
    settings = settings or load_settings()
    client = client or BinanceFuturesPublicClient()
    tradable = iter_tradable_perpetuals(client.exchange_info())

    floor = float(settings.min_quote_volume_24h)
    rows: list[dict[str, Any]] = []
    for t in client.ticker_24hr():
        sym = normalize_fapi_symbol(str(t.get("symbol") or ""))
        if sym not in tradable:
            continue
        try:
            qv = float(t.get("quoteVolume") or 0)
            chg = float(t.get("priceChangePercent") or 0)
            last = float(t.get("lastPrice") or 0)
        except (TypeError, ValueError):
            continue
        if qv <= 0:
            continue
        rows.append(
            {
                "symbol": sym,
                "symbol_display": f"{sym[:-4]}/USDT" if sym.endswith("USDT") else sym,
                "quote_volume_24h": qv,
                "change_24h_pct": chg,
                "last_price": last,
                "market_type": "futures",
                "rank": 0,  # filled after sort
            }
        )

    rows.sort(key=lambda r: (-float(r["quote_volume_24h"]), str(r["symbol"])))
    n = max(1, min(300, int(size if size is not None else settings.universe_size)))
    # Prefer pairs above liquidity floor; if short of N, fill next by volume
    primary = [r for r in rows if float(r["quote_volume_24h"]) >= floor]
    if len(primary) >= n:
        trimmed = primary[:n]
    else:
        seen = {str(r["symbol"]) for r in primary}
        fill = [r for r in rows if str(r["symbol"]) not in seen]
        trimmed = (primary + fill)[:n]
    for i, row in enumerate(trimmed, start=1):
        row["rank"] = i
    return trimmed


def check_symbol_in_top100(
    symbol: str,
    *,
    settings: FuturesSettings | None = None,
    client: BinanceFuturesPublicClient | None = None,
    universe: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Strict gate: only symbols present in the ranked Top-N pass.

    On ranking fetch failure → reject (no soft tradable fallback).
    """
    settings = settings or load_settings()
    sym = normalize_fapi_symbol(symbol)
    if not sym:
        return {"ok": False, "reason": "empty_symbol", "symbol": sym}

    try:
        rows = universe if universe is not None else fetch_top100_usdtm_symbols(
            settings=settings, client=client
        )
    except Exception as exc:  # noqa: BLE001 — surface as gate failure
        return {
            "ok": False,
            "reason": "universe_fetch_failed",
            "symbol": sym,
            "error": str(exc)[:300],
        }

    allowed = {str(r.get("symbol") or "") for r in rows}
    if sym in allowed:
        rank = next((int(r["rank"]) for r in rows if r.get("symbol") == sym), None)
        return {
            "ok": True,
            "reason": "in_top100_universe",
            "symbol": sym,
            "rank": rank,
            "universe_size": len(allowed),
        }

    # Explicit hard reject — even if the symbol is a valid perpetual.
    return {
        "ok": False,
        "reason": "not_in_top100_universe",
        "symbol": sym,
        "universe_size": len(allowed),
        "soft": False,
    }
