"""Build the bot's entry, stop, and target payloads and check them. Never places an order."""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trend_bot.four_hour import HARD_NOTIONAL, breakout, size_quantity
from trend_bot.live import _ceil_step, _floor_step

PUBLIC = "https://www.binance.com"
SIGNED = "https://fapi.binance.com"
BOARD = [
    "ETHUSDT",
    "SOLUSDT",
    "DOGEUSDT",
    "XRPUSDT",
    "MEUSDT",
    "LTCUSDT",
    "BNBUSDT",
    "BTCUSDT",
]


def get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=12) as response:
        return json.load(response)


def filters_of(info: dict, symbol: str) -> dict:
    row = next(item for item in info["symbols"] if item["symbol"] == symbol)
    item = {"step": "0.001", "tick": "0.01", "min_qty": 0.0, "min_notional": 5.0, "status": row.get("status")}
    for filt in row.get("filters") or []:
        kind = filt.get("filterType")
        if kind == "LOT_SIZE":
            item["step"] = filt.get("stepSize") or item["step"]
            item["min_qty"] = float(filt.get("minQty") or 0)
        elif kind == "PRICE_FILTER":
            item["tick"] = filt.get("tickSize") or item["tick"]
        elif kind in {"MIN_NOTIONAL", "NOTIONAL"}:
            item["min_notional"] = float(filt.get("notional") or filt.get("minNotional") or 5)
        elif kind == "PERCENT_PRICE":
            item["multiplier_up"] = float(filt.get("multiplierUp") or 0)
            item["multiplier_down"] = float(filt.get("multiplierDown") or 0)
    return item


def on_step(value: str, step: str) -> bool:
    from decimal import Decimal

    step_d = Decimal(step)
    if step_d <= 0:
        return False
    quant = Decimal(value) / step_d
    return quant == quant.to_integral_value()


def klines(base: str, symbol: str, interval: str, limit: int) -> list[dict]:
    rows = get(base, f"/fapi/v1/klines?symbol={symbol}&interval={interval}&limit={limit}")
    return [
        {
            "time": int(row[0] // 1000),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
        }
        for row in rows
    ]


def sample_plan(symbol: str, price: float, filters: dict) -> dict:
    """A zone around the last price, with the same 0.95% stop the 4H rule uses."""
    tick = float(filters["tick"])
    low = float(_floor_step(price - 2 * tick, filters["tick"]))
    high = float(_ceil_step(price + 2 * tick, filters["tick"]))
    level = high
    stop = level - 0.0095 * level
    return {
        "symbol": symbol,
        "side": "LONG",
        "zone_low": low,
        "zone_high": high,
        "stop": stop,
        "fixed_stop": True,
        "hard_notional": True,
        "size_price": high,
        "source": "sample-zone",
    }


def payloads(setup: dict, fill_px: float, filters: dict) -> dict:
    side = setup["side"]
    zone_low = float(setup["zone_low"])
    zone_high = float(setup["zone_high"])
    stop = float(setup["stop"])
    qty = size_quantity(float(setup["size_price"]), float(filters["step"]), float(filters["min_qty"]), float(filters["min_notional"]))
    qty_s = _floor_step(qty, filters["step"]) if qty > 0 else "0"
    limit_px = _floor_step(zone_high, filters["tick"]) if side == "LONG" else _ceil_step(zone_low, filters["tick"])
    take = fill_px + (4.0 * (fill_px - stop))
    if setup.get("fixed_stop") and side == "LONG":
        stop_s = _ceil_step(stop, filters["tick"])
    else:
        stop_s = _floor_step(stop, filters["tick"])
    take_s = _floor_step(take, filters["tick"])
    close_side = "SELL" if side == "LONG" else "BUY"
    order_side = "BUY" if side == "LONG" else "SELL"
    return {
        "entry": {
            "symbol": setup["symbol"],
            "side": order_side,
            "type": "LIMIT",
            "timeInForce": "IOC",
            "quantity": qty_s,
            "price": limit_px,
            "newOrderRespType": "RESULT",
        },
        "stop": {
            "algoType": "CONDITIONAL",
            "symbol": setup["symbol"],
            "side": close_side,
            "type": "STOP_MARKET",
            "triggerPrice": stop_s,
            "closePosition": "true",
            "workingType": "MARK_PRICE",
        },
        "target": {
            "algoType": "CONDITIONAL",
            "symbol": setup["symbol"],
            "side": close_side,
            "type": "TAKE_PROFIT_MARKET",
            "triggerPrice": take_s,
            "closePosition": "true",
            "workingType": "CONTRACT_PRICE",
        },
        "qty": float(qty_s),
        "notional": float(qty_s) * float(setup["size_price"]),
    }


def filter_problems(built: dict, filters: dict, mark: float) -> list[str]:
    problems = []
    entry = built["entry"]
    if built["qty"] <= 0:
        problems.append("size skipped")
        return problems
    if not on_step(entry["quantity"], filters["step"]):
        problems.append("quantity step")
    if built["qty"] + 1e-12 < float(filters["min_qty"]):
        problems.append("min quantity")
    if built["notional"] > HARD_NOTIONAL + 1e-9:
        problems.append("above $30")
    if built["qty"] * float(entry["price"]) + 1e-9 < float(filters["min_notional"]):
        problems.append("min notional")
    for label, price in (
        ("entry", entry["price"]),
        ("stop", built["stop"]["triggerPrice"]),
        ("target", built["target"]["triggerPrice"]),
    ):
        if not on_step(price, filters["tick"]):
            problems.append(f"{label} tick")
        px = float(price)
        up = float(filters.get("multiplier_up") or 0)
        down = float(filters.get("multiplier_down") or 0)
        if mark > 0 and up and px > mark * up:
            problems.append(f"{label} above percent price")
        if mark > 0 and down and px < mark * down:
            problems.append(f"{label} below percent price")
    return problems


def live_setup(base: str, symbol: str, now: int) -> dict | None:
    bars = klines(base, symbol, "4h", 8)
    plan = breakout(symbol, bars, now)
    if plan is None:
        return None
    setup = plan.as_setup(0, "4h")
    setup["source"] = "4h-plan"
    return setup


def build_report(base: str = PUBLIC) -> list[dict]:
    info = get(base, "/fapi/v1/exchangeInfo")
    now = int(get(base, "/fapi/v1/time")["serverTime"] // 1000)
    rows = []
    for symbol in BOARD:
        filters = filters_of(info, symbol)
        price = float(get(base, f"/fapi/v1/ticker/price?symbol={symbol}")["price"])
        mark = float(get(base, f"/fapi/v1/premiumIndex?symbol={symbol}")["markPrice"])
        setup = live_setup(base, symbol, now) or sample_plan(symbol, price, filters)
        fill = price
        built = payloads(setup, fill, filters)
        rows.append(
            {
                "symbol": symbol,
                "source": setup["source"],
                "side": setup["side"],
                "price": price,
                "mark": mark,
                "filters": {
                    "tick": filters["tick"],
                    "step": filters["step"],
                    "min_qty": filters["min_qty"],
                    "min_notional": filters["min_notional"],
                },
                "entry": built["entry"],
                "stop": built["stop"],
                "target": built["target"],
                "notional": round(built["notional"], 6),
                "problems": filter_problems(built, filters, mark),
            }
        )
    return rows


def main() -> None:
    rows = build_report(PUBLIC if len(sys.argv) < 2 else sys.argv[1])
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
