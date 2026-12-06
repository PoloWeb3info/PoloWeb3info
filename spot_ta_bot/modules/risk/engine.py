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


class RiskEngine:
    """Capital protection first (PRD §1 primary objective)."""

    name = "risk"

    def __init__(self, starting_capital_usdt: float) -> None:
        self.starting_capital_usdt = float(starting_capital_usdt)
        self.max_drawdown_pct = 25.0  # hard scaffold guard; tuned in later PRD

    def check(self, *, equity_usdt: float, signal: TradeSignal) -> RiskDecision:
        start = self.starting_capital_usdt
        dd = 0.0 if start <= 0 else max(0.0, (start - equity_usdt) / start * 100.0)
        if dd >= self.max_drawdown_pct:
            return RiskDecision(
                allow=False,
                reason=f"capital_protection_drawdown_{dd:.1f}pct",
                equity_usdt=equity_usdt,
                starting_capital_usdt=start,
                drawdown_pct=dd,
            )
        if not signal.allow_trade or signal.action == "hold":
            return RiskDecision(
                allow=False,
                reason="no_trade_signal",
                equity_usdt=equity_usdt,
                starting_capital_usdt=start,
                drawdown_pct=dd,
            )
        return RiskDecision(
            allow=True,
            reason="risk_ok",
            equity_usdt=equity_usdt,
            starting_capital_usdt=start,
            drawdown_pct=dd,
        )
