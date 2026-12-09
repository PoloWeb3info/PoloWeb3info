"""Execution Engine — paper placement now; live Binance blocked until Phase 8 yes."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.engine.paper_broker import PaperBroker
from ai_futures_pro.execution.safety import (
    DEFAULT_FILTERS,
    TradeExecutionSafety,
    parse_symbol_filters,
)


class ExecutionEngine:
    name = "execution_engine"

    def __init__(
        self,
        broker: PaperBroker,
        *,
        live_armed: bool = False,
        safety: TradeExecutionSafety | None = None,
        symbol_filters: dict[str, dict[str, Any]] | None = None,
    ):
        self.broker = broker
        self.live_armed = live_armed
        self.safety = safety or TradeExecutionSafety()
        self.symbol_filters = symbol_filters or {}

    def set_exchange_info(self, exchange_info: dict[str, Any]) -> None:
        """Cache per-symbol filters from Binance exchangeInfo."""
        for sym in exchange_info.get("symbols") or []:
            name = str(sym.get("symbol") or "")
            if not name:
                continue
            self.symbol_filters[name] = parse_symbol_filters(exchange_info, name)

    def filters_for(self, symbol: str) -> dict[str, Any]:
        cached = self.symbol_filters.get(symbol.upper()) or self.symbol_filters.get(symbol)
        if cached:
            return cached
        return parse_symbol_filters(None, symbol)

    def place(
        self,
        *,
        symbol: str,
        side: str,
        entry: float,
        stop: float,
        tps: list[dict],
        notional: float = 25.0,
        qty: float | None = None,
        mark_price: float | None = None,
        multi_tp: dict | None = None,
        stop_mgmt: dict | None = None,
        leverage: float | None = None,
    ) -> dict[str, Any]:
        if self.live_armed:
            return {
                "ok": False,
                "error": "live_blocked_until_phase8_explicit_yes",
                "engine": self.name,
                "confirmed": False,
                "assumed_success": False,
            }

        lev = float(leverage if leverage is not None else self.broker.leverage or 5.0)
        filt = self.filters_for(symbol)
        fill_qty = float(qty) if qty is not None else (notional / entry if entry else 0.0)
        required_margin = abs(entry * fill_qty) / max(1.0, lev)

        preflight = self.safety.preflight(
            symbol=symbol,
            side=side,
            price=entry,
            qty=fill_qty,
            notional=notional if notional else entry * fill_qty,
            mark_price=mark_price if mark_price is not None else entry,
            available_margin=self.broker.available_margin(),
            required_margin=required_margin,
            position_mode=self.broker.position_mode,
            leverage=lev,
            max_leverage=float(filt.get("max_leverage") or DEFAULT_FILTERS["max_leverage"]),
            filters=filt,
            existing_positions=self.broker.open_positions_dicts(),
            existing_orders=self.broker.working_orders(symbol),
        )
        if not preflight.get("ok"):
            return {
                "ok": False,
                "error": "execution_safety_blocked",
                "engine": self.name,
                "step": "6.5",
                "safety": preflight,
                "failed": preflight.get("failed"),
                "confirmed": False,
                "assumed_success": False,
                "mode": "paper",
            }

        q = preflight.get("quantized") or {}
        use_price = float(q.get("price") or entry)
        use_qty = float(q.get("qty") or fill_qty)
        use_notional = use_price * use_qty

        # Paper stand-in for exchange — only success after confirmation payload
        raw = self.broker.open_paper(
            symbol=symbol,
            side=side,
            entry=use_price,
            stop=stop,
            tps=tps,
            notional=use_notional,
            qty=use_qty,
            multi_tp=multi_tp,
            stop_mgmt=stop_mgmt,
            confirm=True,
        )
        ack = self.safety.acknowledge(
            preflight=preflight,
            exchange_response=raw.get("confirmation"),
        )
        result = {
            "engine": self.name,
            "mode": "paper",
            "step": "6.5",
            "safety": preflight,
            "confirmation": ack,
            "confirmed": bool(ack.get("confirmed")),
            "assumed_success": False,
            "ok": bool(ack.get("ok")),
        }
        if not ack.get("ok"):
            result["error"] = ack.get("error") or "awaiting_exchange_confirmation"
            return result
        result["position"] = raw.get("position")
        result["order_id"] = ack.get("order_id")
        return result
