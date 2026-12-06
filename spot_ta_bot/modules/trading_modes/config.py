"""PRD §14 — Paper Trading and Backtesting modes + testing requirements."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

TRADING_MODES: tuple[dict[str, Any], ...] = (
    {
        "id": "historical_backtesting",
        "mode": "1",
        "title": "Historical Backtesting",
        "execution": "backtest",
        "features": (
            "historical_ohlcv",
            "historical_indicator_calculations",
            "regression_channel_reconstruction",
            "realistic_fees",
            "spread_and_slippage_simulation",
            "partial_fill_assumptions",
            "out_of_sample_testing",
        ),
    },
    {
        "id": "live_market_paper_trading",
        "mode": "2",
        "title": "Live Market Paper Trading",
        "execution": "paper",  # aliases: simulation
        "features": (
            "real_binance_market_data",
            "simulated_order_execution",
            "simulated_balance",
            "simulated_commission",
            "simulated_position_management",
            "full_trade_analytics",
        ),
    },
    {
        "id": "live_trading",
        "mode": "3",
        "title": "Live Trading",
        "execution": "live",
        "features": (
            "disabled_by_default",
            "separate_legal_compliance_approval",
            "explicit_authorized_configuration_change",
            "never_enabled_automatically_after_restart",
        ),
    },
)

TESTING_REQUIREMENTS: tuple[dict[str, Any], ...] = (
    {
        "id": "historical_data_months",
        "label": "Minimum 6–12 months of historical data where available",
        "target_months_min": 6,
        "target_months_max": 12,
    },
    {
        "id": "out_of_sample_period",
        "label": "Separate out-of-sample period",
        "required": True,
    },
    {
        "id": "walk_forward_testing",
        "label": "Walk-forward testing",
        "required": True,
    },
    {
        "id": "simulated_trade_observations",
        "label": "At least 200 simulated trade observations (initial evaluation target)",
        "target": 200,
    },
    {
        "id": "paper_trading_days",
        "label": "At least 30 days of Paper Trading",
        "target_days": 30,
    },
    {
        "id": "stress_regimes",
        "label": "Test market crashes, low-volume and high-volatility conditions",
        "regimes": ("crash", "low_volume", "high_volatility"),
    },
    {
        "id": "no_in_sample_optimization_report",
        "label": "Do not optimize on full history then report on the same dataset",
        "hard_rule": True,
    },
)


@dataclass
class TradingModesConfig:
    default_mode: str = "live_market_paper_trading"
    oos_fraction: float = 0.30  # hold out last 30% for OOS
    walk_forward_folds: int = 3
    min_historical_months: int = 6
    target_historical_months: int = 12
    target_simulated_trades: int = 200
    target_paper_days: int = 30
    partial_fill_fraction: float = 0.5  # sim partial assumption on large orders
    maker_fee_rate: float = 0.001
    taker_fee_rate: float = 0.001
    slippage_bps: float = 5.0
    spread_bps_default: float = 2.0
    live_requires_legal: bool = True
    live_requires_explicit_flag: bool = True
    never_auto_enable_live_after_restart: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "default_mode": self.default_mode,
            "oos_fraction": self.oos_fraction,
            "walk_forward_folds": self.walk_forward_folds,
            "min_historical_months": self.min_historical_months,
            "target_historical_months": self.target_historical_months,
            "target_simulated_trades": self.target_simulated_trades,
            "target_paper_days": self.target_paper_days,
            "partial_fill_fraction": self.partial_fill_fraction,
            "maker_fee_rate": self.maker_fee_rate,
            "taker_fee_rate": self.taker_fee_rate,
            "slippage_bps": self.slippage_bps,
            "spread_bps_default": self.spread_bps_default,
            "live_requires_legal": self.live_requires_legal,
            "live_requires_explicit_flag": self.live_requires_explicit_flag,
            "never_auto_enable_live_after_restart": self.never_auto_enable_live_after_restart,
            "modes": list(TRADING_MODES),
            "testing_requirements": list(TESTING_REQUIREMENTS),
            "hard_rule": "no_insample_optimization_report;live_disabled_by_default",
        }
