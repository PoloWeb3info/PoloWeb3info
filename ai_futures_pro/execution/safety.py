"""Step 6.5 — Trade Execution Safety.

Order পাঠানোর আগে যাচাই:
- Available Margin
- Position Mode
- Leverage
- Tick Size
- Lot Size
- Minimum Notional
- Slippage
- Existing Position
- Existing Orders

Exchange থেকে Order Confirmation না পাওয়া পর্যন্ত
Bot কোনো Order সফল হয়েছে বলে ধরে নেবে না।
"""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Any


SAFETY_CHECKS = (
    "available_margin",
    "position_mode",
    "leverage",
    "tick_size",
    "lot_size",
    "minimum_notional",
    "slippage",
    "existing_position",
    "existing_orders",
)

# Paper / fallback filters when exchangeInfo not loaded
DEFAULT_FILTERS = {
    "tick_size": 0.01,
    "step_size": 0.001,
    "market_step_size": 0.001,
    "min_qty": 0.001,
    "min_notional": 5.0,
    "max_leverage": 20.0,
    "quantity_precision": None,
    "price_precision": None,
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _decimals(step: float) -> int:
    s = f"{step:.12f}".rstrip("0")
    if "." not in s:
        return 0
    return len(s.split(".")[1])


def round_down_to_step(value: float, step: float) -> float:
    step = _f(step)
    if step <= 0:
        return _f(value)
    # Avoid float drift via Decimal (float*step can leave extra precision)
    q = Decimal(str(_f(value)))
    s = Decimal(str(step))
    scaled = (q / s).to_integral_value(rounding=ROUND_DOWN) * s
    d = _decimals(step)
    return float(scaled if d == 0 else scaled.quantize(Decimal(10) ** -d, rounding=ROUND_DOWN))


def format_to_step(
    value: float,
    step: float,
    *,
    precision: int | None = None,
) -> str:
    """Binance-safe quantity/price string on the exchange step grid."""
    step = _f(step)
    raw = Decimal(str(_f(value)))
    if step > 0:
        s = Decimal(str(step))
        raw = (raw / s).to_integral_value(rounding=ROUND_DOWN) * s
    if precision is not None and precision >= 0:
        raw = raw.quantize(Decimal(10) ** -int(precision), rounding=ROUND_DOWN)
    elif step > 0:
        d = _decimals(step)
        raw = raw.quantize(Decimal(10) ** -d, rounding=ROUND_DOWN) if d > 0 else raw.to_integral_value(
            rounding=ROUND_DOWN
        )
    text = format(raw, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def parse_symbol_filters(exchange_info: dict[str, Any] | None, symbol: str) -> dict[str, Any]:
    """Extract PRICE/LOT/MIN_NOTIONAL filters from Binance futures exchangeInfo."""
    out = dict(DEFAULT_FILTERS)
    out["symbol"] = symbol
    out["source"] = "defaults"
    if not exchange_info:
        return out
    for sym in exchange_info.get("symbols") or []:
        if str(sym.get("symbol") or "").upper() != symbol.upper():
            continue
        out["source"] = "exchangeInfo"
        out["status"] = sym.get("status")
        if sym.get("quantityPrecision") is not None:
            try:
                out["quantity_precision"] = int(sym.get("quantityPrecision"))
            except (TypeError, ValueError):
                pass
        if sym.get("pricePrecision") is not None:
            try:
                out["price_precision"] = int(sym.get("pricePrecision"))
            except (TypeError, ValueError):
                pass
        for filt in sym.get("filters") or []:
            ft = filt.get("filterType")
            if ft == "PRICE_FILTER":
                out["tick_size"] = _f(filt.get("tickSize"), out["tick_size"])
            elif ft == "LOT_SIZE":
                out["step_size"] = _f(filt.get("stepSize"), out["step_size"])
                out["min_qty"] = _f(filt.get("minQty"), out["min_qty"])
            elif ft == "MARKET_LOT_SIZE":
                out["market_step_size"] = _f(filt.get("stepSize"), out["market_step_size"])
                mmin = _f(filt.get("minQty"), 0.0)
                if mmin > 0:
                    out["min_qty"] = max(_f(out.get("min_qty"), 0.0), mmin)
            elif ft in {"MIN_NOTIONAL", "NOTIONAL"}:
                out["min_notional"] = _f(
                    filt.get("notional") or filt.get("minNotional"), out["min_notional"]
                )
        # Market orders must obey MARKET_LOT_SIZE when present
        if _f(out.get("market_step_size"), 0.0) <= 0:
            out["market_step_size"] = out["step_size"]
        return out
    return out


class TradeExecutionSafety:
    """Pre-trade gates + confirmation-required success semantics."""

    name = "trade_execution_safety_v1"

    def __init__(
        self,
        *,
        max_slippage_pct: float = 0.15,
        allowed_position_modes: tuple[str, ...] = ("ONE_WAY", "one-way", "oneway"),
        allow_add_to_same_side: bool = True,
        block_if_open_orders: bool = True,
        block_opposite_position: bool = True,
    ):
        self.max_slippage_pct = max_slippage_pct
        modes = set()
        for m in allowed_position_modes:
            u = str(m).upper().replace("-", "_")
            modes.add(u)
            modes.add(u.replace("_", ""))
        modes.update({"ONE_WAY", "ONEWAY"})
        self.allowed_position_modes = modes
        self.allow_add_to_same_side = allow_add_to_same_side
        self.block_if_open_orders = block_if_open_orders
        self.block_opposite_position = block_opposite_position

    def preflight(
        self,
        *,
        symbol: str,
        side: str,
        price: float,
        qty: float,
        notional: float | None = None,
        mark_price: float | None = None,
        available_margin: float,
        required_margin: float,
        position_mode: str = "ONE_WAY",
        leverage: float,
        max_leverage: float | None = None,
        filters: dict[str, Any] | None = None,
        existing_positions: list[dict[str, Any]] | None = None,
        existing_orders: list[dict[str, Any]] | None = None,
        max_slippage_pct: float | None = None,
    ) -> dict[str, Any]:
        """Run all Step 6.5 checks before any order is sent."""
        side_u = (side or "").upper()
        filt = dict(DEFAULT_FILTERS)
        if filters:
            filt.update(filters)
        tick = _f(filt.get("tick_size"), DEFAULT_FILTERS["tick_size"])
        lot_step = _f(filt.get("step_size"), DEFAULT_FILTERS["step_size"])
        market_step = _f(filt.get("market_step_size"), lot_step)
        # Live path uses MARKET orders — obey MARKET_LOT_SIZE when present
        step = market_step if market_step > 0 else lot_step
        min_qty = _f(filt.get("min_qty"), DEFAULT_FILTERS["min_qty"])
        min_notional = _f(filt.get("min_notional"), DEFAULT_FILTERS["min_notional"])
        qty_precision = filt.get("quantity_precision")
        price_precision = filt.get("price_precision")
        max_lev = _f(max_leverage if max_leverage is not None else filt.get("max_leverage"), 20.0)
        slip_lim = _f(
            max_slippage_pct if max_slippage_pct is not None else self.max_slippage_pct
        )

        raw_price = _f(price)
        raw_qty = _f(qty)
        q_price = round_down_to_step(raw_price, tick) if tick > 0 else raw_price
        # For buys/longs rounding down is safe; shorts selling also use tick grid
        if tick > 0 and abs(raw_price - q_price) > tick * 0.5:
            # Prefer nearest tick without exceeding precision — round to nearest
            q_price = round(round(raw_price / tick) * tick, _decimals(tick))
        q_qty = round_down_to_step(raw_qty, step) if step > 0 else raw_qty
        qty_str = format_to_step(
            q_qty,
            step if step > 0 else 1.0,
            precision=int(qty_precision) if qty_precision is not None else None,
        )
        try:
            q_qty = float(qty_str)
        except ValueError:
            q_qty = 0.0
        price_str = format_to_step(
            q_price,
            tick if tick > 0 else 0.01,
            precision=int(price_precision) if price_precision is not None else None,
        )
        try:
            q_price = float(price_str)
        except ValueError:
            q_price = 0.0
        use_notional = _f(notional) if notional is not None else q_price * q_qty
        if use_notional <= 0 and q_price > 0 and q_qty > 0:
            use_notional = q_price * q_qty

        checks: dict[str, dict[str, Any]] = {}

        # 1) Available Margin
        avail = _f(available_margin)
        need = _f(required_margin)
        margin_ok = avail + 1e-9 >= need and need >= 0 and avail >= 0
        checks["available_margin"] = {
            "ok": margin_ok,
            "available": round(avail, 6),
            "required": round(need, 6),
            "error": None if margin_ok else "insufficient_margin",
        }

        # 2) Position Mode
        mode = (position_mode or "").upper().replace("-", "_")
        mode_norm = mode.replace("_", "")
        mode_ok = mode in self.allowed_position_modes or mode_norm in {
            m.replace("_", "") for m in self.allowed_position_modes
        }
        checks["position_mode"] = {
            "ok": mode_ok,
            "mode": position_mode,
            "allowed": sorted(self.allowed_position_modes),
            "error": None if mode_ok else "unsupported_position_mode",
        }

        # 3) Leverage
        lev = _f(leverage)
        lev_ok = 1.0 <= lev <= max_lev
        checks["leverage"] = {
            "ok": lev_ok,
            "leverage": lev,
            "max_leverage": max_lev,
            "error": None if lev_ok else "leverage_out_of_range",
        }

        # 4) Tick Size
        if tick <= 0:
            tick_ok = False
            tick_err = "invalid_tick_size"
        else:
            ticks = raw_price / tick
            tick_ok = abs(ticks - round(ticks)) < 1e-6 or abs(q_price - raw_price) < tick * 1e-6
            # Accept if we can quantize
            tick_ok = tick_ok or (q_price > 0)
            tick_err = None if tick_ok else "price_not_on_tick"
        checks["tick_size"] = {
            "ok": tick_ok and q_price > 0,
            "tick_size": tick,
            "raw_price": raw_price,
            "quantized_price": q_price,
            "error": None if (tick_ok and q_price > 0) else (tick_err or "bad_price"),
        }

        # 5) Lot Size
        lot_ok = q_qty + 1e-12 >= min_qty and q_qty > 0
        if step > 0:
            steps = raw_qty / step
            on_step = abs(steps - round(steps)) < 1e-6 or abs(q_qty - raw_qty) <= step * 1e-6
            lot_ok = lot_ok and (on_step or q_qty > 0)
        checks["lot_size"] = {
            "ok": lot_ok,
            "step_size": step,
            "min_qty": min_qty,
            "raw_qty": raw_qty,
            "quantized_qty": q_qty,
            "error": None if lot_ok else "qty_below_min_or_not_on_step",
        }

        # 6) Minimum Notional
        notion_ok = use_notional + 1e-9 >= min_notional and use_notional > 0
        checks["minimum_notional"] = {
            "ok": notion_ok,
            "notional": round(use_notional, 6),
            "min_notional": min_notional,
            "error": None if notion_ok else "notional_below_minimum",
        }

        # 7) Slippage
        mark = _f(mark_price if mark_price is not None else raw_price)
        slip_pct = abs(raw_price - mark) / mark * 100.0 if mark > 0 else 0.0
        slip_ok = slip_pct <= slip_lim + 1e-9
        checks["slippage"] = {
            "ok": slip_ok,
            "slippage_pct": round(slip_pct, 6),
            "max_slippage_pct": slip_lim,
            "mark_price": mark,
            "order_price": raw_price,
            "error": None if slip_ok else "slippage_exceeded",
        }

        # 8) Existing Position
        positions = list(existing_positions or [])
        same_symbol = [
            p
            for p in positions
            if str(p.get("symbol") or "").upper() == symbol.upper()
            and str(p.get("status") or "open") == "open"
        ]
        opposite = [
            p
            for p in same_symbol
            if str(p.get("side") or "").upper() not in {side_u, ""}
        ]
        same_side = [
            p
            for p in same_symbol
            if str(p.get("side") or "").upper() == side_u
        ]
        if opposite and self.block_opposite_position:
            pos_ok = False
            pos_err = "opposite_position_open"
        elif same_side and not self.allow_add_to_same_side:
            pos_ok = False
            pos_err = "existing_same_side_position"
        else:
            pos_ok = True
            pos_err = None
        checks["existing_position"] = {
            "ok": pos_ok,
            "open_on_symbol": len(same_symbol),
            "same_side": len(same_side),
            "opposite": len(opposite),
            "error": pos_err,
        }

        # 9) Existing Orders
        orders = [
            o
            for o in (existing_orders or [])
            if str(o.get("symbol") or "").upper() == symbol.upper()
            and str(o.get("status") or "NEW").upper()
            in {"NEW", "PARTIALLY_FILLED", "PENDING", "WORKING"}
        ]
        if self.block_if_open_orders and orders:
            ord_ok = False
            ord_err = "open_orders_exist"
        else:
            ord_ok = True
            ord_err = None
        checks["existing_orders"] = {
            "ok": ord_ok,
            "open_orders": len(orders),
            "error": ord_err,
        }

        failed = [name for name in SAFETY_CHECKS if not checks[name]["ok"]]
        ok = not failed
        return {
            "ok": ok,
            "step": "6.5",
            "engine": self.name,
            "symbol": symbol.upper(),
            "side": side_u,
            "checks": checks,
            "failed": failed,
            "quantized": {
                "price": q_price,
                "qty": q_qty,
                "price_str": price_str,
                "qty_str": qty_str,
                "notional": round(q_price * q_qty, 6),
            },
            "filters": {
                "tick_size": tick,
                "step_size": lot_step,
                "market_step_size": step,
                "min_qty": min_qty,
                "min_notional": min_notional,
                "quantity_precision": qty_precision,
                "price_precision": price_precision,
                "source": filt.get("source") or "defaults",
            },
            "rule": "preflight_all_checks_then_await_exchange_confirmation",
            "note": (
                "সব যাচাই অর্ডার পাঠানোর আগে। "
                "Exchange confirmation ছাড়া order সফল ধরা যাবে না।"
            ),
            "confirmation_required": True,
        }

    def acknowledge(
        self,
        *,
        preflight: dict[str, Any],
        exchange_response: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Success only when exchange (or paper stand-in) confirms the order."""
        if not preflight.get("ok"):
            return {
                "ok": False,
                "step": "6.5",
                "engine": self.name,
                "error": "preflight_failed",
                "failed": preflight.get("failed"),
                "preflight": preflight,
                "confirmed": False,
                "assumed_success": False,
            }
        resp = exchange_response or {}
        confirmed = bool(resp.get("confirmed"))
        # Explicit rejection of assumption without confirmation
        if not confirmed:
            return {
                "ok": False,
                "step": "6.5",
                "engine": self.name,
                "error": resp.get("error") or "awaiting_exchange_confirmation",
                "confirmed": False,
                "assumed_success": False,
                "exchange_response": resp,
                "preflight": preflight,
                "rule": "no_success_without_exchange_confirmation",
            }
        return {
            "ok": True,
            "step": "6.5",
            "engine": self.name,
            "confirmed": True,
            "assumed_success": False,
            "order_id": resp.get("order_id") or resp.get("orderId"),
            "status": resp.get("status") or "FILLED",
            "exchange_response": resp,
            "preflight": preflight,
            "rule": "success_only_after_exchange_confirmation",
        }
