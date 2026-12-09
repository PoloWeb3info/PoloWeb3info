"""Position Manager — SL/TP monitoring on mark interval (not full analysis)."""

from __future__ import annotations

import time
from typing import Any, Callable

from ai_futures_pro.engine.paper_broker import PaperBroker, PaperPosition
from ai_futures_pro.execution.multi_tp import MultiTPEngine
from ai_futures_pro.execution.stop_loss import StopLossManager


class PositionManager:
    name = "position_manager"

    def __init__(
        self,
        broker: PaperBroker,
        mark_fn: Callable[[str], float | None],
        multi_tp: MultiTPEngine | None = None,
        stop_loss: StopLossManager | None = None,
    ):
        self.broker = broker
        self.mark_fn = mark_fn
        self.multi_tp = multi_tp or MultiTPEngine()
        self.stop_loss = stop_loss or StopLossManager()
        self.last_check_ts: float | None = None
        self.events: list[dict[str, Any]] = []

    def check_exits(self) -> list[dict[str, Any]]:
        """Mark path: synced SL/emergency (6.4) → partial TP (6.3) → refresh trail/BE."""
        fired: list[dict[str, Any]] = []
        for pos in list(self.broker.positions):
            if pos.status != "open":
                continue
            mark = self.mark_fn(pos.symbol)
            if mark is None:
                continue

            sl_plan = self._ensure_stop_mgmt(pos)
            # 1) Exit against last synced protective / emergency stop (no trail refresh yet)
            exit_hit = self.stop_loss.check_exit(sl_plan, mark=mark)
            if exit_hit is not None:
                if exit_hit.get("ok"):
                    close_qty = float(exit_hit.get("closed_qty") or pos.qty)
                    pnl = self._pnl(pos, mark, close_qty)
                    applied = self.broker.apply_partial_close(
                        pos.id,
                        closed_qty=close_qty,
                        fill_price=mark,
                        realized_pnl_delta=pnl,
                        new_stop=float(exit_hit.get("stop_price") or pos.stop),
                        multi_tp=pos.multi_tp,
                        stop_mgmt=exit_hit.get("plan"),
                        close_all=True,
                    )
                    ev = {
                        "event": exit_hit.get("event") or "stop_loss",
                        "step": "6.4",
                        "rule": exit_hit.get("rule"),
                        "position_id": pos.id,
                        "symbol": pos.symbol,
                        "mark": mark,
                        "pnl": (applied.get("position") or {}).get("realized_pnl", pnl),
                        "closed_qty": close_qty,
                        "remaining_qty": 0.0,
                        "order_id": exit_hit.get("order_id"),
                        "order_sync": exit_hit.get("order_sync"),
                        "double_close_prevented": True,
                        "ts": time.time(),
                    }
                    self.events.append(ev)
                    fired.append(ev)
                else:
                    ev = {
                        "event": "stop_close_rejected_sync",
                        "step": "6.4",
                        "rule": exit_hit.get("rule"),
                        "position_id": pos.id,
                        "symbol": pos.symbol,
                        "mark": mark,
                        "error": exit_hit.get("error"),
                        "order_sync": exit_hit.get("sync") or exit_hit.get("order_sync"),
                        "double_close_prevented": True,
                        "ts": time.time(),
                    }
                    self.events.append(ev)
                    fired.append(ev)
                continue

            # 2) Multi-TP partials (may move SL to BE / prior TP)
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

            while True:
                result = self.multi_tp.check_mark(plan, mark)
                if not result or not result.get("ok"):
                    break
                plan = result["plan"]
                if pos.stop_mgmt is not None:
                    sm = dict(pos.stop_mgmt)
                    sm["effective_stop"] = float(result["stop_loss"])
                    sm["quantity"] = float(result.get("remaining_qty") or 0.0)
                    # Honor TP-driven BE: seed structural/atr validated to at least new stop
                    sm["initial_structural_sl"] = self._more_protective(
                        pos.side,
                        float(sm.get("initial_structural_sl") or result["stop_loss"]),
                        float(result["stop_loss"]),
                    )
                    if isinstance(sm.get("atr_validation"), dict):
                        sm["atr_validation"] = dict(sm["atr_validation"])
                        sm["atr_validation"]["validated_stop"] = self._more_protective(
                            pos.side,
                            float(
                                sm["atr_validation"].get("validated_stop")
                                or result["stop_loss"]
                            ),
                            float(result["stop_loss"]),
                        )
                    sync = self.stop_loss.sync.sync_stop_order(
                        str(sm.get("position_id") or pos.id),
                        stop_price=float(result["stop_loss"]),
                        quantity=float(result.get("remaining_qty") or 0.0),
                        reason=f"tp_adjust:{result.get('label')}",
                    )
                    sm["protective_order"] = sync.get("order") or sm.get("protective_order")
                    sm["order_sync"] = sync.get("sync") or sm.get("order_sync")
                    pos.stop_mgmt = sm
                    sl_plan = sm
                applied = self.broker.apply_partial_close(
                    pos.id,
                    closed_qty=float(result["closed_qty"]),
                    fill_price=float(result["fill_price"]),
                    realized_pnl_delta=float(result["realized_pnl_delta"]),
                    new_stop=float(result["stop_loss"]),
                    multi_tp=plan,
                    stop_mgmt=pos.stop_mgmt,
                    close_all=bool(result.get("closed")),
                )
                if pos.stop_mgmt and result.get("remaining_qty") is not None:
                    pid = str(pos.stop_mgmt.get("position_id") or pos.id)
                    self.stop_loss.sync.set_open_qty(
                        pid, float(result["remaining_qty"])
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

            if pos.status != "open":
                continue

            # 3) After TP: refresh BE / trailing / protective sync for next marks
            sl_plan = pos.stop_mgmt or sl_plan
            sl_plan["quantity"] = pos.qty
            refreshed = self.stop_loss.update_mark(sl_plan, mark=mark)
            sl_plan = refreshed["plan"]
            pos.stop_mgmt = sl_plan
            pos.stop = float(sl_plan.get("effective_stop") or pos.stop)
            if pos.multi_tp is not None:
                pos.multi_tp = dict(pos.multi_tp)
                pos.multi_tp["stop_loss"] = pos.stop

        self.last_check_ts = time.time()
        return fired

    def _more_protective(self, side: str, a: float, b: float) -> float:
        if (side or "LONG").upper() == "LONG":
            return max(a, b)
        return min(a, b)

    def _ensure_stop_mgmt(self, pos: PaperPosition) -> dict[str, Any]:
        if pos.stop_mgmt:
            plan = dict(pos.stop_mgmt)
            plan["quantity"] = pos.qty
            plan["position_id"] = plan.get("position_id") or pos.id
            return plan
        atr = (
            abs(pos.entry - pos.stop) / 1.2
            if abs(pos.entry - pos.stop)
            else abs(pos.entry) * 0.01
        )
        plan = self.stop_loss.build_plan(
            side=pos.side,
            entry=pos.entry,
            structural_stop=pos.stop,
            atr=atr,
            quantity=pos.qty,
            symbol=pos.symbol,
            position_id=pos.id,
        )
        pos.stop_mgmt = plan
        return plan

    def _pnl(self, pos: PaperPosition, mark: float, qty: float) -> float:
        sign = 1 if pos.side == "LONG" else -1
        return round((mark - pos.entry) * qty * sign, 6)

    def snapshot(self) -> dict[str, Any]:
        return {
            "last_check_ts": self.last_check_ts,
            "events_tail": self.events[-20:],
            "open": sum(1 for p in self.broker.positions if p.status == "open"),
            "multi_tp_engine": self.multi_tp.name,
            "stop_loss_engine": self.stop_loss.name,
            "order_sync_positions": len(self.stop_loss.sync.snapshot()),
            "step": "6.4",
        }
