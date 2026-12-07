"""System configuration — USDT-M Futures defaults (spot live removed)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
from spot_ta_bot.modules.analysis.multi_timeframe import MultiTimeframeConfig
from spot_ta_bot.modules.analysis.regression import RegressionConfig


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class SystemConfig:
    project_name: str = "Professional Binance USDT-M Futures Bot"
    exchange: str = "binance"
    market_type: str = "futures"
    trading_mode: str = "simulation"  # simulation|paper|backtest|live(blocked)
    starting_capital_usdt: float = 100.0
    primary_objective: str = "capital_protection_positive_expectancy"
    trading_style: str = "intraday_hf_signal_scan"
    chart_analysis: str = "multi_indicator_regression"
    execution_style: str = "automated_signal_based"
    admin_enabled: bool = True
    admin_host: str = "0.0.0.0"
    admin_port: int = 8080
    status_path: str = "/opt/spot-ta-bot/data/status.json"
    poll_interval_sec: float = 5.0
    symbol: str = "BTC/USDT"
    kline_interval: str = "15m"
    kline_limit: int = 200
    min_confirmations: int = 3
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    stop_mode: str = "fixed_percentage"  # PRD §12 modes
    # PRD §12 initial paper-trading limits (must validate before live)
    risk_per_trade_pct: float = 0.25
    max_daily_loss_pct: float = 1.0
    max_weekly_loss_pct: float = 2.5
    max_drawdown_pct: float = 5.0
    max_simultaneous_positions: int = 1
    max_consecutive_losses: int = 3
    paper_limits_validated_for_live: bool = False
    max_position_frac: float = 0.25
    # PRD §13 — expected net must be ≥ 3× total transaction cost
    min_net_to_cost_ratio: float = 3.0
    fee_discount_pct: float = 0.0
    run_backtest_on_start: bool = True
    modules: tuple[str, ...] = field(
        default_factory=lambda: (
            "analysis",
            "market",
            "signals",
            "execution",
            "risk",
            "analytics",
            "admin",
            "backtest",
            "security",
        )
    )
    indicator: IndicatorConfig = field(default_factory=IndicatorConfig)
    regression: RegressionConfig = field(default_factory=RegressionConfig)
    multi_timeframe: MultiTimeframeConfig = field(default_factory=MultiTimeframeConfig)

    def validate(self) -> None:
        mt = self.market_type.lower()
        if mt not in {"futures", "usdtm", "perp", "perpetual", "fapi"}:
            raise ValueError("Futures-only deploy: MARKET_TYPE must be futures (spot live removed)")
        if self.exchange.lower() != "binance":
            raise ValueError("Requires Binance exchange")
        if self.starting_capital_usdt <= 0:
            raise ValueError("starting_capital_usdt must be positive")
        if self.trading_mode not in {"simulation", "paper", "live", "backtest"}:
            raise ValueError("trading_mode must be simulation|paper|live|backtest")


def load_config() -> SystemConfig:
    mode = (os.getenv("TRADING_MODE") or os.getenv("MODE") or "simulation").strip().lower()
    if mode in {"sim", "paper", "simulation"}:
        mode = "paper" if mode == "paper" else "simulation"
    elif mode in {"live", "real"}:
        mode = "live"
    elif mode == "backtest":
        mode = "backtest"
    capital = float(os.getenv("STARTING_CAPITAL_USDT") or os.getenv("PAPER_QUOTE_BALANCE") or 100)
    from spot_ta_bot.modules.analysis.indicator_management import load_indicator_settings

    ind = load_indicator_settings(
        IndicatorConfig(
            ema_fast=int(os.getenv("IND_EMA_FAST") or 9),
            ema_slow=int(os.getenv("IND_EMA_SLOW") or 20),
            ema_50=int(os.getenv("IND_EMA_50") or 50),
            ema_200=int(os.getenv("IND_EMA_200") or 200),
            rsi_period=int(os.getenv("IND_RSI_PERIOD") or 14),
            rsi_buy_below=float(os.getenv("IND_RSI_BUY_BELOW") or 30),
            rsi_sell_above=float(os.getenv("IND_RSI_SELL_ABOVE") or 70),
            macd_fast=int(os.getenv("IND_MACD_FAST") or 12),
            macd_slow=int(os.getenv("IND_MACD_SLOW") or 26),
            macd_signal=int(os.getenv("IND_MACD_SIGNAL") or 9),
            bb_period=int(os.getenv("IND_BB_PERIOD") or 20),
            bb_std=float(os.getenv("IND_BB_STD") or 2),
            atr_period=int(os.getenv("IND_ATR_PERIOD") or 14),
            volume_ma=int(os.getenv("IND_VOLUME_MA") or 20),
            adx_period=int(os.getenv("IND_ADX_PERIOD") or 14),
            adx_trend_threshold=float(os.getenv("IND_ADX_THRESHOLD") or 25),
            volume_breakout_ratio=float(os.getenv("IND_VOLUME_BREAKOUT") or 1.5),
            volume_unusual_ratio=float(os.getenv("IND_VOLUME_UNUSUAL") or 2.5),
            source=(os.getenv("IND_SOURCE") or "close").strip().lower(),
            active_timeframe=(os.getenv("IND_ACTIVE_TIMEFRAME") or os.getenv("KLINE_INTERVAL") or "15m").strip(),
            anti_redundancy=_bool("IND_ANTI_REDUNDANCY", True),
        )
    )
    reg_tfs_raw = (os.getenv("REG_TIMEFRAMES") or "15m,1h,5m").strip()
    reg_tfs = tuple(t.strip() for t in reg_tfs_raw.split(",") if t.strip()) or ("15m", "1h", "5m")
    legacy_std = float(os.getenv("REG_CHANNEL_STD") or 2)
    upper_dev = float(os.getenv("REG_UPPER_DEVIATION") or legacy_std)
    lower_dev = float(os.getenv("REG_LOWER_DEVIATION") or legacy_std)
    from spot_ta_bot.modules.analysis.regression import load_regression_settings

    reg = load_regression_settings(
        RegressionConfig(
            source=(os.getenv("REG_SOURCE") or "close").strip().lower(),
            lookback=int(os.getenv("REG_LOOKBACK") or 100),
            upper_deviation=upper_dev,
            lower_deviation=lower_dev,
            channel_std=legacy_std,
            timeframes=reg_tfs,
            channel_enabled=_bool("REG_CHANNEL_ENABLED", True),
            show_regression_line=_bool("REG_SHOW_LINE", True),
            show_channel=_bool("REG_SHOW_CHANNEL", True),
            signals_enabled=_bool("REG_SIGNALS_ENABLED", True),
            active_timeframe=(os.getenv("REG_ACTIVE_TIMEFRAME") or os.getenv("KLINE_INTERVAL") or "15m").strip(),
            slope_normalize=(os.getenv("REG_SLOPE_NORMALIZE") or "price_bps").strip().lower(),
            atr_period=int(os.getenv("REG_ATR_PERIOD") or 14),
            min_slope_norm=float(os.getenv("REG_MIN_SLOPE_NORM") or 2.0),
            sideways_slope_norm=float(os.getenv("REG_SIDEWAYS_SLOPE_NORM") or 1.0),
            min_r_squared=float(os.getenv("REG_MIN_R_SQUARED") or 0.45),
            baseline_bias_frac=float(os.getenv("REG_BASELINE_BIAS_FRAC") or 0.55),
            major_bearish_regime_bps=float(os.getenv("REG_MAJOR_BEARISH_BPS") or -80),
            block_bullish_on_downtrend_regime=_bool("REG_BLOCK_BULLISH_ON_DOWNTREND", True),
            max_bullish_channel_position=float(os.getenv("REG_MAX_BULLISH_CHANNEL_POS") or 0.85),
        )
    )
    cfg = SystemConfig(
        market_type=(os.getenv("MARKET_TYPE") or "futures").strip().lower(),
        trading_mode=mode,
        starting_capital_usdt=capital,
        admin_enabled=_bool("ADMIN_ENABLED", True),
        admin_host=os.getenv("ADMIN_HOST") or "0.0.0.0",
        admin_port=int(os.getenv("ADMIN_PORT") or os.getenv("CONTROL_PANEL_PORT") or 8080),
        status_path=os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json",
        poll_interval_sec=float(os.getenv("POLL_INTERVAL_SEC") or 5),
        symbol=(os.getenv("SYMBOL") or "BTC/USDT").strip().upper(),
        kline_interval=os.getenv("KLINE_INTERVAL") or "15m",
        kline_limit=int(os.getenv("KLINE_LIMIT") or 200),
        min_confirmations=int(os.getenv("MIN_CONFIRMATIONS") or 3),
        stop_loss_pct=float(os.getenv("STOP_LOSS_PCT") or 1.0),
        take_profit_pct=float(os.getenv("TAKE_PROFIT_PCT") or 1.5),
        stop_mode=(os.getenv("STOP_MODE") or "fixed_percentage").strip().lower(),
        risk_per_trade_pct=float(os.getenv("RISK_PER_TRADE_PCT") or 0.25),
        max_daily_loss_pct=float(os.getenv("MAX_DAILY_LOSS_PCT") or 1.0),
        max_weekly_loss_pct=float(os.getenv("MAX_WEEKLY_LOSS_PCT") or 2.5),
        max_drawdown_pct=float(os.getenv("MAX_DRAWDOWN_PCT") or 5.0),
        max_simultaneous_positions=int(os.getenv("MAX_SIMULTANEOUS_POSITIONS") or 6),
        max_consecutive_losses=int(os.getenv("MAX_CONSECUTIVE_LOSSES") or 3),
        paper_limits_validated_for_live=_bool("PAPER_LIMITS_VALIDATED_FOR_LIVE", False),
        max_position_frac=float(os.getenv("MAX_POSITION_FRAC") or 0.25),
        min_net_to_cost_ratio=float(os.getenv("MIN_NET_TO_COST_RATIO") or 3.0),
        fee_discount_pct=float(os.getenv("FEE_DISCOUNT_PCT") or 0.0),
        run_backtest_on_start=_bool("RUN_BACKTEST_ON_START", True),
        indicator=ind,
        regression=reg,
        multi_timeframe=MultiTimeframeConfig(
            timeframes=tuple(
                t.strip()
                for t in (os.getenv("MTF_TIMEFRAMES") or "30m,15m").split(",")
                if t.strip()
            )
            or ("30m", "15m"),
            required_timeframes=tuple(
                t.strip()
                for t in (os.getenv("MTF_REQUIRED_TIMEFRAMES") or "30m,15m").split(",")
                if t.strip()
            )
            or ("30m", "15m"),
            entry_timeframe=(os.getenv("MTF_ENTRY_TIMEFRAME") or os.getenv("KLINE_INTERVAL") or "15m").strip(),
            direction_timeframe=(os.getenv("MTF_DIRECTION_TIMEFRAME") or "30m").strip(),
            confirmation_timeframe=(os.getenv("MTF_CONFIRM_TIMEFRAME") or "15m").strip(),
            # Execution bias follows 15m — trades place on 15m/30m signals only (not 5m).
            execution_timeframe=(os.getenv("MTF_EXECUTION_TIMEFRAME") or "15m").strip(),
            htf_strong_bearish_blocks_buy=_bool("MTF_HTF_BEARISH_BLOCKS_BUY", True),
            htf_conflict_score_scale=float(os.getenv("MTF_CONFLICT_SCORE_SCALE") or 0.35),
            min_buy_confluence=int(os.getenv("MTF_MIN_BUY_CONFLUENCE") or 3),
            execution_optional=_bool("MTF_1M_OPTIONAL", True),
        ).normalized(),
    )
    cfg.validate()
    return cfg
