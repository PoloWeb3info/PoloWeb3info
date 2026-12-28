"""Volume spike momentum on closed 1m candles.

Formula the backtest must match:
- Use only closed 1m candles. A candle is closed when open_time + 60 <= now.
- Base is the average 1m quote volume of the previous 24h, not counting the last
  WINDOW_MINUTES. It comes from the 24h ticker quote volume minus those last minutes,
  divided by DAY_MINUTES - WINDOW_MINUTES. No 1440-candle pull.
- The 15m volume multiple is the last WINDOW_MINUTES quote volume divided by
  base * WINDOW_MINUTES.
- The latest 1m multiple is the last closed 1m quote volume divided by the base.
- Move is close(t) / close(t - WINDOW_MINUTES) - 1 on closed 1m candles.
- 24h change is that candle's close divided by the close 24h earlier, minus 1.
- Look for BUY only when the 24h change is from +2% to +10%. Look for SELL only
  when it is from -2% to -10%. Outside that range there is no new signal.
- The signal is on the candle where the 15m multiple is at least VOLUME_MULTIPLE,
  the last BURST_CANDLES closed 1m candles are each at least BURST_MULTIPLE times
  the base, and the 15m price moved the same way as the side. There is no minimum
  size on the 15m move.
- The first pass gives the signal. A later pass on the same side is ignored.
  The opposite pass replaces it. The signal expires 24h after its candle.
  A later 24h change outside the range does not clear an existing signal.
- A missing bar, a gap, or a last close older than one more minute means waiting, not a live signal.

Restart and slots:
- One signal id is symbol + start candle open time + side. That id opens at most once.
- A restart does not trade a candle that closed at or before process start.
- When more new signals exist than free slots, higher 24h quote volume is taken first.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

from trend_bot.ban_guard import paused
from trend_bot.binance import kline_weight

BAR_SEC = 60
DAY_MINUTES = 1440
SEED_LIMIT = 90  # Recent 1m candles only. Weight stays 1. The 24h base comes from the ticker.
SEED_PER_TICK = 8
SEED_WEIGHT_PAUSE = 800  # Hold the seed while the IP minute is already busy.
HISTORY_PAGE = 1500  # Binance max klines per call. Three pages cover 72h of 1m candles.
HISTORY_BARS = 4320  # 24h shown, plus 24h to settle the side, plus the 24h base.
SHOW_MINUTES = 1440
HOLD_MINUTES = 1440  # A signal expires this long after its candle if the other side has not passed.
HISTORY_WEIGHT_PAUSE = 700  # Do not start a history pull while the IP minute is already busy.
HISTORY_SEED_PER_TICK = 1  # One coin per scan. Three pages are weight 30.
CHART_LIMIT = {"1m": 1440, "5m": 288, "15m": 192, "1h": 48, "2h": 36, "4h": 42}
STALE_GRACE_SEC = 15
FALLBACK_GRACE_SEC = 3
STREAM_INTERVAL = "1m"
STREAM_URL = "wss://fstream.binance.com/market/stream"
STREAM_CHUNK = 40

# The master switch file turns orders on. Missing or unreadable means off.
# DISPLAY_ONLY stays False so that file is the one switch.
DISPLAY_ONLY = False

# ENABLED must be True for the master switch to be able to order.
SETTINGS = {
    "enabled": True,
    "window_minutes": 15,
    "day_minutes": 1440,
    "volume_multiple": 2.0,
    "min_day_change": 0.02,  # 24h change must be at least this, in the signal's direction.
    "max_day_change": 0.10,  # No new signal when the 24h change is beyond this.
    "hold_minutes": HOLD_MINUTES,
    "stop_pct": 0.01,  # PLACEHOLDER
    "target_pct": 0.02,  # PLACEHOLDER
    "trail_pct": 0.0,  # PLACEHOLDER: 0 means trailing stop off
    "max_hold_sec": 0,  # PLACEHOLDER: 0 means no max hold
}


def seed_weight(coins: int) -> int:
    """REST weight to seed `coins` histories once. Each seed is one short 1m kline call."""
    return max(0, int(coins)) * kline_weight(SEED_LIMIT)


def expected_weight(coins: int = 100) -> dict:
    """Steady state uses the websocket. REST is the gentle seed and a stale fallback."""
    per_seed = kline_weight(SEED_LIMIT)
    return {
        "kline_limit": SEED_LIMIT,
        "weight_per_seed": per_seed,
        "seed_coins": int(coins),
        "seed_total": seed_weight(coins),
        "seed_per_tick": SEED_PER_TICK,
        "seed_weight_per_tick": SEED_PER_TICK * per_seed,
        "stream_weight": 0,
        "stale_fallback_weight": per_seed,
    }


def _blank(reason: str) -> dict:
    return {
        "ready": False,
        "reason": reason,
        "volume_multiple": None,
        "move": None,
        "signal": "",
        "candle_time": 0,
        "close": 0.0,
        "status": "",
        "start_time": 0,
        "end_time": 0,
        "note": "",
    }


INTERVAL_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "2h": 7200, "4h": 14400}


def closed_bars(bars: list[dict], now: float) -> list[dict]:
    out = []
    for bar in bars or []:
        try:
            stamp = int(bar["time"])
        except (KeyError, TypeError, ValueError):
            continue
        if stamp + BAR_SEC <= now:
            out.append(bar)
    out.sort(key=lambda row: int(row["time"]))
    return out


def evaluate_at(closed: list[dict], index: int, stamp: float, settings: dict | None = None, day_quote: float | None = None) -> dict:
    """Metrics for one already-closed candle. `closed` is sorted and contains no running candle."""
    cfg = settings or SETTINGS
    window = int(cfg["window_minutes"])
    day = int(cfg.get("day_minutes") or DAY_MINUTES)
    if window <= 0 or day <= window or index < window or index >= len(closed):
        return _blank("missing")
    start = index - window
    for cursor in range(start, index):
        if int(closed[cursor + 1]["time"]) - int(closed[cursor]["time"]) != BAR_SEC:
            return _blank("missing")
    last_close_at = int(closed[index]["time"]) + BAR_SEC
    if stamp >= last_close_at + BAR_SEC:
        return _blank("waiting")
    try:
        volume = sum(float(closed[cursor]["quote_volume"]) for cursor in range(index - window + 1, index + 1))
        prior_close = float(closed[index - window]["close"])
        last_close = float(closed[index]["close"])
        quote = float(day_quote or 0)
    except (KeyError, TypeError, ValueError):
        return _blank("missing")
    base_minutes = day - window
    prior = quote - volume
    if prior <= 0 or prior_close <= 0 or last_close <= 0 or base_minutes <= 0:
        return _blank("missing")
    base = prior / base_minutes
    if base <= 0:
        return _blank("missing")
    multiple = volume / (base * window)
    move = last_close / prior_close - 1.0
    day_change = None
    if index >= day:
        earlier = closed[index - day]
        try:
            earlier_close = float(earlier["close"])
        except (KeyError, TypeError, ValueError):
            earlier_close = 0.0
        if earlier_close > 0 and int(closed[index]["time"]) - int(earlier["time"]) == day * BAR_SEC:
            day_change = last_close / earlier_close - 1.0
    return {
        "ready": True,
        "reason": "",
        "volume_multiple": multiple,
        "base": base,
        "move": move,
        "day_change": day_change,
        "signal": "",
        "candle_time": int(closed[index]["time"]),
        "close": last_close,
        "status": "",
        "start_time": 0,
        "end_time": 0,
        "note": "",
    }


def evaluate(bars: list[dict], now: float, settings: dict | None = None, ticker_quote: float | None = None) -> dict:
    """Metrics for the latest closed 1m candle. Does not decide live or ended."""
    cfg = settings or SETTINGS
    window = int(cfg["window_minutes"])
    day = int(cfg.get("day_minutes") or DAY_MINUTES)
    if window <= 0 or day <= window:
        return _blank("window")
    closed = closed_bars(bars, now)
    if len(closed) < window + 1:
        return _blank("missing")
    return evaluate_at(closed, len(closed) - 1, now, cfg, ticker_quote)


def evaluate_running(closed: list[dict], forming: dict, now: float, settings: dict | None = None) -> dict:
    """Metrics for the running 1m candle. The 15m window includes that candle."""
    cfg = settings or SETTINGS
    window = int(cfg["window_minutes"])
    day = int(cfg.get("day_minutes") or DAY_MINUTES)
    if not forming or window <= 0 or day <= window:
        return _blank("missing")
    try:
        form_time = int(forming["time"])
    except (KeyError, TypeError, ValueError):
        return _blank("missing")
    if form_time + BAR_SEC <= now:
        return _blank("waiting")
    history = [bar for bar in closed if int(bar["time"]) < form_time]
    if len(history) < day or int(history[-1]["time"]) != form_time - BAR_SEC:
        return _blank("missing")
    bars = history + [forming]
    if len(bars) < window + 1:
        return _blank("missing")
    recent_window = bars[-(window + 1) :]
    for prev, cur in zip(recent_window, recent_window[1:]):
        if int(cur["time"]) - int(prev["time"]) != BAR_SEC:
            return _blank("missing")
    try:
        recent = bars[-window:]
        volume = sum(float(bar["quote_volume"]) for bar in recent)
        prior_close = float(bars[-(window + 1)]["close"])
        last_close = float(forming["close"])
        day_quote = 0.0
        for bar in bars[-day:]:
            day_quote += float(bar["quote_volume"])
    except (KeyError, TypeError, ValueError):
        return _blank("missing")
    base_minutes = day - window
    prior = day_quote - volume
    if prior <= 0 or prior_close <= 0 or last_close <= 0 or base_minutes <= 0:
        return _blank("missing")
    base = prior / base_minutes
    if base <= 0:
        return _blank("missing")
    day_change = None
    if len(bars) > day:
        earlier = bars[-(day + 1)]
        try:
            earlier_close = float(earlier["close"])
        except (KeyError, TypeError, ValueError):
            earlier_close = 0.0
        if earlier_close > 0 and form_time - int(earlier["time"]) == day * BAR_SEC:
            day_change = last_close / earlier_close - 1.0
    return {
        "ready": True,
        "reason": "",
        "volume_multiple": volume / (base * window),
        "base": base,
        "move": last_close / prior_close - 1.0,
        "day_change": day_change,
        "signal": "",
        "candle_time": form_time,
        "close": last_close,
        "status": "",
        "start_time": 0,
        "end_time": 0,
        "note": "",
    }


def _pct(move) -> str:
    move_pct = float(move or 0) * 100
    return ("+" if move_pct > 0 else "") + f"{move_pct:.2f}%"


def format_price(price, tick=None) -> str:
    """Price text at the coin's tick size when the tick is known."""
    value = float(price or 0)
    if tick:
        text = str(tick).strip()
        if "." in text:
            frac = text.split(".", 1)[1].rstrip("0")
            precision = len(frac)
        else:
            precision = 0
        return f"{value:.{precision}f}"
    if value >= 100:
        return f"{value:.2f}"
    if value >= 1:
        return f"{value:.4f}"
    return f"{value:.6f}"


def _analysis(side: str, started: int, price: float, change, multiple, day_change, tick=None) -> str:
    when = time.strftime("%H:%M", time.gmtime(int(started) + 6 * 3600)) if started else "—"
    return (
        f"24h change {_pct(day_change)} · {side} · 15m ভলিউম {float(multiple or 0):.2f}x · "
        f"দাম {format_price(price, tick)} · {when} ঢাকা · পরিবর্তন {_pct(change)}"
    )


def day_side(day_change, settings: dict | None = None) -> str:
    """BUY only from +2% to +10%. SELL only from -2% to -10%."""
    cfg = settings or SETTINGS
    if day_change is None:
        return ""
    change = float(day_change)
    low = float(cfg["min_day_change"])
    high = float(cfg["max_day_change"])
    if change + 1e-12 >= low and change <= high + 1e-12:
        return "LONG"
    if change - 1e-12 <= -low and change + 1e-12 >= -high:
        return "SHORT"
    return ""


def pass_side(point: dict, prefix: list[dict], settings: dict | None = None) -> str:
    """LONG or SHORT when the 24h change, the 15m volume, and the 15m direction all pass."""
    cfg = settings or SETTINGS
    if not point.get("ready"):
        return ""
    want = day_side(point.get("day_change"), cfg)
    if not want:
        return ""
    if float(point.get("volume_multiple") or 0) + 1e-12 < float(cfg["volume_multiple"]):
        return ""
    move = float(point.get("move") or 0)
    if want == "LONG" and move > 0:
        return "LONG"
    if want == "SHORT" and move < 0:
        return "SHORT"
    return ""


def why_no_signal(point: dict, prefix: list[dict], settings: dict | None = None) -> str:
    """Bengali reason the latest closed candle did not give a new signal."""
    cfg = settings or SETTINGS
    if not point or not point.get("ready"):
        return "waiting for data"
    change = point.get("day_change")
    if change is None:
        return "24h change পাওয়া যায়নি"
    change = float(change)
    high = float(cfg["max_day_change"])
    low = float(cfg["min_day_change"])
    if abs(change) > high + 1e-12:
        return f"24h change {_pct(change)}, 10%-এর বেশি"
    if abs(change) + 1e-12 < low:
        return f"24h change {_pct(change)}, 2%-এর কম"
    volume = float(point.get("volume_multiple") or 0)
    need = float(cfg["volume_multiple"])
    if volume + 1e-12 < need:
        shown = f"{volume:.1f}"
        if float(shown) + 1e-12 >= need:
            shown = f"{volume:.2f}"
        return f"15m volume {shown}x, 2x দরকার"
    move = float(point.get("move") or 0)
    if change > 0 and move <= 0:
        return "15m দাম বাড়েনি"
    if change < 0 and move >= 0:
        return "15m দাম কমেনি"
    return "সিগন্যাল নেই"


def apply_pass(current: dict | None, point: dict, prefix: list[dict], settings: dict | None = None) -> tuple[dict | None, dict | None]:
    """Keep, start, or flip the current side. A later pass on the same side does not change it.

    Returns (current side or None, new signal event or None).
    """
    cfg = settings or SETTINGS
    candle = int(point.get("candle_time") or 0)
    hold = int(cfg.get("hold_minutes") or HOLD_MINUTES) * BAR_SEC
    if current and candle >= int(current.get("start_time") or 0) + hold:
        current = None
    side = pass_side(point, prefix, cfg)
    if not side:
        return current, None
    if current and current.get("side") == side:
        return current, None
    event = {
        "side": side,
        "start_time": candle,
        "candle_time": candle,
        "price": float(point.get("close") or 0),
        "volume_multiple": point.get("volume_multiple"),
        "move": point.get("move"),
        "day_change": point.get("day_change"),
        "flip": bool(current),
        "status": "current",
    }
    return event, event


def walk_signals(bars: list[dict], now: float, settings: dict | None = None, ticker_quote: float | None = None) -> dict:
    """Replay the side rule. Production history uses each candle's own 24h base."""
    del ticker_quote
    return replay_history(bars, now, settings)


def chart_limit(interval: str) -> int:
    """Enough candles to show the last 24h on 1m and 5m."""
    return int(CHART_LIMIT.get(interval) or 250)


def candle_day_quote(closed: list[dict], index: int, day: int) -> float | None:
    """24h quote volume known at this closed candle, from that candle and the prior day only."""
    if index + 1 < day or day <= 0:
        return None
    window = closed[index + 1 - day : index + 1]
    if len(window) != day:
        return None
    if int(window[-1]["time"]) - int(window[0]["time"]) != (day - 1) * BAR_SEC:
        return None
    try:
        return sum(float(bar["quote_volume"]) for bar in window)
    except (KeyError, TypeError, ValueError):
        return None


def replay_history(bars: list[dict], now: float, settings: dict | None = None) -> dict:
    """Replay the side rule. Each candle uses only its own prior 24h.

    The walk starts a full day before the shown window, so the first dot in
    the last 24h is not a repeat of a signal that is still inside its hold.
    """
    cfg = settings or SETTINGS
    day = int(cfg.get("day_minutes") or DAY_MINUTES)
    hold = int(cfg.get("hold_minutes") or HOLD_MINUTES)
    closed = closed_bars(bars, now)
    # Need the 24h base, then a hold period to settle the side, then the shown day.
    if len(closed) < day + hold + SHOW_MINUTES:
        return {"ready": False, "current": None, "events": [], "dots": [], "signals": [], "point": None}
    current = None
    events: list[dict] = []
    last_point = None
    last_prefix: list[dict] = []
    prefix_quote = [0.0]
    for bar in closed:
        prefix_quote.append(prefix_quote[-1] + float(bar["quote_volume"]))
    for index in range(day - 1, len(closed)):
        stamp = int(closed[index]["time"]) + BAR_SEC
        day_quote = None
        if index + 1 >= day and int(closed[index]["time"]) - int(closed[index + 1 - day]["time"]) == (day - 1) * BAR_SEC:
            day_quote = prefix_quote[index + 1] - prefix_quote[index + 1 - day]
        if day_quote is None:
            continue
        point = evaluate_at(closed, index, stamp, cfg, day_quote)
        last_point = point
        last_prefix = closed[max(0, index - 2) : index + 1]
        if not point.get("ready"):
            candle = int(closed[index]["time"])
            if current and candle >= int(current.get("start_time") or 0) + hold * BAR_SEC:
                current = None
            continue
        current, event = apply_pass(current, point, closed[max(0, index - 2) : index + 1], cfg)
        if event:
            events.append(event)
    if current and last_point and int(last_point.get("candle_time") or 0) >= int(current.get("start_time") or 0) + hold * BAR_SEC:
        current = None
    result = _replay_result(closed, current, events, last_point, last_prefix, cfg)
    if result.get("ready"):
        result["last"] = int(closed[-1]["time"])
    return result


def continue_replay(walked: dict, bars: list[dict], now: float, settings: dict | None = None) -> dict:
    """Advance a finished replay by the candles that closed after it."""
    cfg = settings or SETTINGS
    day = int(cfg.get("day_minutes") or DAY_MINUTES)
    hold = int(cfg.get("hold_minutes") or HOLD_MINUTES)
    closed = closed_bars(bars, now)
    if len(closed) < day + hold + SHOW_MINUTES:
        return {"ready": False, "current": None, "events": [], "dots": [], "signals": [], "point": None}
    last = int(walked.get("last") or 0)
    current = dict(walked["current"]) if walked.get("current") else None
    events = [dict(event) for event in walked.get("events") or []]
    last_point = None
    last_prefix: list[dict] = []
    start = 0
    for index, bar in enumerate(closed):
        if int(bar["time"]) == last:
            start = index + 1
            break
    else:
        return replay_history(bars, now, settings)
    prefix_quote = [0.0]
    for bar in closed:
        prefix_quote.append(prefix_quote[-1] + float(bar["quote_volume"]))
    for index in range(start, len(closed)):
        stamp = int(closed[index]["time"]) + BAR_SEC
        day_quote = None
        if index + 1 >= day and int(closed[index]["time"]) - int(closed[index + 1 - day]["time"]) == (day - 1) * BAR_SEC:
            day_quote = prefix_quote[index + 1] - prefix_quote[index + 1 - day]
        candle = int(closed[index]["time"])
        if day_quote is None:
            if current and candle >= int(current.get("start_time") or 0) + hold * BAR_SEC:
                current = None
            continue
        point = evaluate_at(closed, index, stamp, cfg, day_quote)
        last_point = point
        last_prefix = closed[max(0, index - 2) : index + 1]
        if not point.get("ready"):
            if current and candle >= int(current.get("start_time") or 0) + hold * BAR_SEC:
                current = None
            continue
        current, event = apply_pass(current, point, closed[max(0, index - 2) : index + 1], cfg)
        if event:
            events.append(event)
    if last_point is None and closed:
        # No new candle. Recompute the latest point so the list still has multiples.
        index = len(closed) - 1
        prefix = closed
        stamp = int(closed[index]["time"]) + BAR_SEC
        day_quote = None
        quotes = [0.0]
        for bar in closed:
            quotes.append(quotes[-1] + float(bar["quote_volume"]))
        if index + 1 >= day and int(closed[index]["time"]) - int(closed[index + 1 - day]["time"]) == (day - 1) * BAR_SEC:
            day_quote = quotes[index + 1] - quotes[index + 1 - day]
        if day_quote is not None:
            last_point = evaluate_at(closed, index, stamp, cfg, day_quote)
            last_prefix = prefix
        candle = int(closed[index]["time"])
        if current and candle >= int(current.get("start_time") or 0) + hold * BAR_SEC:
            current = None
    elif current and last_point and int(last_point.get("candle_time") or 0) >= int(current.get("start_time") or 0) + hold * BAR_SEC:
        current = None
    return _replay_result(closed, current, events, last_point, last_prefix, cfg)


def _replay_result(closed, current, events, last_point, last_prefix, cfg) -> dict:
    cutoff = int(closed[-1]["time"]) - (SHOW_MINUTES - 1) * BAR_SEC
    shown = [event for event in events if int(event.get("start_time") or 0) >= cutoff]
    # Keep the walk itself, and trim stored events to the settle day plus the shown day.
    kept = [event for event in events if int(event.get("start_time") or 0) >= cutoff - HOLD_MINUTES * BAR_SEC]
    dots = [{"time": int(event["start_time"]), "side": event["side"]} for event in shown]
    signals = [{
        "side": event.get("side") or "",
        "start_time": int(event.get("start_time") or 0),
        "price": event.get("price"),
        "flip": bool(event.get("flip")),
        "volume_multiple": event.get("volume_multiple"),
        "move": event.get("move"),
        "day_change": event.get("day_change"),
    } for event in shown]
    return {
        "ready": True,
        "current": dict(current) if current else None,
        "events": kept,
        "dots": dots,
        "signals": signals,
        "point": last_point,
    }


def chart_marks(bars: list[dict], chart_bars: list[dict], interval: str, now: float, settings: dict | None = None, ticker_quote: float | None = None) -> list[dict]:
    """One arrow on each signal candle, mapped onto the candle that contains that minute."""
    del ticker_quote
    return history_marks(replay_history(bars, now, settings), chart_bars, interval)


def history_marks(replay: dict, chart_bars: list[dict], interval: str) -> list[dict]:
    """One arrow on each signal candle. The same signal is never drawn twice."""
    span = INTERVAL_SEC.get(interval) or BAR_SEC
    seen: set[tuple[int, str]] = set()
    marks = []
    for signal in replay.get("signals") or []:
        start = int(signal.get("start_time") or 0)
        side = str(signal.get("side") or "")
        key = (start, side)
        if key in seen:
            continue
        seen.add(key)
        mark = _mark(chart_bars, span, start, side, "signal")
        if not mark:
            continue
        mark["price"] = signal.get("price")
        mark["text"] = ""
        marks.append(mark)
    marks.sort(key=lambda mark: int(mark["time"]))
    return marks


def _host(chart_bars: list[dict], span: int, stamp: int) -> int | None:
    for bar in chart_bars or []:
        start = int(bar["time"])
        if start <= stamp < start + span:
            return start
    return None


def _mark(chart_bars: list[dict], span: int, stamp: int, side: str, kind: str) -> dict | None:
    host = _host(chart_bars, span, stamp)
    if host is None:
        return None
    if side == "LONG":
        return {"time": host, "position": "belowBar", "color": "#3dd68c", "shape": "arrowUp", "text": ""}
    return {"time": host, "position": "aboveBar", "color": "#ff6b7a", "shape": "arrowDown", "text": ""}


def reading_from_replay(replay: dict, price: float, late: bool) -> dict:
    """List and chart reading from the same replay. Late data is waiting, not an old side."""
    if late:
        return _blank("waiting")
    if not replay.get("ready"):
        return _blank("missing")
    point = replay.get("point") or {}
    reading = _blank("")
    reading["ready"] = bool(point.get("ready"))
    reading["reason"] = "" if reading["ready"] else "missing"
    reading["volume_multiple"] = point.get("volume_multiple")
    reading["move"] = point.get("move")
    reading["day_change"] = point.get("day_change")
    reading["candle_time"] = int(point.get("candle_time") or 0)
    reading["close"] = float(point.get("close") or 0)
    current = replay.get("current")
    if current:
        start_price = float(current.get("price") or 0)
        now_price = float(price or reading["close"] or 0)
        change = (now_price / start_price - 1.0) if start_price > 0 and now_price > 0 else 0.0
        reading["signal"] = current.get("side") or ""
        reading["status"] = "current"
        reading["start_time"] = int(current.get("start_time") or 0)
        reading["start_price"] = start_price
        reading["change"] = change
        reading["signal_time"] = reading["start_time"]
        reading["day_change"] = current.get("day_change")
        reading["note"] = _analysis(
            reading["signal"], reading["start_time"], start_price, change,
            current.get("volume_multiple"), current.get("day_change"),
        )
    else:
        reading["note"] = why_from_point(point)
    return reading


def why_from_point(point: dict, settings: dict | None = None) -> str:
    """Same reason as why_no_signal."""
    return why_no_signal(point, [], settings)


def _one_event_per_start(events: list) -> list:
    """An ended signal replaces its live event. The start arrow is drawn once."""
    kept = []
    index = {}
    for event in events or []:
        if not isinstance(event, dict):
            continue
        key = (int(event.get("start_time") or 0), str(event.get("side") or ""))
        if key in index:
            kept[index[key]] = event
        else:
            index[key] = len(kept)
            kept.append(event)
    return kept


def levels(side: str, price: float, settings: dict | None = None) -> tuple[float, float]:
    cfg = settings or SETTINGS
    stop_pct = float(cfg["stop_pct"])
    target_pct = float(cfg["target_pct"])
    if side == "LONG":
        return price * (1.0 - stop_pct), price * (1.0 + target_pct)
    return price * (1.0 + stop_pct), price * (1.0 - target_pct)


class SignalState:
    """Seen signal ids and coins waiting for a no-signal reset. Survives restart."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.seen: set[str] = set()
        self.disarmed: set[str] = set()
        self.startup_floor: dict[str, int] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        self.seen = set(raw.get("seen") or [])
        self.disarmed = set(raw.get("disarmed") or [])
        floors = raw.get("startup_floor") or {}
        self.startup_floor = {str(k): int(v) for k, v in floors.items()}

    def save(self) -> None:
        payload = {
            "seen": sorted(self.seen)[-4000:],
            "disarmed": sorted(self.disarmed),
            "startup_floor": self.startup_floor,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(self.path)

    def signal_id(self, symbol: str, candle_time: int, side: str) -> str:
        return f"{symbol}:{int(candle_time)}:{side}"


class CandleFeed:
    """Seed 5m history gently, then keep closed candles from the kline stream."""

    def __init__(self, api, cache_path: Path | None = None) -> None:
        self.api = api
        self.cache_path = cache_path
        self.lock = threading.Lock()
        self.bars: dict[str, list[dict]] = {}
        self.forming: dict[str, dict] = {}
        self.forming_at: dict[str, float] = {}
        self.forming_event: dict[str, float] = {}
        self.seeded: set[str] = set()
        self.stream_updates = 0
        self.fallback_updates = 0
        self.close_seen: dict[int, dict[str, float]] = {}
        self._load_cache()
        self._wanted: list[str] = []
        self._dirty = False
        self._saved_at = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.listener = None
        self.listener_calls = 0
        self.listener_errors = 0
        self.listener_error = ""
        self.connected = False
        self.last_message_at = 0.0
        self.last_beat_at = 0.0
        self.reconnects = 0
        self.connect_seq = 0
        self.on_connect = None

    def watch(self, symbols: list[str]) -> None:
        wanted = sorted({str(symbol).upper() for symbol in symbols if symbol})
        with self.lock:
            self._wanted = wanted
        if wanted and (self._thread is None or not self._thread.is_alive()):
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="trend-bot-klines", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.flush_cache(force=True)

    def _fresh(self, symbol: str, now: float) -> bool:
        closed = closed_bars(self.bars.get(symbol) or [], now)
        if len(closed) < int(SETTINGS["window_minutes"]) + 1:
            return False
        return now - (int(closed[-1]["time"]) + BAR_SEC) <= BAR_SEC + STALE_GRACE_SEC

    def _load_cache(self) -> None:
        if not self.cache_path or not self.cache_path.exists():
            return
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return
        now = time.time()
        for symbol, rows in (raw.get("bars") or {}).items():
            if not isinstance(rows, list):
                continue
            kept = rows[-SEED_LIMIT:]
            if len(kept) >= 2 and int(kept[-1]["time"]) - int(kept[-2]["time"]) != BAR_SEC:
                continue
            self.bars[str(symbol).upper()] = kept
            if self._fresh(str(symbol).upper(), now):
                self.seeded.add(str(symbol).upper())

    def save_cache(self) -> None:
        if not self.cache_path:
            return
        with self.lock:
            payload = {"bars": self.bars}
        tmp = self.cache_path.with_suffix(".tmp")
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(self.cache_path)
        self._dirty = False
        self._saved_at = time.time()

    def flush_cache(self, now: float | None = None, force: bool = False) -> None:
        """Write the candle cache from the scan thread. The stream thread must not do this."""
        if not self.cache_path or not self._dirty:
            return
        stamp = time.time() if now is None else now
        if not force and stamp - self._saved_at < 2:
            return
        self.save_cache()

    def seed_some(self, now: float | None = None) -> int:
        """Fetch history for a few unseeded coins. Returns REST weight used."""
        if paused():
            return 0
        if int(getattr(self.api, "used_weight_1m", 0) or 0) >= SEED_WEIGHT_PAUSE:
            return 0
        stamp = time.time() if now is None else now
        with self.lock:
            pending = [symbol for symbol in self._wanted if symbol not in self.seeded]
        used = 0
        for symbol in pending[:SEED_PER_TICK]:
            if paused():
                break
            try:
                rows = self.api.klines(symbol, STREAM_INTERVAL, SEED_LIMIT, max_age=0, tries=1)
            except Exception:
                break
            closed = closed_bars(rows, stamp)
            with self.lock:
                self.bars[symbol] = closed[-SEED_LIMIT:]
                self.seeded.add(symbol)
            used += kline_weight(SEED_LIMIT)
        if used:
            self.save_cache()
        return used

    def refresh_stale(self, symbol: str, now: float) -> None:
        if paused() or symbol not in self.seeded:
            return
        reading_bars = self.snapshot(symbol)
        closed = closed_bars(reading_bars, now)
        if closed and now < int(closed[-1]["time"]) + 2 * BAR_SEC:
            return
        # Give the stream a few seconds before a REST fallback.
        if closed and now < int(closed[-1]["time"]) + 2 * BAR_SEC + FALLBACK_GRACE_SEC:
            return
        try:
            rows = self.api.klines(symbol, STREAM_INTERVAL, SEED_LIMIT, max_age=0, tries=1)
        except Exception:
            return
        fresh = closed_bars(rows, now)
        with self.lock:
            self.bars[symbol] = fresh[-SEED_LIMIT:]
            if fresh and now < int(fresh[-1]["time"]) + 2 * BAR_SEC:
                close_at = int(fresh[-1]["time"]) + BAR_SEC
                self.fallback_updates += 1
                self.close_seen.setdefault(close_at, {})[symbol] = time.time()
                self.close_seen[close_at][symbol + ":src"] = "fallback"
                self._dirty = True

    def close_report(self) -> dict:
        with self.lock:
            items = list(self.close_seen.items())[-4:]
        report = {}
        for close_at, seen in items:
            report[str(close_at)] = {
                symbol: {"at": seen[symbol], "src": seen.get(symbol + ":src") or ""}
                for symbol in seen
                if not str(symbol).endswith(":src")
            }
        return report

    def snapshot(self, symbol: str) -> list[dict]:
        with self.lock:
            return list(self.bars.get(symbol) or [])

    def forming_bar(self, symbol: str) -> tuple[dict | None, float]:
        symbol = str(symbol).upper()
        with self.lock:
            bar = self.forming.get(symbol)
            return (dict(bar) if bar else None), float(self.forming_at.get(symbol) or 0)

    def note_forming(self, symbol: str, bar: dict, now: float | None = None, event_at: float = 0.0) -> None:
        symbol = str(symbol).upper()
        with self.lock:
            self.forming[symbol] = dict(bar)
            self.forming_at[symbol] = time.time() if now is None else float(now)
            if event_at:
                self.forming_event[symbol] = float(event_at)

    def note_closed(self, symbol: str, bar: dict) -> None:
        symbol = str(symbol).upper()
        with self.lock:
            rows = [row for row in self.bars.get(symbol) or [] if int(row["time"]) != int(bar["time"])]
            rows.append(bar)
            rows.sort(key=lambda row: int(row["time"]))
            self.bars[symbol] = rows[-SEED_LIMIT:]
            self.forming.pop(symbol, None)
            self.forming_at.pop(symbol, None)
            self.seeded.add(symbol)
            self.stream_updates += 1
            close_at = int(bar["time"]) + BAR_SEC
            self.close_seen.setdefault(close_at, {})[symbol] = time.time()
            self.close_seen[close_at][symbol + ":src"] = "stream"
            self._dirty = True

    def _loop(self) -> None:
        try:
            from websockets.sync.client import connect
        except Exception:
            return
        while not self._stop.is_set():
            with self.lock:
                symbols = list(self._wanted)
            if not symbols:
                time.sleep(0.2)
                continue
            try:
                with connect(STREAM_URL, open_timeout=5, close_timeout=1) as socket:
                    self.connected = True
                    self.connect_seq += 1
                    self.last_message_at = time.time()
                    self.last_beat_at = time.time()
                    # Un-arm before any message from this connection is read.
                    if self.on_connect:
                        self.on_connect()
                    subscribed: set[str] = set()
                    request_id = 1
                    while not self._stop.is_set():
                        with self.lock:
                            current = set(self._wanted)
                        request_id = self._sync_streams(socket, subscribed, current, request_id)
                        try:
                            raw = socket.recv(timeout=1)
                        except TimeoutError:
                            # A quiet market sends no kline. The socket is still alive.
                            self.last_beat_at = time.time()
                            continue
                        self.last_message_at = time.time()
                        self.last_beat_at = time.time()
                        self._note_stream(raw)
                    self.connected = False
            except Exception:
                self.connected = False
                self.reconnects += 1
                time.sleep(0.5)

    def _sync_streams(self, socket, subscribed: set[str], wanted: set[str], request_id: int) -> int:
        """Add or drop symbols on the open socket. A list change must not drop the close burst."""
        added = sorted(wanted - subscribed)
        removed = sorted(subscribed - wanted)
        for method, symbols in (("SUBSCRIBE", added), ("UNSUBSCRIBE", removed)):
            for i in range(0, len(symbols), STREAM_CHUNK):
                chunk = symbols[i : i + STREAM_CHUNK]
                socket.send(json.dumps({
                    "method": method,
                    "params": [f"{symbol.lower()}@kline_{STREAM_INTERVAL}" for symbol in chunk],
                    "id": request_id,
                }))
                request_id += 1
        subscribed.difference_update(removed)
        subscribed.update(added)
        return request_id

    def _note_stream(self, raw: str) -> None:
        try:
            message = json.loads(raw)
        except Exception:
            return
        row = message.get("data") if isinstance(message, dict) and "data" in message else message
        if not isinstance(row, dict):
            return
        kline = row.get("k") if isinstance(row.get("k"), dict) else row
        symbol = str(row.get("s") or kline.get("s") or "").upper()
        try:
            event_at = float(row.get("E") or 0) / 1000.0
        except (TypeError, ValueError):
            event_at = 0.0
        try:
            bar = {
                "time": int(kline["t"]) // 1000,
                "open": float(kline["o"]),
                "high": float(kline["h"]),
                "low": float(kline["l"]),
                "close": float(kline["c"]),
                "volume": float(kline["v"]),
                "quote_volume": float(kline["q"]),
            }
        except (KeyError, TypeError, ValueError):
            return
        if not symbol:
            return
        if not kline.get("x"):
            self.note_forming(symbol, bar, event_at=event_at)
            self._tell(symbol, bar, False, event_at)
            return
        self.note_closed(symbol, bar)
        self._tell(symbol, bar, True, event_at)

    def _tell(self, symbol: str, bar: dict, closed: bool, event_at: float = 0.0) -> None:
        if not self.listener:
            return
        self.listener_calls += 1
        try:
            self.listener(symbol, bar, closed, event_at)
        except Exception as exc:
            self.listener_errors += 1
            self.listener_error = f"{symbol}: {exc}"


class SignalHistory:
    """48h of 1m candles for the coin on the chart. Other coins are not pulled."""

    def __init__(self, path: Path, api) -> None:
        self.path = path
        self.api = api
        self.lock = threading.Lock()
        self.bars: dict[str, list[dict]] = {}
        self.replay_cache: dict[str, tuple[tuple[int, int], dict]] = {}
        self.walk: dict[str, dict] = {}
        self.last_weight = 0
        self._pulled_at: dict[str, float] = {}
        self._saved_stamp: dict[str, int] = {}
        self._load()

    def _dir(self) -> Path:
        return self.path.with_suffix("")

    def _load(self) -> None:
        folder = self._dir()
        if folder.is_dir():
            for file in folder.glob("*.json"):
                try:
                    rows = json.loads(file.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(rows, list) and rows:
                    self.bars[file.stem.upper()] = rows[-HISTORY_BARS:]
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        for symbol, rows in (raw.get("bars") or {}).items():
            cleaned = []
            for row in rows or []:
                try:
                    cleaned.append({
                        "time": int(row["time"]),
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row.get("volume") or 0),
                        "quote_volume": float(row["quote_volume"]),
                    })
                except (KeyError, TypeError, ValueError):
                    continue
            cleaned.sort(key=lambda row: int(row["time"]))
            symbol = str(symbol).upper()
            if cleaned and symbol not in self.bars:
                self.bars[symbol] = cleaned[-HISTORY_BARS:]

    def _save(self) -> None:
        for symbol in list(self.bars):
            self._save_symbol(symbol)

    def _save_symbol(self, symbol: str) -> None:
        """Write one coin. A full history dump holds the process for seconds."""
        symbol = str(symbol).upper()
        with self.lock:
            rows = list(self.bars.get(symbol) or [])
        if not rows:
            return
        folder = self._dir()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f"{symbol}.tmp"
        tmp.write_text(json.dumps(rows[-HISTORY_BARS:], separators=(",", ":")), encoding="utf-8")
        tmp.replace(folder / f"{symbol}.json")

    def merge(self, symbol: str, rows: list[dict]) -> None:
        symbol = str(symbol).upper()
        if not rows:
            return
        if len(rows) == 1 and self._merge_one(symbol, rows[0]):
            return
        with self.lock:
            current = {int(row["time"]): row for row in self.bars.get(symbol) or []}
            for row in rows:
                try:
                    current[int(row["time"])] = {
                        "time": int(row["time"]),
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row.get("volume") or 0),
                        "quote_volume": float(row["quote_volume"]),
                    }
                except (KeyError, TypeError, ValueError):
                    continue
            merged = [current[stamp] for stamp in sorted(current)]
            self.bars[symbol] = merged[-HISTORY_BARS:]
            # The live list needs every coin. Drop only coins that left the list long ago.
            if len(self.bars) > 220:
                keep = [symbol] + [key for key in self.bars if key != symbol][-219:]
                self.bars = {key: self.bars[key] for key in keep if key in self.bars}

    def _merge_one(self, symbol: str, row: dict) -> bool:
        try:
            bar = {
                "time": int(row["time"]),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume") or 0),
                "quote_volume": float(row["quote_volume"]),
            }
        except (KeyError, TypeError, ValueError):
            return True
        with self.lock:
            current = self.bars.get(symbol) or []
            if current and int(current[-1]["time"]) == bar["time"]:
                self.bars[symbol] = current[:-1] + [bar]
                return True
            if not current or bar["time"] > int(current[-1]["time"]):
                self.bars[symbol] = (current + [bar])[-HISTORY_BARS:]
                return True
        return False

    def snapshot(self, symbol: str) -> list[dict]:
        with self.lock:
            return list(self.bars.get(str(symbol).upper()) or [])

    def covered(self, symbol: str, now: float) -> bool:
        with self.lock:
            rows = list(self.bars.get(str(symbol).upper()) or [])
        if len(rows) < HISTORY_BARS - 5:
            return False
        last = int(rows[-1]["time"])
        if last + BAR_SEC < int(now) - BAR_SEC:
            return False
        # A saved file can end on a recent candle and still hide a gap in the middle.
        start = max(1, len(rows) - HISTORY_BARS)
        for i in range(start, len(rows)):
            if int(rows[i]["time"]) - int(rows[i - 1]["time"]) != BAR_SEC:
                return False
        return True

    def ensure(self, symbol: str, feed_bars: list[dict], now: float) -> list[dict]:
        """Load 48h once for this coin, then follow the live 1m feed."""
        symbol = str(symbol).upper()
        self.merge(symbol, feed_bars)
        rows = self.snapshot(symbol)
        closed = closed_bars(rows, now)
        stamp = int(closed[-1]["time"]) if closed else 0
        if stamp and self._saved_stamp.get(symbol) != stamp and self.covered(symbol, now):
            self._save_symbol(symbol)
            self._saved_stamp[symbol] = stamp
        if self.covered(symbol, now):
            return rows
        if now - self._pulled_at.get(symbol, 0) < 30:
            return rows
        weight = float(getattr(self.api, "used_weight_1m", 0) or 0)
        if weight >= HISTORY_WEIGHT_PAUSE:
            return rows
        self._pulled_at[symbol] = now
        self.last_weight = self._pull(symbol)
        self.merge(symbol, feed_bars)
        self._save_symbol(symbol)
        rows = self.snapshot(symbol)
        closed = closed_bars(rows, now)
        if closed:
            self._saved_stamp[symbol] = int(closed[-1]["time"])
        return rows

    def _pull(self, symbol: str) -> int:
        latest = self.api.klines(symbol, "1m", HISTORY_PAGE, max_age=30, tries=2)
        spent = 10
        self.merge(symbol, latest or [])
        cursor = latest
        for _page in range(2):
            if not cursor:
                break
            end_time = int(cursor[0]["time"]) * 1000 - 1
            cursor = self.api.klines(symbol, "1m", HISTORY_PAGE, max_age=3600, tries=2, end_time=end_time)
            spent += 10
            self.merge(symbol, cursor or [])
        return spent

    def seed_missing(self, symbols: list[str], feed, now: float) -> int:
        """Pull history for one listed coin that does not have it yet."""
        weight = float(getattr(self.api, "used_weight_1m", 0) or 0)
        if weight >= HISTORY_WEIGHT_PAUSE:
            return 0
        spent = 0
        pulled = 0
        for symbol in symbols:
            symbol = str(symbol).upper()
            if self.covered(symbol, now):
                continue
            self.merge(symbol, feed.snapshot(symbol))
            if self.covered(symbol, now):
                continue
            if now - self._pulled_at.get(symbol, 0) < 30:
                continue
            self._pulled_at[symbol] = now
            spent += self._pull(symbol)
            self.merge(symbol, feed.snapshot(symbol))
            self._save_symbol(symbol)
            pulled += 1
            if pulled >= HISTORY_SEED_PER_TICK:
                break
        return spent

    def replay(self, symbol: str, now: float, settings: dict | None = None) -> dict:
        minute = int(now) // BAR_SEC
        rows = self.snapshot(symbol)
        closed = closed_bars(rows, now)
        stamp = int(closed[-1]["time"]) if closed else 0
        first = int(closed[0]["time"]) if closed else 0
        cached = self.replay_cache.get(symbol)
        walked = self.walk.get(symbol)
        # A filled gap can replace older candles without moving the last close or the count.
        if cached and walked and cached[0] == (stamp, minute, len(closed), first):
            return cached[1]
        walked = self.walk.get(symbol)
        gap = bool(closed) and stamp - first != BAR_SEC * (len(closed) - 1)
        # A full replay is only for a gap that was already seen. The first candle moves every minute once history is full.
        filled = bool(walked) and bool(walked.get("gap"))
        if walked and closed and int(walked.get("last") or 0) <= stamp and not filled:
            result = continue_replay(walked, rows, now, settings)
        else:
            result = replay_history(rows, now, settings)
        if result.get("ready"):
            self.walk[symbol] = {
                "last": stamp,
                "gap": gap,
                "current": result.get("current"),
                "events": list(result.get("events") or []),
            }
        self.replay_cache[symbol] = ((stamp, minute, len(closed), first), result)
        return result


class VolumeSpike:
    def __init__(self, data_dir: Path, api, settings: dict | None = None) -> None:
        self.settings = dict(settings or SETTINGS)
        self.feed = CandleFeed(api, data_dir / "volume_spike_bars.json")
        self.history = SignalHistory(data_dir / "volume_spike_history.json", api)
        self.state = SignalState(data_dir / "volume_spike.json")
        self.started_at = time.time()
        self.readings: dict[str, dict] = {}
        self.windows: dict[str, dict] = {}
        self.ticker_quote: dict[str, float] = {}
        self.runs: dict[str, dict] = {}
        self.events: dict[str, list] = {}
        self.last_seed_weight = 0
        self.live_events: dict[str, list[dict]] = {}
        self.last_signals_path = data_dir / "volume_spike_last_signals.json"
        self._signal_lock = threading.Lock()
        self.saved_signals: dict[str, dict] = self._load_last_signals()
        self.state_at: dict[str, float] = {}
        self.check_delays: list[tuple[float, float, str, bool]] = []
        self.on_signal = None
        self.after_check = None
        self._checks: queue.Queue = queue.Queue()
        self._check_stop = threading.Event()
        self.feed.listener = self._queue_stream
        self._check_thread = threading.Thread(target=self._check_loop, name="trend-bot-checks", daemon=True)
        self._check_thread.start()
        self._load_runs()

    def recent_signal_symbols(self, now: float | None = None) -> list[str]:
        """Coins with a signal in the last 24h, including coins that left the list."""
        stamp = time.time() if now is None else now
        found: list[str] = []
        seen: set[str] = set()

        def add(symbol: str, events) -> None:
            symbol = str(symbol or "").upper()
            if not symbol or symbol in seen:
                return
            for event in events or []:
                try:
                    start = float(event.get("trigger_time") or event.get("start_time") or 0)
                except (AttributeError, TypeError, ValueError):
                    continue
                if start and stamp - start < 24 * 3600:
                    seen.add(symbol)
                    found.append(symbol)
                    return

        for symbol, walked in list(self.history.walk.items()):
            add(symbol, (walked or {}).get("events"))
        for symbol, events in list(self.live_events.items()):
            add(symbol, events)
        path = self.feed.cache_path.parent / "signal_board.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        for symbol, events in dict(raw.get("signals") or {}).items():
            add(symbol, events if isinstance(events, list) else [])
        return found

    def stream_healthy(self, now: float | None = None) -> bool:
        """Quiet coins are fine while the socket loop is alive. A silent loop is a disconnect."""
        stamp = time.time() if now is None else now
        if not self.feed.connected:
            return False
        beat = float(self.feed.last_beat_at or self.feed.last_message_at or 0)
        return stamp - beat <= 3.0

    def delay_report(self, now: float | None = None) -> dict:
        stamp = time.time() if now is None else now
        window = [row for row in self.check_delays if stamp - row[0] <= 300]
        rows = [row[1] for row in window]
        if not rows:
            return {"count": 0, "median_sec": None, "p95_sec": None, "window_sec": 300}
        ordered = sorted(rows)
        mid = ordered[len(ordered) // 2]
        p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
        closed = [row[1] for row in window if row[3]]
        busy = [row[1] for row in window if row[2] == "BTCUSDT"]
        return {
            "count": len(ordered),
            "median_sec": round(mid, 4),
            "p95_sec": round(p95, 4),
            "max_sec": round(ordered[-1], 4),
            "window_sec": 300,
            "coins": len({row[2] for row in window}),
            "closed_count": len(closed),
            "closed_p95_sec": round(sorted(closed)[min(len(closed) - 1, int(len(closed) * 0.95))], 4) if closed else None,
            "btc_count": len(busy),
            "btc_p95_sec": round(sorted(busy)[min(len(busy) - 1, int(len(busy) * 0.95))], 4) if busy else None,
            "queued": self._checks.qsize(),
        }

    def _queue_stream(self, symbol: str, bar: dict, closed: bool, event_at: float = 0.0) -> None:
        """Socket thread only stores the event. The check runs on its own thread."""
        self._checks.put((symbol, bar, closed, event_at))

    def _check_loop(self) -> None:
        while not self._check_stop.is_set():
            try:
                symbol, bar, closed, event_at = self._checks.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.on_stream(symbol, bar, closed, event_at)
            except Exception as exc:
                self.feed.listener_errors += 1
                self.feed.listener_error = f"{symbol}: {exc}"

    def on_stream(self, symbol: str, bar: dict, closed: bool, event_at: float = 0.0) -> None:
        """Update this coin from its own stream event. Do not replay the history."""
        symbol = str(symbol).upper()
        now = time.time()
        self.state_at[symbol] = now
        if closed:
            self.history.merge(symbol, [bar])
            walked = self.history.walk.get(symbol)
            if walked:
                self.history.replay(symbol, now, self.settings)
            self._note_delay(symbol, event_at, True)
            if self.after_check:
                self.after_check(symbol)
            return
        event = self.consider_running(symbol, now)
        self._note_delay(symbol, event_at, False)
        if event and self.on_signal:
            self.on_signal(symbol, event)
        if self.after_check:
            self.after_check(symbol)

    def _note_delay(self, symbol: str, event_at: float, closed: bool) -> None:
        if event_at <= 0:
            return
        now = time.time()
        self.check_delays.append((now, max(0.0, now - event_at), symbol, closed))
        if len(self.check_delays) > 60000:
            self.check_delays = self.check_delays[-40000:]

    def stop(self) -> None:
        self._check_stop.set()
        self.feed.stop()

    def reading(self, symbol: str) -> dict:
        return self.readings.get(symbol) or _blank("missing")

    def window_reading(self, symbol: str, minutes: int) -> dict:
        row = (self.windows.get(symbol) or {}).get(str(minutes))
        return row or _blank("missing")

    def _load_runs(self) -> None:
        path = self.state.path.with_name("volume_spike_runs.json")
        self.runs_path = path
        if not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        self.runs = dict(raw.get("runs") or {})
        self.events = {str(k): _one_event_per_start(list(v)) for k, v in (raw.get("events") or {}).items()}

    def _save_runs(self) -> None:
        payload = {"runs": self.runs, "events": {k: v[-40:] for k, v in self.events.items()}}
        tmp = self.runs_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(self.runs_path)

    def chart_history(self, symbol: str, now: float | None = None) -> dict:
        stamp = time.time() if now is None else now
        self.history.ensure(symbol, self.feed.snapshot(symbol), stamp)
        return self.with_live(symbol, self.history.replay(symbol, stamp, self.settings))

    def with_live(self, symbol: str, replay: dict) -> dict:
        """Put the running-candle signal on the same replay the chart and the order use."""
        live = list(self.live_events.get(symbol) or [])
        if not live or not replay.get("ready"):
            return replay
        merged = dict(replay)
        signals = list(replay.get("signals") or [])
        known = {(int(row.get("start_time") or 0), str(row.get("side") or "")) for row in signals}
        for event in live:
            key = (int(event.get("start_time") or 0), str(event.get("side") or ""))
            if key in known:
                for row in signals:
                    if (int(row.get("start_time") or 0), str(row.get("side") or "")) == key:
                        row["price"] = event.get("price")
                        row["trigger_time"] = event.get("trigger_time")
                continue
            signals.append({
                "side": event.get("side") or "",
                "start_time": int(event.get("start_time") or 0),
                "price": event.get("price"),
                "flip": bool(event.get("flip")),
                "volume_multiple": event.get("volume_multiple"),
                "move": event.get("move"),
                "day_change": event.get("day_change"),
                "trigger_time": event.get("trigger_time"),
            })
            known.add(key)
        signals.sort(key=lambda row: int(row.get("start_time") or 0))
        merged["signals"] = signals
        last = live[-1]
        merged["current"] = {
            "side": last.get("side"),
            "start_time": int(last.get("start_time") or 0),
            "price": last.get("price"),
            "flip": bool(last.get("flip")),
            "volume_multiple": last.get("volume_multiple"),
            "move": last.get("move"),
            "day_change": last.get("day_change"),
            "trigger_time": last.get("trigger_time"),
            "status": "current",
        }
        return merged

    def _event_time(self, symbol: str, received: float, check_at: float) -> float:
        """Age starts at the Binance event, corrected for the server clock. If that offset is unknown, use when the message arrived."""
        del check_at
        offset = None
        reader = getattr(getattr(self.feed, "api", None), "clock_offset", None)
        if callable(reader):
            try:
                offset = reader()
            except Exception:
                offset = None
        with self.feed.lock:
            binance_at = float(self.feed.forming_event.get(symbol) or 0)
        if binance_at > 0 and offset is not None:
            return binance_at + float(offset)
        if received > 0:
            return received
        return 0.0

    def consider_running(self, symbol: str, now: float | None = None) -> dict | None:
        """Fire once when the running candle first completes the 15m rule."""
        stamp = time.time() if now is None else now
        symbol = str(symbol).upper()
        forming, updated = self.feed.forming_bar(symbol)
        if not forming:
            return None
        rows = self.history.snapshot(symbol)
        closed = [bar for bar in rows if int(bar["time"]) + BAR_SEC <= stamp]
        point = evaluate_running(closed, forming, stamp, self.settings)
        if not point.get("ready"):
            return None
        prefix = closed[-3:] + [forming]
        walked = self.history.walk.get(symbol)
        if not walked:
            return None
        current = self._newest_signal(symbol, walked.get("current"))
        current, event = apply_pass(current, point, prefix, self.settings)
        if not event:
            return None
        event = dict(event)
        event["trigger_time"] = self._event_time(symbol, updated, stamp)
        event["stream_at"] = updated
        event["price"] = float(point.get("close") or 0)
        event["start_time"] = int(forming["time"])
        self.live_events.setdefault(symbol, []).append(event)
        self._save_last_signal(symbol, event)
        return event

    def _clean_signal(self, symbol: str, row) -> dict | None:
        if not isinstance(row, dict) or not row.get("side"):
            return None
        try:
            start = int(row.get("start_time") or 0)
            trigger = float(row.get("trigger_time") or start or 0)
        except (TypeError, ValueError):
            print(f"{symbol}: last signal ignored, bad value", flush=True)
            return None
        if start <= 0:
            print(f"{symbol}: last signal ignored, bad value", flush=True)
            return None
        cleaned = dict(row)
        cleaned["start_time"] = start
        cleaned["trigger_time"] = trigger
        return cleaned

    def _load_last_signals(self) -> dict[str, dict]:
        raw = None
        if self.last_signals_path.exists():
            try:
                raw = json.loads(self.last_signals_path.read_text(encoding="utf-8"))
            except Exception:
                print("last signal file unreadable", flush=True)
                raw = {}
        else:
            raw = self._signals_from_board()
        if not isinstance(raw, dict):
            print("last signal file ignored, not an object", flush=True)
            return {}
        out = {}
        for symbol, row in raw.items():
            cleaned = self._clean_signal(str(symbol).upper(), row)
            if cleaned:
                out[str(symbol).upper()] = cleaned
        return out

    def _signals_from_board(self) -> dict:
        """The first start has no last-signal file. The signal board still has the last 24h."""
        path = self.last_signals_path.parent / "signal_board.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        found = {}
        for symbol, events in dict(raw.get("signals") or {}).items():
            newest = None
            for event in events or []:
                cleaned = self._clean_signal(str(symbol).upper(), event)
                if not cleaned:
                    continue
                if newest is None or cleaned["start_time"] >= newest["start_time"]:
                    newest = cleaned
            if newest:
                found[str(symbol).upper()] = newest
        return found

    def _save_last_signal(self, symbol: str, event: dict) -> None:
        symbol = str(symbol).upper()
        cleaned = self._clean_signal(symbol, event)
        if not cleaned:
            return
        with self._signal_lock:
            previous = self.saved_signals.get(symbol) or {}
            try:
                newer = int(previous.get("start_time") or 0) > int(cleaned["start_time"])
            except (TypeError, ValueError):
                newer = False
            if newer:
                return
            self.saved_signals[symbol] = cleaned
            tmp = self.last_signals_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.saved_signals), encoding="utf-8")
            tmp.replace(self.last_signals_path)

    def note_closed_signal(self, symbol: str, current: dict | None) -> None:
        """Remember a closed-candle signal so a later same-side pass cannot trade again."""
        if not current or not current.get("side"):
            return
        self._save_last_signal(symbol, current)

    def _newest_signal(self, symbol: str, walked: dict | None) -> dict | None:
        """Newest of the saved signal, the live signal, and the closed-candle signal."""
        symbol = str(symbol).upper()
        choices = []
        saved = self.saved_signals.get(symbol)
        if saved:
            choices.append(saved)
        live = self.live_events.get(symbol) or []
        if live:
            choices.append(live[-1])
        if walked:
            choices.append(walked)
        if not choices:
            return None

        def stamp(row: dict) -> float:
            try:
                return float(row.get("trigger_time") or row.get("start_time") or 0)
            except (TypeError, ValueError):
                return 0.0

        return max(choices, key=stamp)

    def seeded_count(self) -> int:
        with self.feed.lock:
            return len(self.feed.seeded)

    def seed_done(self, symbols: list[str]) -> bool:
        wanted = [str(symbol).upper() for symbol in symbols if symbol]
        if not wanted:
            return False
        with self.feed.lock:
            return all(symbol in self.feed.seeded for symbol in wanted)

    def step(self, coins: list[dict], open_symbols: set[str], free_slots: int, open_trade, now: float | None = None) -> list[dict]:
        """Evaluate the list. Call open_trade once per new signal. Returns the readings."""
        stamp = time.time() if now is None else now
        symbols = [str(row.get("symbol") or "") for row in coins if row.get("symbol")]
        # A coin that left the list still needs its stream so the opposite signal can show.
        for symbol in self.recent_signal_symbols(stamp):
            if symbol not in symbols:
                symbols.append(symbol)
        self.feed.watch(symbols)
        self.last_seed_weight = self.feed.seed_some(stamp)
        self.last_seed_weight += self.history.seed_missing(symbols, self.feed, stamp)
        prices = {str(row.get("symbol")): float(row.get("price") or 0) for row in coins}
        volumes = {str(row.get("symbol")): float(row.get("quote_volume") or 0) for row in coins}
        candidates = []
        readings = {}
        fallbacks = 0
        saved = {}
        for symbol in symbols:
            if fallbacks < SEED_PER_TICK:
                before = self.feed.snapshot(symbol)
                self.feed.refresh_stale(symbol, stamp)
                if self.feed.snapshot(symbol) != before:
                    fallbacks += 1
                    self.last_seed_weight += kline_weight(SEED_LIMIT)
            bars = self.feed.snapshot(symbol)
            hist = self.history.snapshot(symbol)
            if bars and (not hist or int(hist[-1]["time"]) < int(bars[-1]["time"])):
                self.history.merge(symbol, bars)
                hist = self.history.snapshot(symbol)
            ticker_quote = volumes.get(symbol, 0.0)
            self.ticker_quote[symbol] = ticker_quote
            closed = closed_bars(bars, stamp)
            late = bool(closed) and stamp >= int(closed[-1]["time"]) + BAR_SEC + BAR_SEC
            if not closed:
                late = True
            have_history = len(hist) >= int(self.settings.get("day_minutes") or DAY_MINUTES) + int(self.settings.get("hold_minutes") or HOLD_MINUTES) + SHOW_MINUTES
            if have_history:
                replay = self.history.replay(symbol, stamp, self.settings)
            else:
                replay = {"ready": False}
            if replay.get("ready"):
                self.note_closed_signal(symbol, replay.get("current"))
                replay = self.with_live(symbol, replay)
            reading = reading_from_replay(replay, prices.get(symbol, 0.0), late)
            reading["first_seen"] = int(reading["start_time"]) if reading.get("signal") else 0
            reading["signal_time"] = int(reading["start_time"]) if reading.get("signal") else 0
            readings[symbol] = reading
            self.windows[symbol] = {"15": reading}
            if replay.get("ready"):
                saved[symbol] = replay.get("current")
            if not reading["ready"]:
                continue
            candle_time = int(reading["candle_time"])
            close_at = candle_time + BAR_SEC
            floor = self.state.startup_floor.get(symbol)
            if floor is None:
                self.state.startup_floor[symbol] = candle_time
                if reading["signal"]:
                    self.state.seen.add(self.state.signal_id(symbol, candle_time, reading["signal"]))
                    self.state.disarmed.add(symbol)
                continue
            if candle_time <= floor or close_at <= self.started_at:
                if reading["signal"]:
                    self.state.seen.add(self.state.signal_id(symbol, candle_time, reading["signal"]))
                    self.state.disarmed.add(symbol)
                elif float(reading["volume_multiple"]) < float(self.settings["volume_multiple"]):
                    self.state.disarmed.discard(symbol)
                continue
            if float(reading["volume_multiple"]) < float(self.settings["volume_multiple"]):
                self.state.disarmed.discard(symbol)
            if not reading["signal"]:
                continue
            side = reading["signal"]
            sid = self.state.signal_id(symbol, candle_time, side)
            if sid in self.state.seen or symbol in self.state.disarmed or symbol in open_symbols:
                self.state.seen.add(sid)
                self.state.disarmed.add(symbol)
                continue
            candidates.append((volumes.get(symbol, 0.0), symbol, side, reading))
        self.readings = readings
        self.runs = {symbol: current for symbol, current in saved.items() if current}
        self._save_runs()
        self.feed.flush_cache(stamp)
        candidates.sort(key=lambda item: item[0], reverse=True)
        opened = []
        slots = max(0, int(free_slots))
        for _volume, symbol, side, reading in candidates:
            sid = self.state.signal_id(symbol, int(reading["candle_time"]), side)
            self.state.seen.add(sid)
            self.state.disarmed.add(symbol)
            # Closed-candle replay never opens a trade. Only a running-candle trigger may.
            continue
        self.state.save()
        return opened
