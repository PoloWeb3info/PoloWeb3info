"""Paper broker — no live orders. Trading enabled flag hard-blocks live."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class PaperPosition:
    id: str
    symbol: str
    side: str
    qty: float
    entry: float
    stop: float
    tps: list[dict]
    opened_at: float
    status: str = "open"
    realized_pnl: float = 0.0
    initial_qty: float = 0.0
    multi_tp: dict[str, Any] | None = None
    stop_mgmt: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.initial_qty:
            self.initial_qty = self.qty


@dataclass
class PaperBroker:
    capital: float
    trading_enabled: bool = False
    paper_mode: bool = True
    positions: list[PaperPosition] = field(default_factory=list)
    journal: list[dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        return {
            "capital": self.capital,
            "paper_mode": self.paper_mode,
            "trading_enabled": self.trading_enabled,
            "open_positions": [asdict(p) for p in self.positions if p.status == "open"],
            "journal_tail": self.journal[-20:],
        }

    def open_paper(
        self,
        symbol: str,
        side: str,
        entry: float,
        stop: float,
        tps: list[dict],
        notional: float = 25.0,
        multi_tp: dict[str, Any] | None = None,
        stop_mgmt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.trading_enabled and not self.paper_mode:
            return {"ok": False, "error": "live_blocked_until_phase8"}
        if not self.paper_mode:
            return {"ok": False, "error": "paper_mode_required"}
        qty = notional / entry if entry else 0.0
        pos = PaperPosition(
            id=str(uuid.uuid4())[:8],
            symbol=symbol,
            side=side,
            qty=qty,
            entry=entry,
            stop=stop,
            tps=tps,
            opened_at=time.time(),
            initial_qty=qty,
            multi_tp=multi_tp,
            stop_mgmt=stop_mgmt,
        )
        self.positions.append(pos)
        rec = {"event": "paper_open", "position": asdict(pos)}
        self.journal.append(rec)
        return {"ok": True, "position": asdict(pos)}

    def apply_partial_close(
        self,
        position_id: str,
        *,
        closed_qty: float,
        fill_price: float,
        realized_pnl_delta: float,
        new_stop: float | None = None,
        multi_tp: dict[str, Any] | None = None,
        stop_mgmt: dict[str, Any] | None = None,
        close_all: bool = False,
    ) -> dict[str, Any]:
        pos = next((p for p in self.positions if p.id == position_id), None)
        if pos is None:
            return {"ok": False, "error": "position_not_found"}
        if pos.status != "open":
            return {"ok": False, "error": "position_not_open"}

        pos.qty = max(0.0, pos.qty - float(closed_qty))
        pos.realized_pnl = round(pos.realized_pnl + float(realized_pnl_delta), 6)
        if new_stop is not None:
            pos.stop = float(new_stop)
        if multi_tp is not None:
            pos.multi_tp = multi_tp
            # Keep tps list in sync with multi_tp targets for UI
            pos.tps = [
                {
                    "label": t.get("label"),
                    "price": t.get("price"),
                    "close_pct": t.get("exit_pct"),
                    "status": t.get("status"),
                }
                for t in (multi_tp.get("targets") or [])
            ]
        if stop_mgmt is not None:
            pos.stop_mgmt = stop_mgmt
            if stop_mgmt.get("effective_stop") is not None and new_stop is None:
                pos.stop = float(stop_mgmt["effective_stop"])
        if close_all or pos.qty <= 1e-12:
            pos.qty = 0.0
            pos.status = "closed"
        rec = {
            "event": "paper_partial_close" if pos.status == "open" else "paper_close",
            "position_id": pos.id,
            "closed_qty": closed_qty,
            "fill_price": fill_price,
            "realized_pnl_delta": realized_pnl_delta,
            "realized_pnl": pos.realized_pnl,
            "remaining_qty": pos.qty,
            "stop": pos.stop,
            "status": pos.status,
        }
        self.journal.append(rec)
        return {"ok": True, "position": asdict(pos), "journal": rec}
