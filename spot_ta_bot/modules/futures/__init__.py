"""Binance USDT-M Futures path — replaces live Spot order flow when MARKET_TYPE=futures.

Small-account defaults: low leverage, Top-100 liquid perps only.
No profitability promise — expectancy must be measured after fees/funding.
"""

from spot_ta_bot.modules.futures.config import FuturesConfig, load_futures_config, market_type_is_futures
from spot_ta_bot.modules.futures.engine import futures_live_gate, futures_wallet_status, open_futures_position
from spot_ta_bot.modules.futures.signals import evaluate_futures_signal
from spot_ta_bot.modules.futures.universe import fetch_top100_usdtm_symbols

__all__ = [
    "FuturesConfig",
    "load_futures_config",
    "market_type_is_futures",
    "fetch_top100_usdtm_symbols",
    "futures_live_gate",
    "futures_wallet_status",
    "open_futures_position",
    "evaluate_futures_signal",
]
