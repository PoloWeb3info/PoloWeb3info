"""Risk controls: kill switch, max daily loss, max open orders, max position."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

from .config import RiskConfig

logger = logging.getLogger(__name__)


@dataclass
class RiskState:
    day: date = field(default_factory=date.today)
    starting_equity_usdt: float = 0.0
    peak_equity_usdt: float = 0.0
    realized_pnl_usdt: float = 0.0
    halted: bool = False
    halt_reason: str = ""


class RiskManager:
    def __init__(self, config: RiskConfig) -> None:
        self.config = config
        self.state = RiskState()

    def bootstrap_equity(self, equity_usdt: float) -> None:
        self.state.starting_equity_usdt = equity_usdt
        self.state.peak_equity_usdt = equity_usdt
        self.state.day = date.today()
        self.state.realized_pnl_usdt = 0.0

    def _rollover_day(self, equity_usdt: float) -> None:
        today = date.today()
        if today != self.state.day:
            self.state.day = today
            self.state.starting_equity_usdt = equity_usdt
            self.state.peak_equity_usdt = equity_usdt
            self.state.realized_pnl_usdt = 0.0
            if not self.config.kill_switch:
                self.state.halted = False
                self.state.halt_reason = ""

    def record_realized_pnl(self, pnl_usdt: float) -> None:
        self.state.realized_pnl_usdt += pnl_usdt

    def halt(self, reason: str) -> None:
        self.state.halted = True
        self.state.halt_reason = reason
        logger.error("RISK HALT: %s", reason)

    def check(
        self,
        *,
        equity_usdt: float,
        base_position: float,
        open_orders: int,
        proposed_side: str | None = None,
        proposed_amount: float = 0.0,
    ) -> tuple[bool, str]:
        """Return (allowed, reason). False means block trading."""
        if self.config.kill_switch:
            self.halt("kill_switch enabled")
            return False, self.state.halt_reason

        if self.state.halted:
            return False, self.state.halt_reason or "halted"

        self._rollover_day(equity_usdt)
        if equity_usdt > self.state.peak_equity_usdt:
            self.state.peak_equity_usdt = equity_usdt

        daily_loss = self.state.starting_equity_usdt - equity_usdt
        if daily_loss >= self.config.max_daily_loss_usdt:
            self.halt(
                f"max daily loss breached: {daily_loss:.4f} >= "
                f"{self.config.max_daily_loss_usdt}"
            )
            return False, self.state.halt_reason

        # Peak-equity trailing stop (stronger lose-safe on ~$100 books)
        trail = float(getattr(self.config, "peak_trail_loss_usdt", 0.0) or 0.0)
        if trail > 0 and self.state.peak_equity_usdt > 0:
            drop = self.state.peak_equity_usdt - equity_usdt
            if drop >= trail:
                self.halt(
                    f"peak equity trail stop: dropped {drop:.4f} from peak "
                    f"{self.state.peak_equity_usdt:.4f} (limit {trail})"
                )
                return False, self.state.halt_reason

        if open_orders >= self.config.max_open_orders:
            return False, f"max open orders ({self.config.max_open_orders})"

        projected = base_position
        if proposed_side == "buy":
            projected += proposed_amount
        elif proposed_side == "sell":
            projected -= proposed_amount

        if projected > self.config.max_position + 1e-12:
            return (
                False,
                f"max position {self.config.max_position} would be exceeded "
                f"(projected {projected})",
            )

        if projected < -1e-12:
            return False, "cannot sell below zero base position"

        return True, "ok"
