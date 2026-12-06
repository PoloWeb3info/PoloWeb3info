"""Trade Monitoring Engine (Backend Engine B.11)."""

from __future__ import annotations

import time
from typing import Any

from spot_ta_bot.modules.execution.engine import ExecutionEngine


class TradeMonitoringEngine:
    name = "Trade Monitoring Engine"
    engine_id = "trade_monitor_engine"

    def __init__(self, execution: ExecutionEngine) -> None:
        self.execution = execution

    def monitor(self, price: float, *, symbol: str | None = None) -> dict[str, Any]:
        self.execution.mark(price, symbol=symbol)
        # Trigger SL/TP exits while monitoring so §11 Step 8 can complete the cycle.
        # Symbol is required for multi-pair — never apply another pair's mark to this position.
        exit_event = self.execution.manage_exits(price, symbol=symbol)
        if exit_event and exit_event.get("executed"):
            # Cancel resting protective orders after close
            self.execution.cancel_pending_orders(kinds=("stop_loss", "take_profit"))
            fill = exit_event.get("fill") or {}
            return {
                "engine": self.engine_id,
                "ok": True,
                "has_position": False,
                "closed": True,
                "price": price,
                "exit_fill": fill,
                "exit_event": exit_event,
                "alerts": ["position_closed"],
            }

        pos = self.execution.portfolio.position
        if not pos:
            return {
                "engine": self.engine_id,
                "ok": True,
                "has_position": False,
                "price": price,
                "alerts": [],
            }

        # §12 trailing / break-even / partial TP while position is open
        stop_mgmt: dict[str, Any] | None = None
        try:
            from spot_ta_bot.modules.stop_take import manage_open_stops

            plan = (getattr(pos, "protection_meta", None) or {}).get("plan")
            stop_mgmt = manage_open_stops(
                execution=self.execution, plan=plan, mark_price=float(price)
            )
            pos = self.execution.portfolio.position
            if pos is None:
                return {
                    "engine": self.engine_id,
                    "ok": True,
                    "has_position": False,
                    "closed": bool((stop_mgmt or {}).get("actions")),
                    "price": price,
                    "stop_take_management": stop_mgmt,
                    "alerts": list((stop_mgmt or {}).get("actions") or []),
                }
        except Exception as exc:  # noqa: BLE001
            stop_mgmt = {"ok": False, "error": str(exc)}

        u_pnl = (price - pos.entry_px) * pos.qty
        u_bps = (price / pos.entry_px - 1.0) * 10_000 if pos.entry_px else 0.0
        dist_sl_bps = (price / pos.stop_px - 1.0) * 10_000 if pos.stop_px else None
        dist_tp_bps = (pos.take_px / price - 1.0) * 10_000 if pos.take_px and price else None
        alerts: list[str] = []
        if u_bps <= -50:
            alerts.append("approaching_stop_zone")
        if u_bps >= 100:
            alerts.append("profit_running")
        if stop_mgmt and stop_mgmt.get("actions"):
            alerts.extend(str(a) for a in stop_mgmt["actions"])
        hold_sec = time.time() - pos.opened_at
        return {
            "engine": self.engine_id,
            "ok": True,
            "has_position": True,
            "price": price,
            "entry_px": pos.entry_px,
            "stop_px": pos.stop_px,
            "take_px": pos.take_px,
            "unrealized_pnl_usdt": u_pnl,
            "unrealized_bps": u_bps,
            "dist_sl_bps": dist_sl_bps,
            "dist_tp_bps": dist_tp_bps,
            "hold_sec": hold_sec,
            "alerts": alerts,
            "stop_take_management": stop_mgmt,
            "spot_only": True,
            "never_open_short": True,
        }
