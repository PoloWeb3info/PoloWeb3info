"""Paper/sim spot execution + SL/TP; live hard-disabled (PRD §2 #8 #9 #11 #15)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal
from spot_ta_bot.security import security_state


@dataclass
class OpenPosition:
    symbol: str
    qty: float
    entry_px: float
    stop_px: float
    take_px: float
    opened_at: float
    size_usdt: float


@dataclass
class Portfolio:
    quote_usdt: float
    base_qty: float = 0.0
    starting_capital_usdt: float = 100.0
    fills: list[dict] = field(default_factory=list)
    realized_pnl_usdt: float = 0.0
    fees_usdt: float = 0.0
    position: OpenPosition | None = None
    mark_px: float = 0.0

    @property
    def equity_usdt(self) -> float:
        pos_val = 0.0
        if self.position and self.mark_px > 0:
            pos_val = self.position.qty * self.mark_px
        elif self.base_qty and self.mark_px > 0:
            pos_val = self.base_qty * self.mark_px
        return float(self.quote_usdt + pos_val)


class ExecutionEngine:
    name = "execution"
    FEE_RATE = 0.001  # 0.1% sim fee each side

    def __init__(self, *, starting_capital_usdt: float, trading_mode: str) -> None:
        if trading_mode not in {"simulation", "paper", "live", "backtest"}:
            raise ValueError("trading_mode invalid")
        # normalize paper -> simulation ledger
        self.trading_mode = "simulation" if trading_mode == "paper" else trading_mode
        self.portfolio = Portfolio(
            quote_usdt=float(starting_capital_usdt),
            starting_capital_usdt=float(starting_capital_usdt),
        )

    def _fee(self, notional: float) -> float:
        return abs(notional) * self.FEE_RATE

    def mark(self, price: float) -> None:
        self.portfolio.mark_px = float(price)

    def manage_exits(self, price: float) -> dict[str, Any] | None:
        """Automatic SL/TP management (PRD §2 #9)."""
        pos = self.portfolio.position
        if not pos or price <= 0:
            return None
        hit_sl = price <= pos.stop_px
        hit_tp = price >= pos.take_px
        if not (hit_sl or hit_tp):
            return None
        return self._close(price, reason="stop_loss" if hit_sl else "take_profit")

    def _close(self, price: float, reason: str) -> dict[str, Any]:
        pos = self.portfolio.position
        if not pos:
            return {"executed": False, "reason": "no_position"}
        notional = pos.qty * price
        fee = self._fee(notional)
        pnl = (price - pos.entry_px) * pos.qty - fee - self._fee(pos.size_usdt)
        self.portfolio.quote_usdt += notional - fee
        self.portfolio.realized_pnl_usdt += pnl
        self.portfolio.fees_usdt += fee
        fill = {
            "side": "sell",
            "symbol": pos.symbol,
            "qty": pos.qty,
            "price": price,
            "fee": fee,
            "pnl": pnl,
            "reason": reason,
            "ts": time.time(),
            "mode": self.trading_mode,
        }
        self.portfolio.fills.append(fill)
        self.portfolio.position = None
        self.portfolio.base_qty = 0.0
        return {"executed": True, "fill": fill}

    def execute(self, signal: TradeSignal, risk: RiskDecision, *, price: float) -> dict[str, Any]:
        self.mark(price)
        exit_fill = self.manage_exits(price)
        if exit_fill:
            return exit_fill

        # Live path — PRD §2 #15 hard gate
        sec = security_state()
        if self.trading_mode == "live":
            if not sec.live_orders_allowed:
                return {
                    "executed": False,
                    "mode": "live",
                    "reason": f"live_blocked:{sec.reason}",
                    "security": sec.reason,
                    "action": signal.action,
                }

        if not risk.allow:
            return {
                "executed": False,
                "mode": self.trading_mode,
                "reason": risk.reason,
                "action": signal.action,
            }

        if signal.action == "buy" and self.portfolio.position is None and price > 0:
            size = min(risk.position_size_usdt, self.portfolio.quote_usdt)
            if size < 5:
                return {"executed": False, "mode": self.trading_mode, "reason": "insufficient_quote"}
            fee = self._fee(size)
            qty = (size - fee) / price
            self.portfolio.quote_usdt -= size
            stop = price * (1 - risk.stop_loss_pct / 100.0)
            take = price * (1 + risk.take_profit_pct / 100.0)
            self.portfolio.position = OpenPosition(
                symbol=signal.symbol,
                qty=qty,
                entry_px=price,
                stop_px=stop,
                take_px=take,
                opened_at=time.time(),
                size_usdt=size,
            )
            self.portfolio.base_qty = qty
            self.portfolio.fees_usdt += fee
            fill = {
                "side": "buy",
                "symbol": signal.symbol,
                "qty": qty,
                "price": price,
                "fee": fee,
                "pnl": 0.0,
                "reason": "signal_buy",
                "ts": time.time(),
                "mode": self.trading_mode,
                "stop_px": stop,
                "take_px": take,
            }
            self.portfolio.fills.append(fill)
            return {"executed": True, "fill": fill}

        if signal.action == "sell" and self.portfolio.position is not None:
            return self._close(price, reason="signal_sell")

        return {
            "executed": False,
            "mode": self.trading_mode,
            "reason": "no_actionable_fill",
            "action": signal.action,
        }
