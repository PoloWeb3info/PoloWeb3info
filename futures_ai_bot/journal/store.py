"""Simple journal store (in-memory + optional JSONL append)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from futures_ai_bot.execution.models import ClosedTrade
from futures_ai_bot.journal.metrics import JournalMetrics, compute_metrics


@dataclass
class TradeJournal:
    trades: list[ClosedTrade] = field(default_factory=list)
    path: Path | None = None
    starting_equity: float = 100.0

    def record(self, trade: ClosedTrade) -> None:
        self.trades.append(trade)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(trade.as_dict(), sort_keys=True) + "\n")

    def extend_from_broker_closed(self, closed: list[ClosedTrade]) -> None:
        for t in closed:
            self.record(t)

    def metrics(self) -> JournalMetrics:
        return compute_metrics(self.trades, starting_equity=self.starting_equity)

    def as_dict(self) -> dict[str, Any]:
        m = self.metrics()
        return {
            "trades": [t.as_dict() for t in self.trades],
            "metrics": m.as_dict(),
            "honesty": (
                "Fee-net expectancy / PF / drawdown only — not a profitability promise."
            ),
        }
