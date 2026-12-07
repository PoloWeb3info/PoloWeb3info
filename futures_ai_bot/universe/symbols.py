"""USDT-M symbol filters for the strict Top-100 universe."""

from __future__ import annotations

from typing import Any

from futures_ai_bot.market_data.binance_futures_public import normalize_fapi_symbol

# Quote-stable / fiat pairs that must never enter the tradeable Top 100.
STABLE_OR_JUNK: frozenset[str] = frozenset(
    {
        "USDCUSDT",
        "BUSDUSDT",
        "TUSDUSDT",
        "FDUSDUSDT",
        "DAIUSDT",
        "USDPUSDT",
        "EURUSDT",
        "GBPUSDT",
        "TRYUSDT",
        "BRLUSDT",
    }
)


def is_excluded_symbol(symbol: str) -> bool:
    sym = normalize_fapi_symbol(symbol)
    if not sym.endswith("USDT"):
        return True
    if sym in STABLE_OR_JUNK:
        return True
    # Dated delivery contracts look like BTCUSDT_250328
    if "_" in str(symbol or ""):
        return True
    return False


def iter_tradable_perpetuals(exchange_info: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Map symbol → exchangeInfo row for TRADING USDT-M PERPETUAL contracts."""
    out: dict[str, dict[str, Any]] = {}
    for row in exchange_info.get("symbols") or []:
        if not isinstance(row, dict):
            continue
        sym = normalize_fapi_symbol(str(row.get("symbol") or ""))
        if not sym or is_excluded_symbol(sym):
            continue
        if str(row.get("contractType") or "PERPETUAL").upper() != "PERPETUAL":
            continue
        if str(row.get("quoteAsset") or "").upper() != "USDT":
            continue
        if str(row.get("status") or "").upper() != "TRADING":
            continue
        out[sym] = row
    return out
