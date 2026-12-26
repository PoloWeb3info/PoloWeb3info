"""4H chart patterns for display only. Never builds a plan and never places an order.

Intentional difference from the round 2 replay: if a later closed 4H candle closes
beyond the pattern extreme, the display treats the pattern as failed. Round 2 has
no such cancellation. research_signal() still matches that replay.
"""

from __future__ import annotations

from trend_bot.four_hour import FOUR_HOURS, closed_aligned

# The tested replay keeps only the last 30 closed 4H candles.
LOOKBACK = 30
WING = 2
RETEST_WINDOW = 1800

NAMES = {
    ("double", "SHORT"): "Double top",
    ("double", "LONG"): "Double bottom",
    ("hs", "SHORT"): "Head and shoulders",
    ("hs", "LONG"): "Inverse head and shoulders",
}


def swings(bars: list[dict]) -> tuple[list[dict], list[dict]]:
    """A swing needs two closed candles on each side. The last two candles cannot confirm one."""
    highs, lows = [], []
    for i in range(WING, len(bars) - WING):
        hi, lo = bars[i]["high"], bars[i]["low"]
        if all(hi > bars[i - j]["high"] and hi > bars[i + j]["high"] for j in (1, 2)):
            highs.append({"index": i, "price": hi, "time": bars[i]["time"]})
        if all(lo < bars[i - j]["low"] and lo < bars[i + j]["low"] for j in (1, 2)):
            lows.append({"index": i, "price": lo, "time": bars[i]["time"]})
    return highs, lows


def _point(bar_point: dict, role: str) -> dict:
    return {"role": role, "time": int(bar_point["time"]), "price": float(bar_point["price"]), "index": int(bar_point["index"])}


def _geometry(bars: list[dict]) -> list[dict]:
    """Same shape tests as the round 2 replay, without the neckline-break checks."""
    if len(bars) < 12:
        return []
    highs, lows = swings(bars)
    found = []
    if len(highs) >= 3:
        left, head, right = highs[-3], highs[-2], highs[-1]
        mids = [low for low in lows if left["index"] < low["index"] < right["index"]]
        if (
            head["price"] > left["price"]
            and head["price"] > right["price"]
            and abs(right["price"] - left["price"]) / right["price"] <= 0.006
            and (head["price"] - left["price"]) / left["price"] >= 0.0015
            and right["index"] - left["index"] >= 8
            and len(bars) - 1 - right["index"] <= 8
            and len(mids) >= 2
        ):
            found.append({
                "rank": 0,
                "kind": "hs",
                "side": "SHORT",
                "neckline": min(low["price"] for low in mids),
                "points": [_point(left, "left"), _point(head, "head"), _point(right, "right")],
            })
    if len(lows) >= 3:
        left, head, right = lows[-3], lows[-2], lows[-1]
        mids = [high for high in highs if left["index"] < high["index"] < right["index"]]
        if (
            head["price"] < left["price"]
            and head["price"] < right["price"]
            and abs(right["price"] - left["price"]) / right["price"] <= 0.006
            and (left["price"] - head["price"]) / left["price"] >= 0.0015
            and right["index"] - left["index"] >= 8
            and len(bars) - 1 - right["index"] <= 8
            and len(mids) >= 2
        ):
            found.append({
                "rank": 0,
                "kind": "hs",
                "side": "LONG",
                "neckline": max(high["price"] for high in mids),
                "points": [_point(left, "left"), _point(head, "head"), _point(right, "right")],
            })
    if len(highs) >= 2:
        first, second = highs[-2], highs[-1]
        mids = [low for low in lows if first["index"] < low["index"] < second["index"]]
        if (
            second["index"] - first["index"] >= 4
            and abs(second["price"] - first["price"]) / second["price"] <= 0.0035
            and mids
            and len(bars) - 1 - second["index"] <= 8
        ):
            found.append({
                "rank": 1,
                "kind": "double",
                "side": "SHORT",
                "neckline": min(low["price"] for low in mids),
                "points": [_point(first, "first"), _point(second, "second")],
            })
    if len(lows) >= 2:
        first, second = lows[-2], lows[-1]
        mids = [high for high in highs if first["index"] < high["index"] < second["index"]]
        if (
            second["index"] - first["index"] >= 4
            and abs(second["price"] - first["price"]) / second["price"] <= 0.0035
            and mids
            and len(bars) - 1 - second["index"] <= 8
        ):
            found.append({
                "rank": 1,
                "kind": "double",
                "side": "LONG",
                "neckline": max(high["price"] for high in mids),
                "points": [_point(first, "first"), _point(second, "second")],
            })
    return found


def _valid_break(bars: list[dict], side: str, neck: float) -> bool:
    """Round 2 signal: first close through the neckline, and the candle closes in the trade direction."""
    if len(bars) < 2:
        return False
    d = 1 if side == "LONG" else -1
    close, prev, open_ = bars[-1]["close"], bars[-2]["close"], bars[-1]["open"]
    crossed = prev <= neck < close if d == 1 else prev >= neck > close
    return bool(crossed and d * (close - open_) > 0 and close != neck)


def research_signal(bars: list[dict]) -> dict | None:
    """The pattern the round 2 replay would accept on this closed window, or None."""
    found = []
    for item in _geometry(bars):
        if _valid_break(bars, item["side"], item["neckline"]):
            found.append(item)
    if not found or len({item["side"] for item in found}) != 1:
        return None
    found.sort(key=lambda item: item["rank"])
    return found[0]


def _pick(items: list[dict]) -> dict | None:
    if not items or len({item["side"] for item in items}) != 1:
        return None
    items = sorted(items, key=lambda item: item["rank"])
    return items[0]


def _extreme(item: dict) -> float:
    prices = [float(point["price"]) for point in item["points"]]
    if item["kind"] == "hs":
        return next(float(point["price"]) for point in item["points"] if point["role"] == "head")
    return max(prices) if item["side"] == "SHORT" else min(prices)


def _failed(item: dict, bars: list[dict]) -> bool:
    """A later close beyond the extreme ends the pattern, even if price later returns."""
    last = item["points"][-1]
    extreme = _extreme(item)
    for bar in bars[int(last["index"]) + 1 :]:
        if item["side"] == "SHORT" and bar["close"] > extreme:
            return True
        if item["side"] == "LONG" and bar["close"] < extreme:
            return True
    return False


def _fail_reason(item: dict) -> str:
    if item["kind"] == "hs" and item["side"] == "SHORT":
        return "A later closed 4H candle closed above the head."
    if item["kind"] == "hs":
        return "A later closed 4H candle closed below the head."
    if item["side"] == "SHORT":
        return "A later closed 4H candle closed above the higher peak."
    return "A later closed 4H candle closed below the lower trough."


def _public(item: dict, state: str, missing: str) -> dict:
    name = NAMES[(item["kind"], item["side"])]
    line = f"{name} · {state}. {missing} Analysis only, no orders."
    show = state in ("forming", "waiting for retest")
    return {
        "analysis_only": True,
        "name": name,
        "kind": item["kind"],
        "side": item["side"],
        "state": state,
        "neckline": float(item["neckline"]) if show else 0.0,
        "points": [{"role": p["role"], "time": p["time"], "price": p["price"]} for p in item["points"]] if show else [],
        "missing": missing,
        "line": line,
    }


def read_chart_pattern(bars: list[dict], now: int) -> dict:
    """Describe the current 4H chart pattern. Uses closed candles only. No order fields."""
    closed = closed_aligned(bars, now, FOUR_HOURS)[-LOOKBACK:]
    empty = {
        "analysis_only": True,
        "name": "",
        "kind": "",
        "side": "",
        "state": "none",
        "neckline": 0.0,
        "points": [],
        "missing": "No double top, double bottom, or head and shoulders on the closed 4H candles.",
        "line": "No chart pattern on the closed 4H candles. Analysis only, no orders.",
    }
    if len(closed) < 12:
        empty["missing"] = "Need more closed 4H candles before a chart pattern can be confirmed."
        empty["line"] = empty["missing"] + " Analysis only, no orders."
        return empty

    current = research_signal(closed)
    if current and not _failed(current, closed):
        confirmed = int(closed[-1]["time"]) + FOUR_HOURS
        if now < confirmed + RETEST_WINDOW:
            return _public(
                current,
                "waiting for retest",
                "Neckline broken. The tested retest lasts 30 minutes and needs 1-minute prices, which this chart does not follow.",
            )
        return _public(current, "expired", "Neckline broken, and the 30 minute retest window has closed.")

    for end in range(len(closed) - 1, 11, -1):
        past = research_signal(closed[:end][-LOOKBACK:])
        if past and not _failed(past, closed):
            # The neckline broke earlier. Keep the note, but do not leave an old neckline on the chart.
            return _public(past, "expired", "This pattern already had its neckline break on an earlier closed 4H candle.")

    open_shapes = [item for item in _geometry(closed) if not _failed(item, closed)]
    forming = _pick(open_shapes)
    if forming:
        neck = forming["neckline"]
        last = closed[-1]["close"]
        still_inside = last >= neck if forming["side"] == "SHORT" else last <= neck
        if still_inside:
            need = "a close below" if forming["side"] == "SHORT" else "a close above"
            return _public(forming, "forming", f"Needs {need} the neckline {neck:.6g}, and that candle must close in the trade direction.")
        return _public(forming, "expired", "The neckline was crossed, but the break candle did not meet the tested close rule.")

    failed = _pick([item for item in _geometry(closed) if _failed(item, closed)])
    if failed is None and current and _failed(current, closed):
        failed = current
    if failed:
        return _public(failed, "failed", _fail_reason(failed))
    return empty
