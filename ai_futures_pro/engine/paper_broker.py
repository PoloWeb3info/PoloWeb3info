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
        )
        self.positions.append(pos)
        rec = {"event": "paper_open", "position": asdict(pos)}
        self.journal.append(rec)
        return {"ok": True, "position": asdict(pos)}
