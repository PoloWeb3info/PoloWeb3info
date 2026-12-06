"""Backtesting engine (PRD §2 #11, §14 Mode 1)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
from spot_ta_bot.modules.analysis.regression import RegressionConfig
from spot_ta_bot.modules.trading_modes.config import TradingModesConfig
from spot_ta_bot.modules.trading_modes.historical import run_historical_backtest


def run_backtest(
    candles: list[dict[str, float]],
    *,
    symbol: str = "BTC/USDT",
    starting_capital: float = 100.0,
    indicator_cfg: IndicatorConfig | None = None,
    regression_cfg: RegressionConfig | None = None,
    min_confirmations: int = 3,
    cfg: TradingModesConfig | None = None,
    interval_minutes: float = 5.0,
) -> dict[str, Any]:
    """Delegate to Mode 1 historical backtest (OOS + walk-forward + realistic costs)."""
    return run_historical_backtest(
        candles,
        symbol=symbol,
        starting_capital=starting_capital,
        indicator_cfg=indicator_cfg,
        regression_cfg=regression_cfg,
        min_confirmations=min_confirmations,
        cfg=cfg,
        interval_minutes=interval_minutes,
        optimize_on_full_then_report=False,
    )
