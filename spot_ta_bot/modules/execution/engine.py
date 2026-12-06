from __future__ import annotations

from dataclasses import dataclass, field

from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal


@dataclass
class Portfolio:
    quote_usdt: float
    base_qty: float = 0.0
    starting_capital_usdt: float = 100.0
    fills: list[dict] = field(default_factory=list)

    @property
    def equity_usdt(self) -> float:
        # Mark base at 0 until market price wiring lands in later PRD steps.
        return float(self.quote_usdt)


class ExecutionEngine:
    """Spot-only execution. Default mode: simulation with $100 capital."""

    name = "execution"

    def __init__(self, *, starting_capital_usdt: float, trading_mode: str) -> None:
        if trading_mode not in {"simulation", "live"}:
            raise ValueError("trading_mode must be simulation|live")
        self.trading_mode = trading_mode
        self.portfolio = Portfolio(
            quote_usdt=float(starting_capital_usdt),
            starting_capital_usdt=float(starting_capital_usdt),
        )

    def execute(self, signal: TradeSignal, risk: RiskDecision) -> dict:
        if self.trading_mode == "live" and False:  # live path gated until later PRD + keys
            raise RuntimeError("live execution not enabled in PRD §1 scaffold")
        if not risk.allow:
            return {
                "executed": False,
                "mode": self.trading_mode,
                "reason": risk.reason,
                "action": signal.action,
            }
        # No fills until signal rules exist — capital stays protected in quote.
        return {
            "executed": False,
            "mode": self.trading_mode,
            "reason": "signal_rules_pending_prd",
            "action": signal.action,
        }
