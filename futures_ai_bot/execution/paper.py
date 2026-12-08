"""Paper Futures execution with mandatory simulated algo SL/TP.

Naked positions are refused: entry succeeds only after protective SL is attached.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.execution.models import ClosedTrade, PaperPosition, ProtectiveOrder, Side
from futures_ai_bot.risk import AccountRiskState, apply_loss_streak, evaluate_entry_risk


@dataclass
class PaperBroker:
    settings: FuturesSettings = field(default_factory=load_settings)
    state: AccountRiskState = field(default_factory=AccountRiskState)
    taker_fee_rate: float = 0.0004  # 4 bps default model
    funding_rate_per_period: float = 0.0001
    kill_switch_path: str | Path | None = None
    open_positions: dict[str, PaperPosition] = field(default_factory=dict)
    closed_trades: list[ClosedTrade] = field(default_factory=list)
    _id_seq: itertools.count = field(default_factory=lambda: itertools.count(1))
    _algo_seq: itertools.count = field(default_factory=lambda: itertools.count(1))

    def _next_id(self, prefix: str) -> str:
        if prefix == "pos":
            return f"pos-{next(self._id_seq)}"
        return f"algo-{next(self._algo_seq)}"

    def open_algo_orders(self) -> list[dict[str, Any]]:
        """Mirror GET /fapi/v1/openAlgoOrders semantics for open protections."""
        out: list[dict[str, Any]] = []
        for pos in self.open_positions.values():
            for order in (pos.stop_loss, pos.take_profit):
                if order and order.working:
                    out.append(order.as_dict())
        return out

    def open_entry(
        self,
        *,
        symbol: str,
        side: Side,
        mark_price: float,
        structure_type: str = "unknown",
        score: float = 0.0,
        now_ts: float | None = None,
        require_tp: bool | None = None,
    ) -> dict[str, Any]:
        """Open paper position with exchange-side-style conditional SL (+ optional TP).

        Returns ok=False if risk gates fail or protection cannot be attached.
        Default: no fixed TP when settings.use_fixed_take_profit is False
        (hold until opposite signal / flip-close).
        """
        now = float(time.time() if now_ts is None else now_ts)
        if require_tp is None:
            require_tp = bool(getattr(self.settings, "use_fixed_take_profit", False))
        # Sync open count into risk state
        self.state.open_positions = len(self.open_positions)
        self.state.open_margin_usdt = sum(p.margin_usdt for p in self.open_positions.values())
        self.state.open_notional_usdt = sum(p.notional_usdt for p in self.open_positions.values())

        risk = evaluate_entry_risk(
            settings=self.settings,
            state=self.state,
            mark_price=mark_price,
            now_ts=now,
            kill_switch_path=self.kill_switch_path,
            live=False,
        )
        if not risk.ok:
            return {"ok": False, "reason": risk.reason, "rejects": list(risk.rejects), "risk": risk.as_dict()}

        sizing = risk.sizing
        qty = float(sizing.get("quantity") or 0.0)
        if qty <= 0 or mark_price <= 0:
            return {"ok": False, "reason": "invalid_quantity", "rejects": ["invalid_quantity"]}

        notional = float(sizing["notional_usdt"])
        margin = float(sizing["margin_usdt"])
        leverage = int(sizing["leverage"])
        entry_fee = notional * float(self.taker_fee_rate)

        # Build protection first (do not book a naked position)
        close_side: Side = "SELL" if side == "BUY" else "BUY"
        sl_pct = float(getattr(self.settings, "stop_loss_pct", 1.0))
        tp_pct = float(getattr(self.settings, "take_profit_pct", 1.5))

        if side == "BUY":
            sl_trigger = mark_price * (1.0 - sl_pct / 100.0)
            tp_trigger = mark_price * (1.0 + tp_pct / 100.0)
        else:
            sl_trigger = mark_price * (1.0 + sl_pct / 100.0)
            tp_trigger = mark_price * (1.0 - tp_pct / 100.0)

        sl = ProtectiveOrder(
            algo_id=self._next_id("algo"),
            symbol=symbol,
            side=close_side,
            order_type="STOP_MARKET",
            trigger_price=float(sl_trigger),
            working=True,
        )
        tp = None
        if require_tp:
            tp = ProtectiveOrder(
                algo_id=self._next_id("algo"),
                symbol=symbol,
                side=close_side,
                order_type="TAKE_PROFIT_MARKET",
                trigger_price=float(tp_trigger),
                working=True,
            )

        if not sl.working or sl.trigger_price <= 0:
            return {"ok": False, "reason": "protection_failed", "rejects": ["sl_not_armed"]}

        pos = PaperPosition(
            position_id=self._next_id("pos"),
            symbol=symbol,
            side=side,
            quantity=qty,
            entry_price=float(mark_price),
            leverage=leverage,
            margin_usdt=margin,
            notional_usdt=notional,
            opened_at=now,
            structure_type=structure_type,
            score=float(score),
            stop_loss=sl,
            take_profit=tp,
            fees_paid_usdt=entry_fee,
        )
        if not pos.protected:
            return {"ok": False, "reason": "naked_position_refused", "rejects": ["missing_sl"]}

        # Book after protection attached
        self.open_positions[pos.position_id] = pos
        self.state.available_balance_usdt = float(self.state.available_balance_usdt) - margin - entry_fee
        self.state.open_positions = len(self.open_positions)
        self.state.open_margin_usdt = sum(p.margin_usdt for p in self.open_positions.values())
        self.state.open_notional_usdt = sum(p.notional_usdt for p in self.open_positions.values())
        self.state.note_equity(float(self.state.equity_usdt) - entry_fee)

        return {
            "ok": True,
            "reason": "paper_opened_protected",
            "position": pos.as_dict(),
            "open_algo_orders": self.open_algo_orders(),
        }

    def apply_funding(self, *, now_ts: float | None = None) -> list[dict[str, Any]]:
        """Apply a simple funding debit/credit to open notionals."""
        events: list[dict[str, Any]] = []
        rate = float(self.funding_rate_per_period)
        for pos in self.open_positions.values():
            # Longs pay positive funding in this simplified model
            pay = pos.notional_usdt * rate * (1.0 if pos.side == "BUY" else -1.0)
            pos.funding_paid_usdt += pay
            self.state.available_balance_usdt -= pay
            self.state.note_equity(float(self.state.equity_usdt) - pay)
            events.append({"position_id": pos.position_id, "funding_usdt": pay, "ts": now_ts})
        return events

    def on_mark_price(self, symbol: str, mark_price: float, *, now_ts: float | None = None) -> list[ClosedTrade]:
        """Trigger simulated algo SL/TP when mark crosses triggerPrice."""
        now = float(time.time() if now_ts is None else now_ts)
        closed: list[ClosedTrade] = []
        for pid, pos in list(self.open_positions.items()):
            if pos.symbol != symbol:
                continue
            hit: str | None = None
            exit_px = mark_price
            if pos.side == "BUY":
                if pos.stop_loss and pos.stop_loss.working and mark_price <= pos.stop_loss.trigger_price:
                    hit = "sl"
                    exit_px = pos.stop_loss.trigger_price
                elif pos.take_profit and pos.take_profit.working and mark_price >= pos.take_profit.trigger_price:
                    hit = "tp"
                    exit_px = pos.take_profit.trigger_price
            else:
                if pos.stop_loss and pos.stop_loss.working and mark_price >= pos.stop_loss.trigger_price:
                    hit = "sl"
                    exit_px = pos.stop_loss.trigger_price
                elif pos.take_profit and pos.take_profit.working and mark_price <= pos.take_profit.trigger_price:
                    hit = "tp"
                    exit_px = pos.take_profit.trigger_price
            if hit:
                closed.append(self._close(pos, exit_price=exit_px, reason=hit, now_ts=now))  # type: ignore[arg-type]
                del self.open_positions[pid]
        self.state.open_positions = len(self.open_positions)
        self.state.open_margin_usdt = sum(p.margin_usdt for p in self.open_positions.values())
        self.state.open_notional_usdt = sum(p.notional_usdt for p in self.open_positions.values())
        return closed

    def _close(
        self,
        pos: PaperPosition,
        *,
        exit_price: float,
        reason: str,
        now_ts: float,
    ) -> ClosedTrade:
        exit_fee = pos.notional_usdt * float(self.taker_fee_rate)
        if pos.side == "BUY":
            gross = (float(exit_price) - pos.entry_price) * pos.quantity
        else:
            gross = (pos.entry_price - float(exit_price)) * pos.quantity
        fees = pos.fees_paid_usdt + exit_fee
        funding = pos.funding_paid_usdt
        net = gross - fees - funding
        trade = ClosedTrade(
            position_id=pos.position_id,
            symbol=pos.symbol,
            side=pos.side,
            quantity=pos.quantity,
            entry_price=pos.entry_price,
            exit_price=float(exit_price),
            leverage=pos.leverage,
            margin_usdt=pos.margin_usdt,
            notional_usdt=pos.notional_usdt,
            opened_at=pos.opened_at,
            closed_at=now_ts,
            exit_reason=reason,  # type: ignore[arg-type]
            gross_pnl_usdt=gross,
            fees_usdt=fees,
            funding_usdt=funding,
            net_pnl_usdt=net,
            structure_type=pos.structure_type,
            score=pos.score,
            win=net > 0,
        )
        self.closed_trades.append(trade)
        # Return margin + net to available/equity
        self.state.available_balance_usdt += pos.margin_usdt + net
        self.state.daily_realized_pnl_usdt += net
        self.state.weekly_realized_pnl_usdt += net
        self.state.note_equity(float(self.state.equity_usdt) + net)
        apply_loss_streak(self.state, settings=self.settings, lost=net <= 0, now_ts=now_ts)
        if pos.stop_loss:
            pos.stop_loss.working = False
        if pos.take_profit:
            pos.take_profit.working = False
        return trade
