"""Capital protection + automatic position sizing (PRD §2 #7, primary objective)."""

from __future__ import annotations

from dataclasses import dataclass

from spot_ta_bot.modules.signals.engine import TradeSignal


@dataclass(frozen=True)
class RiskDecision:
    allow: bool
    reason: str
    equity_usdt: float
    starting_capital_usdt: float
    drawdown_pct: float
    position_size_usdt: float = 0.0
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5


class RiskEngine:
    name = "risk"

    def __init__(
        self,
        starting_capital_usdt: float,
        *,
        max_drawdown_pct: float = 5.0,
        risk_per_trade_pct: float = 0.25,
        stop_loss_pct: float = 1.0,
        take_profit_pct: float = 1.5,
        max_position_frac: float = 0.25,
    ) -> None:
        self.starting_capital_usdt = float(starting_capital_usdt)
        self.max_drawdown_pct = float(max_drawdown_pct)
        self.risk_per_trade_pct = float(risk_per_trade_pct)
        self.stop_loss_pct = float(stop_loss_pct)
        self.take_profit_pct = float(take_profit_pct)
        self.max_position_frac = float(max_position_frac)

    def size_usdt(self, equity_usdt: float) -> float:
        # risk-based sizing: risk% of equity / stop%
        if self.stop_loss_pct <= 0:
            return 0.0
        risk_budget = equity_usdt * (self.risk_per_trade_pct / 100.0)
        notional = risk_budget / (self.stop_loss_pct / 100.0)
        cap = equity_usdt * self.max_position_frac
        return max(0.0, min(notional, cap, equity_usdt))

    def check(self, *, equity_usdt: float, signal: TradeSignal) -> RiskDecision:
        start = self.starting_capital_usdt
        dd = 0.0 if start <= 0 else max(0.0, (start - equity_usdt) / start * 100.0)
        size = self.size_usdt(equity_usdt)
        base = RiskDecision(
            allow=False,
            reason="",
            equity_usdt=equity_usdt,
            starting_capital_usdt=start,
            drawdown_pct=dd,
            position_size_usdt=size,
            stop_loss_pct=self.stop_loss_pct,
            take_profit_pct=self.take_profit_pct,
        )
        if dd >= self.max_drawdown_pct:
            return RiskDecision(**{**base.__dict__, "allow": False, "reason": f"capital_protection_drawdown_{dd:.1f}pct"})
        if not signal.allow_trade or signal.action == "hold":
            return RiskDecision(**{**base.__dict__, "allow": False, "reason": "no_trade_signal"})
        if size < 5.0:  # below practical min for sim
            return RiskDecision(**{**base.__dict__, "allow": False, "reason": "position_size_too_small"})
        return RiskDecision(**{**base.__dict__, "allow": True, "reason": "risk_ok"})
