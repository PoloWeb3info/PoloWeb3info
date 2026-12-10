"""Execution Engine — paper by default; live Binance when armed + user yes + live orders."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.engine.paper_broker import PaperBroker
from ai_futures_pro.execution.safety import (
    DEFAULT_FILTERS,
    TradeExecutionSafety,
    format_to_step,
    parse_symbol_filters,
)
from ai_futures_pro.market_data.binance_private import BinancePrivateClient


class ExecutionEngine:
    name = "execution_engine"

    def __init__(
        self,
        broker: PaperBroker,
        *,
        live_armed: bool = False,
        live_orders_enabled: bool = False,
        user_live_yes: bool = False,
        private_client: BinancePrivateClient | None = None,
        safety: TradeExecutionSafety | None = None,
        symbol_filters: dict[str, dict[str, Any]] | None = None,
        exchange_info_fn: Any | None = None,
    ):
        self.broker = broker
        self.live_armed = live_armed
        self.live_orders_enabled = bool(live_orders_enabled)
        self.user_live_yes = bool(user_live_yes)
        self.private = private_client
        self.safety = safety or TradeExecutionSafety()
        self.symbol_filters = symbol_filters or {}
        self.exchange_info_fn = exchange_info_fn

    def set_exchange_info(self, exchange_info: dict[str, Any]) -> None:
        """Cache per-symbol filters from Binance exchangeInfo."""
        for sym in exchange_info.get("symbols") or []:
            name = str(sym.get("symbol") or "")
            if not name:
                continue
            self.symbol_filters[name.upper()] = parse_symbol_filters(exchange_info, name)

    def refresh_exchange_filters(self) -> bool:
        """Best-effort reload of exchangeInfo into the filter cache."""
        if not callable(self.exchange_info_fn):
            return False
        try:
            info = self.exchange_info_fn() or {}
        except Exception:  # noqa: BLE001
            return False
        if not (info.get("symbols") or []):
            return False
        self.set_exchange_info(info)
        return True

    def filters_for(self, symbol: str, *, require_exchange: bool = False) -> dict[str, Any]:
        key = symbol.upper()
        cached = self.symbol_filters.get(key) or self.symbol_filters.get(symbol)
        if cached and cached.get("source") == "exchangeInfo":
            return cached
        # Cold cache / startup during fapi ban — refresh once before live place
        if require_exchange or not cached or cached.get("source") != "exchangeInfo":
            if self.refresh_exchange_filters():
                cached = self.symbol_filters.get(key) or self.symbol_filters.get(symbol)
        if cached:
            return cached
        return parse_symbol_filters(None, symbol)

    def place_live_brackets(
        self,
        *,
        symbol: str,
        side: str,
        qty: float,
        stop: float,
        tps: list[dict[str, Any]] | None,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Attach reduce-only SL + TP ladder via Binance Algo Order API."""
        if self.private is None or not self.private.configured:
            return {"ok": False, "error": "private_client_missing", "orders": []}
        filt = filters or self.filters_for(symbol, require_exchange=True)
        tick = float(filt.get("tick_size") or DEFAULT_FILTERS["tick_size"])
        step = float(
            filt.get("market_step_size")
            or filt.get("step_size")
            or DEFAULT_FILTERS["step_size"]
        )
        qp = filt.get("quantity_precision")
        pp = filt.get("price_precision")
        close_side = "SELL" if str(side).upper() == "LONG" else "BUY"
        qty_total = float(
            format_to_step(
                qty,
                step,
                precision=int(qp) if qp is not None else None,
            )
        )
        placed: list[dict[str, Any]] = []
        errors: list[str] = []

        def _algo(order_type: str, trigger: float, quantity: float) -> dict[str, Any]:
            return self.private.place_algo_order(
                algoType="CONDITIONAL",
                symbol=symbol.upper(),
                side=close_side,
                type=order_type,
                triggerPrice=format_to_step(
                    trigger,
                    tick,
                    precision=int(pp) if pp is not None else None,
                ),
                quantity=format_to_step(
                    quantity,
                    step,
                    precision=int(qp) if qp is not None else None,
                ),
                reduceOnly="true",
                workingType="MARK_PRICE",
            )

        if stop and qty_total > 0:
            try:
                sl = _algo("STOP_MARKET", float(stop), qty_total)
                placed.append(
                    {
                        "kind": "stop",
                        "algoId": sl.get("algoId"),
                        "triggerPrice": sl.get("triggerPrice"),
                        "quantity": sl.get("quantity"),
                        "orderType": sl.get("orderType") or "STOP_MARKET",
                    }
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"stop:{exc}")

        remain = qty_total
        tp_rows = list(tps or [])
        for i, row in enumerate(tp_rows):
            px = float(row.get("price") or 0)
            pct = float(row.get("close_pct") or row.get("exit_pct") or 0)
            if px <= 0 or pct <= 0 or remain <= 0:
                continue
            if i == len(tp_rows) - 1:
                q = remain
            else:
                q = float(
                    format_to_step(
                        qty_total * (pct / 100.0),
                        step,
                        precision=int(qp) if qp is not None else None,
                    )
                )
                remain = float(
                    format_to_step(
                        max(0.0, remain - q),
                        step,
                        precision=int(qp) if qp is not None else None,
                    )
                )
            if q <= 0:
                continue
            try:
                tp = _algo("TAKE_PROFIT_MARKET", px, q)
                placed.append(
                    {
                        "kind": "take_profit",
                        "label": row.get("label"),
                        "algoId": tp.get("algoId"),
                        "triggerPrice": tp.get("triggerPrice"),
                        "quantity": tp.get("quantity"),
                        "orderType": tp.get("orderType") or "TAKE_PROFIT_MARKET",
                    }
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"tp:{row.get('label') or i}:{exc}")

        return {
            "ok": bool(placed) and not errors,
            "partial_ok": bool(placed),
            "orders": placed,
            "errors": errors,
            "endpoint": "/fapi/v1/algoOrder",
            "rule": "live_sl_tp_via_algo_conditional_orders",
        }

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
        live_now = (
            self.live_armed
            and self.live_orders_enabled
            and self.user_live_yes
            and self.private is not None
            and self.private.configured
        )
        if self.live_armed and not live_now:
            return {
                "ok": False,
                "error": "live_armed_but_orders_not_enabled",
                "engine": self.name,
                "requires": [
                    "BOT_USER_LIVE_YES=true",
                    "BOT_LIVE_ORDERS=true",
                    "binance_api_keys",
                ],
                "confirmed": False,
                "assumed_success": False,
            }

        lev = float(leverage if leverage is not None else self.broker.leverage or 5.0)
        filt = self.filters_for(symbol, require_exchange=live_now)
        if live_now and filt.get("source") != "exchangeInfo":
            return {
                "ok": False,
                "error": "exchange_filters_unavailable",
                "engine": self.name,
                "mode": "live",
                "confirmed": False,
                "assumed_success": False,
                "note": "Refuse live place on default tick/lot — prevents precision rejects",
            }
        fill_qty = float(qty) if qty is not None else (notional / entry if entry else 0.0)
        required_margin = abs(entry * fill_qty) / max(1.0, lev)
        avail = (
            float(self.broker.available_margin())
            if not live_now
            else None
        )
        if live_now:
            try:
                acct = self.private.account()
                avail = float(acct.get("availableBalance") or 0)
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "error": f"live_account_fetch_failed:{exc}",
                    "engine": self.name,
                    "assumed_success": False,
                }

        existing_positions = (
            self.broker.open_positions_dicts()
            if not live_now
            else [
                {
                    "symbol": p.get("symbol"),
                    "qty": abs(float(p.get("positionAmt") or 0)),
                    "side": (
                        "LONG"
                        if float(p.get("positionAmt") or 0) > 0
                        else "SHORT"
                    ),
                }
                for p in (self.private.position_risk() if self.private else [])
                if abs(float(p.get("positionAmt") or 0)) > 0
            ]
        )
        existing_orders = (
            self.broker.working_orders(symbol)
            if not live_now
            else (self.private.open_orders(symbol) if self.private else [])
        )

        preflight = self.safety.preflight(
            symbol=symbol,
            side=side,
            price=entry,
            qty=fill_qty,
            notional=notional if notional else entry * fill_qty,
            mark_price=mark_price if mark_price is not None else entry,
            available_margin=float(avail or 0),
            required_margin=required_margin,
            position_mode=self.broker.position_mode,
            leverage=lev,
            max_leverage=float(filt.get("max_leverage") or DEFAULT_FILTERS["max_leverage"]),
            filters=filt,
            existing_positions=existing_positions,
            existing_orders=existing_orders,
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
                "mode": "live" if live_now else "paper",
            }

        q = preflight.get("quantized") or {}
        use_price = float(q.get("price") or entry)
        use_qty = float(q.get("qty") or fill_qty)
        use_notional = use_price * use_qty
        qty_str = str(
            q.get("qty_str")
            or format_to_step(
                use_qty,
                float(filt.get("market_step_size") or filt.get("step_size") or 0.001),
                precision=(
                    int(filt["quantity_precision"])
                    if filt.get("quantity_precision") is not None
                    else None
                ),
            )
        )

        if live_now:
            order_side = "BUY" if str(side).upper() == "LONG" else "SELL"
            try:
                exchange_order = self.private.place_order(
                    symbol=symbol.upper(),
                    side=order_side,
                    type="MARKET",
                    quantity=qty_str,
                    newOrderRespType="RESULT",
                )
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "error": f"live_order_rejected:{exc}",
                    "engine": self.name,
                    "mode": "live",
                    "safety": preflight,
                    "assumed_success": False,
                    "confirmed": False,
                }
            status = str(exchange_order.get("status") or "").upper()
            filled_qty = float(exchange_order.get("executedQty") or 0)
            live_confirmed = status in {"FILLED", "PARTIALLY_FILLED"} and (
                filled_qty > 0 or bool(exchange_order.get("orderId"))
            )
            avg_px = float(exchange_order.get("avgPrice") or 0) or use_price
            if live_confirmed and filled_qty <= 0:
                filled_qty = use_qty
            ack = self.safety.acknowledge(
                preflight=preflight,
                exchange_response={
                    "ok": True,
                    "confirmed": live_confirmed,
                    "orderId": exchange_order.get("orderId"),
                    "order_id": exchange_order.get("orderId"),
                    "status": exchange_order.get("status"),
                    "avgPrice": exchange_order.get("avgPrice"),
                    "executedQty": exchange_order.get("executedQty"),
                    "raw": exchange_order,
                },
            )
            brackets: dict[str, Any] = {"ok": False, "skipped": True}
            if ack.get("ok") and live_confirmed:
                brackets = self.place_live_brackets(
                    symbol=symbol,
                    side=side,
                    qty=filled_qty or use_qty,
                    stop=float(stop),
                    tps=list(tps or []),
                    filters=filt,
                )
            position = {
                "id": f"live-{exchange_order.get('orderId')}",
                "symbol": symbol.upper(),
                "side": str(side).upper(),
                "qty": filled_qty or use_qty,
                "entry": avg_px,
                "stop": float(stop),
                "status": "open" if live_confirmed else "unknown",
                "mode": "live",
                "order_id": exchange_order.get("orderId"),
            }
            return {
                "engine": self.name,
                "mode": "live",
                "step": "6.5",
                "safety": preflight,
                "confirmation": ack,
                "confirmed": bool(ack.get("confirmed")),
                "assumed_success": False,
                "ok": bool(ack.get("ok")),
                "order_id": exchange_order.get("orderId"),
                "exchange_order": {
                    "orderId": exchange_order.get("orderId"),
                    "status": exchange_order.get("status"),
                    "avgPrice": exchange_order.get("avgPrice"),
                    "executedQty": exchange_order.get("executedQty"),
                    "symbol": exchange_order.get("symbol"),
                    "side": exchange_order.get("side"),
                },
                "position": position if live_confirmed else None,
                "live_brackets": brackets,
                "stop": stop,
                "take_profits": tps,
                "multi_tp": multi_tp,
                "stop_mgmt": stop_mgmt,
                "error": None if ack.get("ok") else (ack.get("error") or "live_ack_failed"),
            }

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
