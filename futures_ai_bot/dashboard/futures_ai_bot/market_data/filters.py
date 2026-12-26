"""Exchange filter helpers for qty/price precision."""

from __future__ import annotations

import math
from typing import Any


def _decimals(step: float) -> int:
    if step <= 0:
        return 0
    s = f"{step:.16f}".rstrip("0")
    if "." not in s:
        return 0
    return len(s.split(".")[1])


def round_to_step(value: float, step: float, *, mode: str = "round") -> float:
    if step <= 0:
        return float(value)
    units = float(value) / float(step)
    if mode == "ceil":
        units = math.ceil(units - 1e-12)
    elif mode == "floor":
        units = math.floor(units + 1e-12)
    else:
        units = round(units)
    out = units * float(step)
    return float(f"{out:.{_decimals(step)}f}")


def symbol_filters(exchange_info: dict[str, Any], symbol: str) -> dict[str, float]:
    sym = str(symbol or "").upper()
    row = next((s for s in exchange_info.get("symbols", []) if s.get("symbol") == sym), None)
    out = {"step_size": 0.001, "min_qty": 0.001, "min_notional": 5.0, "tick_size": 0.01}
    if not row:
        return out
    for f in row.get("filters", []):
        ft = f.get("filterType")
        if ft == "LOT_SIZE":
            out["step_size"] = float(f.get("stepSize") or out["step_size"])
            out["min_qty"] = float(f.get("minQty") or out["min_qty"])
        elif ft == "PRICE_FILTER":
            out["tick_size"] = float(f.get("tickSize") or out["tick_size"])
        elif ft in {"MIN_NOTIONAL", "NOTIONAL"}:
            out["min_notional"] = float(f.get("notional") or f.get("minNotional") or out["min_notional"])
    return out
