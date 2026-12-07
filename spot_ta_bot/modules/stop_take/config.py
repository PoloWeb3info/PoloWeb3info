"""PRD §12 — Stop-Loss / Take-Profit + initial paper-trading risk limits."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


STOP_LOSS_MODES: tuple[str, ...] = (
    "fixed_percentage",
    "atr_based",
    "swing_low_based",
    "regression_structure_based",
)

TAKE_PROFIT_FEATURES: tuple[str, ...] = (
    "fixed_risk_reward_target",
    "partial_take_profit",
    "trailing_stop",
    "break_even_stop",
)


@dataclass(frozen=True)
class PaperRiskLimits:
    """Initial paper-trading limits — must be validated before any live-mode consideration."""

    risk_per_trade_pct: float = 0.25  # of total equity
    max_daily_loss_pct: float = 1.0  # of initial daily equity
    max_weekly_loss_pct: float = 2.5
    max_drawdown_pct: float = 5.0
    max_simultaneous_positions: int = 6
    max_consecutive_losses: int = 3
    validated_for_live: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "risk_per_trade_pct": self.risk_per_trade_pct,
            "max_daily_loss_pct": self.max_daily_loss_pct,
            "max_weekly_loss_pct": self.max_weekly_loss_pct,
            "max_drawdown_pct": self.max_drawdown_pct,
            "max_simultaneous_positions": self.max_simultaneous_positions,
            "max_consecutive_losses": self.max_consecutive_losses,
            "validated_for_live": self.validated_for_live,
            "note": "Initial paper-trading limits. Must be validated before any live-mode consideration.",
            "spot_only": True,
            "never_open_short": True,
        }


@dataclass
class StopTakeConfig:
    stop_mode: str = "fixed_percentage"
    fixed_stop_pct: float = 1.0
    atr_multiplier: float = 1.5
    swing_lookback: int = 20
    swing_buffer_pct: float = 0.05  # buffer below swing low
    regression_buffer_pct: float = 0.05
    risk_reward_ratio: float = 1.5
    partial_take_fraction: float = 0.5  # sell this fraction at first target
    partial_rr: float = 1.0  # first partial at 1R
    trailing_activate_rr: float = 1.0
    trailing_distance_pct: float = 0.5
    break_even_activate_rr: float = 1.0
    break_even_offset_pct: float = 0.05  # lock tiny profit above entry
    enable_partial_take_profit: bool = True
    enable_trailing_stop: bool = True
    enable_break_even_stop: bool = True
    use_oco_protective_orders: bool = True
    paper_limits: PaperRiskLimits = field(default_factory=PaperRiskLimits)

    def normalized(self) -> "StopTakeConfig":
        mode = self.stop_mode if self.stop_mode in STOP_LOSS_MODES else "fixed_percentage"
        return StopTakeConfig(
            stop_mode=mode,
            fixed_stop_pct=max(0.05, float(self.fixed_stop_pct)),
            atr_multiplier=max(0.1, float(self.atr_multiplier)),
            swing_lookback=max(3, int(self.swing_lookback)),
            swing_buffer_pct=max(0.0, float(self.swing_buffer_pct)),
            regression_buffer_pct=max(0.0, float(self.regression_buffer_pct)),
            risk_reward_ratio=max(0.1, float(self.risk_reward_ratio)),
            partial_take_fraction=min(0.95, max(0.05, float(self.partial_take_fraction))),
            partial_rr=max(0.1, float(self.partial_rr)),
            trailing_activate_rr=max(0.1, float(self.trailing_activate_rr)),
            trailing_distance_pct=max(0.05, float(self.trailing_distance_pct)),
            break_even_activate_rr=max(0.1, float(self.break_even_activate_rr)),
            break_even_offset_pct=max(0.0, float(self.break_even_offset_pct)),
            enable_partial_take_profit=bool(self.enable_partial_take_profit),
            enable_trailing_stop=bool(self.enable_trailing_stop),
            enable_break_even_stop=bool(self.enable_break_even_stop),
            use_oco_protective_orders=bool(self.use_oco_protective_orders),
            paper_limits=self.paper_limits,
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "stop_mode": c.stop_mode,
            "fixed_stop_pct": c.fixed_stop_pct,
            "atr_multiplier": c.atr_multiplier,
            "swing_lookback": c.swing_lookback,
            "swing_buffer_pct": c.swing_buffer_pct,
            "regression_buffer_pct": c.regression_buffer_pct,
            "risk_reward_ratio": c.risk_reward_ratio,
            "partial_take_fraction": c.partial_take_fraction,
            "partial_rr": c.partial_rr,
            "trailing_activate_rr": c.trailing_activate_rr,
            "trailing_distance_pct": c.trailing_distance_pct,
            "break_even_activate_rr": c.break_even_activate_rr,
            "break_even_offset_pct": c.break_even_offset_pct,
            "enable_partial_take_profit": c.enable_partial_take_profit,
            "enable_trailing_stop": c.enable_trailing_stop,
            "enable_break_even_stop": c.enable_break_even_stop,
            "use_oco_protective_orders": c.use_oco_protective_orders,
            "supported_stop_modes": list(STOP_LOSS_MODES),
            "supported_take_profit_features": list(TAKE_PROFIT_FEATURES),
            "paper_limits": c.paper_limits.as_dict(),
        }
