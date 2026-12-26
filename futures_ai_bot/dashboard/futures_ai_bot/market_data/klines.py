"""Kline fetch helpers for structure TFs (30m BOS/CHoCH; 4h regression separate)."""

from __future__ import annotations

from typing import Any

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.market_data.binance_futures_public import (
    BinanceFuturesPublicClient,
    normalize_fapi_symbol,
    parse_kline_rows,
)


def fetch_mtf_klines(
    symbol: str,
    *,
    settings: FuturesSettings | None = None,
    client: BinanceFuturesPublicClient | None = None,
    limit: int = 200,
    drop_unclosed: bool = True,
) -> dict[str, Any]:
    """Fetch direction + confirmation timeframe candles for a symbol."""
    settings = settings or load_settings()
    client = client or BinanceFuturesPublicClient()
    sym = normalize_fapi_symbol(symbol)
    direction_tf = settings.direction_timeframe
    confirm_tf = settings.confirmation_timeframe

    direction_raw = client.klines(sym, direction_tf, limit=limit)
    confirm_raw = client.klines(sym, confirm_tf, limit=limit)
    direction = parse_kline_rows(direction_raw)
    confirm = parse_kline_rows(confirm_raw)

    if drop_unclosed and direction:
        direction = direction[:-1]
    if drop_unclosed and confirm:
        confirm = confirm[:-1]

    return {
        "symbol": sym,
        "direction_timeframe": direction_tf,
        "confirmation_timeframe": confirm_tf,
        "direction": direction,
        "confirmation": confirm,
        "direction_count": len(direction),
        "confirmation_count": len(confirm),
    }
