"""Position Manager — SL/TP monitoring on mark interval (not full analysis)."""

from __future__ import annotations

import time
from typing import Any, Callable

from ai_futures_pro.engine.paper_broker import PaperBroker, PaperPosition
from ai_futures_pro.execution.multi_tp import MultiTPEngine


class PositionManager:
    name = "position_manager"

    def __init__(
        self,
        broker: PaperBroker,
        mark_fn: Callable[[str], float | None],
        multi_tp: MultiTPEngine | None = None,
    ):
        self.broker = broker
        self.mark_fn = mark_fn
        self.multi_tp = multi_tp or MultiTPEngine()
        self.last_check_ts: float | None = None
        self.events: list[dict[str, Any]] = []

    def check_exits(self) -> list[dict[str, Any]]:
        """Lightweight mark vs SL/TP — partial TP via Multi-TP Engine (Step 6.3)."""
        fired: list[dict[str, Any]] = []
        for pos in list(self.broker.positions):
            if pos.status != "open":
                continue
            mark = self.mark_fn(pos.symbol)
            if mark is None:
                continue

            # Stop loss on remaining qty first
            if self._stop_hit(pos, mark):
                close_qty = pos.qty
                pnl = self._pnl(pos, mark, close_qty)
                applied = self.broker.apply_partial_close(
                    pos.id,
                    closed_qty=close_qty,
                    fill_price=mark,
                    realized_pnl_delta=pnl,
                    close_all=True,
                    multi_tp=pos.multi_tp,
                )
                ev = {
                    "event": "stop_loss",
                    "step": "6.3",
                    "position_id": pos.id,
                    "symbol": pos.symbol,
                    "mark": mark,
                    "pnl": (applied.get("position") or {}).get("realized_pnl", pnl),
                    "closed_qty": close_qty,
                    "remaining_qty": 0.0,
                    "ts": time.time(),
                }
                self.broker.journal.append(ev)
                self.events.append(ev)
                fired.append(ev)
                continue

            # Multi-TP: may hit multiple levels if mark gaps through
            plan = pos.multi_tp
            if plan is None:
                plan = self.multi_tp.build_plan(
                    side=pos.side,
                    entry=pos.entry,
                    stop_loss=pos.stop,
                    quantity=pos.initial_qty or pos.qty,
                    take_profits=list(pos.tps or []),
                    symbol=pos.symbol,
                )
                plan["remaining_qty"] = pos.qty
                pos.multi_tp = plan

            # Process sequential TP hits while mark still qualifies
            while True:
                result = self.multi_tp.check_mark(plan, mark)
                if not result or not result.get("ok"):
                    break
                plan = result["plan"]
                applied = self.broker.apply_partial_close(
                    pos.id,
                    closed_qty=float(result["closed_qty"]),
                    fill_price=float(result["fill_price"]),
                    realized_pnl_delta=float(result["realized_pnl_delta"]),
                    new_stop=float(result["stop_loss"]),
                    multi_tp=plan,
                    close_all=bool(result.get("closed")),
                )
                ev = {
                    "event": result.get("event") or "partial_take_profit",
                    "step": "6.3",
                    "label": result.get("label"),
                    "position_id": pos.id,
                    "symbol": pos.symbol,
                    "mark": mark,
                    "closed_qty": result.get("closed_qty"),
                    "realized_pnl_delta": result.get("realized_pnl_delta"),
                    "realized_pnl": result.get("realized_pnl"),
                    "remaining_qty": result.get("remaining_qty"),
                    "remaining_risk_usdt": result.get("remaining_risk_usdt"),
                    "stop_loss": result.get("stop_loss"),
                    "stop_adjusted": result.get("stop_adjusted"),
                    "actions": result.get("actions"),
                    "position": applied.get("position"),
                    "ts": time.time(),
                }
                self.events.append(ev)
                fired.append(ev)
                if result.get("closed") or pos.status != "open":
                    break

        self.last_check_ts = time.time()
        return fired

    def _stop_hit(self, pos: PaperPosition, mark: float) -> bool:
        if pos.side == "LONG":
            return mark <= pos.stop
        return mark >= pos.stop

    def _pnl(self, pos: PaperPosition, mark: float, qty: float) -> float:
        sign = 1 if pos.side == "LONG" else -1
        return round((mark - pos.entry) * qty * sign, 6)

    def snapshot(self) -> dict[str, Any]:
        return {
            "last_check_ts": self.last_check_ts,
            "events_tail": self.events[-20:],
            "open": sum(1 for p in self.broker.positions if p.status == "open"),
            "multi_tp_engine": self.multi_tp.name,
            "step": "6.3",
        }
