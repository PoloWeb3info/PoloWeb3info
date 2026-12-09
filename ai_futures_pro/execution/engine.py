"""Execution Engine — paper placement now; live Binance blocked until Phase 8 yes."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.engine.paper_broker import PaperBroker


class ExecutionEngine:
    name = "execution_engine"

    def __init__(self, broker: PaperBroker, *, live_armed: bool = False):
        self.broker = broker
        self.live_armed = live_armed

    def place(
        self,
        *,
        symbol: str,
        side: str,
        entry: float,
        stop: float,
        tps: list[dict],
        notional: float = 25.0,
        multi_tp: dict | None = None,
        stop_mgmt: dict | None = None,
    ) -> dict[str, Any]:
        if self.live_armed:
            return {
                "ok": False,
                "error": "live_blocked_until_phase8_explicit_yes",
                "engine": self.name,
            }
        result = self.broker.open_paper(
            symbol=symbol,
            side=side,
            entry=entry,
            stop=stop,
            tps=tps,
            notional=notional,
            multi_tp=multi_tp,
            stop_mgmt=stop_mgmt,
        )
        result["engine"] = self.name
        result["mode"] = "paper"
        return result
