"""Market data adapters for Binance USDT-M public + signed endpoints."""

from futures_ai_bot.market_data.binance_futures_public import (
    BinanceFuturesPublicClient,
    normalize_fapi_symbol,
    parse_kline_rows,
)
from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
from futures_ai_bot.market_data.klines import fetch_mtf_klines

__all__ = [
    "BinanceFuturesPublicClient",
    "BinanceFuturesSignedClient",
    "fetch_mtf_klines",
    "normalize_fapi_symbol",
    "parse_kline_rows",
]
