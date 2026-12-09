"""Position Manager — SL/TP monitoring on mark interval (not full analysis)."""

from __future__ import annotations

import time
from typing import Any, Callable

from ai_futures_pro.engine.paper_broker import PaperBroker, PaperPosition


class PositionManager:
    name = "position_manager"

    def __init__(
        self,
        broker: PaperBroker,
        mark_fn: Callable[[str], float | None],
    ):
        self.broker = broker
        self.mark_fn = mark_fn
        self.last_check_ts: float | None = None
        self.events: list[dict[str, Any]] = []

    def check_exits(self) -> list[dict[str, Any]]:
        """Lightweight mark vs SL/TP — does not recompute indicators."""
        fired: list[dict[str, Any]] = []
        for pos in list(self.broker.positions):
            if pos.status != "open":
                continue
            mark = self.mark_fn(pos.symbol)
            if mark is None:
                continue
            hit = self._hit(pos, mark)
            if hit:
                pos.status = "closed"
                pos.realized_pnl = self._pnl(pos, mark)
                ev = {
                    "event": hit,
                    "position_id": pos.id,
                    "symbol": pos.symbol,
                    "mark": mark,
                    "pnl": pos.realized_pnl,
                    "ts": time.time(),
                }
                self.broker.journal.append(ev)
                self.events.append(ev)
                fired.append(ev)
        self.last_check_ts = time.time()
        return fired

    def _hit(self, pos: PaperPosition, mark: float) -> str | None:
        if pos.side == "LONG":
            if mark <= pos.stop:
                return "stop_loss"
            for tp in pos.tps:
                if mark >= float(tp.get("price") or 0):
                    return f"take_profit:{tp.get('label')}"
        else:
            if mark >= pos.stop:
                return "stop_loss"
            for tp in pos.tps:
                if mark <= float(tp.get("price") or 1e18):
                    return f"take_profit:{tp.get('label')}"
        return None

    def _pnl(self, pos: PaperPosition, mark: float) -> float:
        sign = 1 if pos.side == "LONG" else -1
        return round((mark - pos.entry) * pos.qty * sign, 4)

    def snapshot(self) -> dict[str, Any]:
        return {
            "last_check_ts": self.last_check_ts,
            "events_tail": self.events[-20:],
            "open": sum(1 for p in self.broker.positions if p.status == "open"),
        }
