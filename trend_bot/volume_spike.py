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
- Start when the 15m multiple is at least VOLUME_MULTIPLE, the last BURST_CANDLES
  closed 1m candles are each at least BURST_MULTIPLE times the base, and the move
  is at least MIN_MOVE. LONG if the move is up, SHORT if the move is down.
- No entry when the move is beyond MAX_MOVE either way.
- Live while every new closed 1m candle stays at least BURST_MULTIPLE times the base.
- End on the first closed 1m candle below that. A new signal needs the full start again.
- A missing bar, a gap, or a last close older than one more minute means waiting, not a live signal.

Restart and slots:
- One signal id is symbol + start candle open time + side. That id opens at most once.
- A restart does not trade a candle that closed at or before process start.
- When more new signals exist than free slots, higher 24h quote volume is taken first.
"""

from __future__ import annotations

import json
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
HISTORY_PAGE = 1500  # Binance max klines per call. Two pages cover 48h of 1m candles.
HISTORY_BARS = 2880
SHOW_MINUTES = 1440
HISTORY_WEIGHT_PAUSE = 900  # Do not start a 48h pull while the IP minute is already busy.
CHART_LIMIT = {"1m": 1440, "5m": 288, "15m": 192, "1h": 48, "2h": 36, "4h": 42}
STALE_GRACE_SEC = 15
FALLBACK_GRACE_SEC = 3
STREAM_INTERVAL = "1m"
STREAM_URL = "wss://fstream.binance.com/market/stream"
STREAM_CHUNK = 40

# Orders from this signal stay off until the user says yes after the backtest.
# DISPLAY_ONLY keeps calculation and the page on, and blocks every entry.
DISPLAY_ONLY = True

# PLACEHOLDER values. The backtest supplies the final numbers.
# ENABLED is the one switch that turns trading on. It stays off until that decision.
SETTINGS = {
    "enabled": False,
    "window_minutes": 15,
    "day_minutes": 1440,
    "volume_multiple": 2.0,
    "burst_multiple": 3.0,
    "burst_candles": 3,
    "min_move": 0.02,
    "max_move": 0.10,  # No entry when the 15m move is beyond this.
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
        "minute_multiple": None,
        "move": None,
        "signal": "",
        "candle_time": 0,
        "close": 0.0,
        "status": "",
        "rising": 0,
        "start_time": 0,
        "end_time": 0,
        "note": "",
    }


BLOCK_NOTE = "10% এর বেশি move, entry নয়"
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
    history = closed
    closed = closed[-(window + 1) :]
    for prev, cur in zip(closed, closed[1:]):
        if int(cur["time"]) - int(prev["time"]) != BAR_SEC:
            return _blank("missing")
    last_close_at = int(closed[-1]["time"]) + BAR_SEC
    if now >= last_close_at + BAR_SEC:
        return _blank("waiting")
    try:
        recent = closed[-window:]
        volume = sum(float(bar["quote_volume"]) for bar in recent)
        prior_close = float(closed[0]["close"])
        last_close = float(closed[-1]["close"])
        last_quote = float(closed[-1]["quote_volume"])
        day_quote = float(ticker_quote or 0)
    except (KeyError, TypeError, ValueError):
        return _blank("missing")
    base_minutes = day - window
    prior = day_quote - volume
    if prior <= 0 or prior_close <= 0 or last_close <= 0 or base_minutes <= 0:
        return _blank("missing")
    base = prior / base_minutes
    if base <= 0:
        return _blank("missing")
    multiple = volume / (base * window)
    minute_multiple = last_quote / base
    move = last_close / prior_close - 1.0
    burst = float(cfg["burst_multiple"])
    minutes_above = 0
    for bar in reversed(history):
        if float(bar["quote_volume"]) + 1e-12 >= burst * base:
            minutes_above += 1
        else:
            break
    return {
        "ready": True,
        "reason": "",
        "volume_multiple": multiple,
        "minute_multiple": minute_multiple,
        "base": base,
        "move": move,
        "signal": "",
        "candle_time": int(closed[-1]["time"]),
        "close": last_close,
        "status": "",
        "rising": minutes_above,
        "start_time": 0,
        "end_time": 0,
        "note": "",
    }


def _burst_tail(closed: list[dict], count: int, base: float, burst: float) -> bool:
    if count < 1 or len(closed) < count or base <= 0:
        return False
    try:
        return all(float(bar["quote_volume"]) + 1e-12 >= burst * base for bar in closed[-count:])
    except (KeyError, TypeError, ValueError):
        return False


def _analysis(side: str, multiple, minute_multiple, move, rising: int, status: str, reason: str) -> str:
    move_pct = float(move or 0) * 100
    move_text = ("+" if move_pct > 0 else "") + f"{move_pct:.2f}%"
    state = "লাইভ" if status == "live" else "শেষ"
    return (
        f"{side} · 15m ভলিউম {float(multiple or 0):.2f}x · 1m {float(minute_multiple or 0):.2f}x · "
        f"{int(rising)} মিনিট 3x এর উপরে · মুভ {move_text} · {state} · {reason}"
    )


def walk_signals(bars: list[dict], now: float, settings: dict | None = None, ticker_quote: float | None = None) -> dict:
    """Start, continue, and end. Closed 1m candles only."""
    cfg = settings or SETTINGS
    base = evaluate(bars, now, cfg, ticker_quote)
    if not base.get("ready"):
        return {"reading": base, "events": []}
    closed = closed_bars(bars, now)
    window = int(cfg["window_minutes"])
    burst_need = int(cfg["burst_candles"])
    burst = float(cfg["burst_multiple"])
    max_move = float(cfg["max_move"])
    min_move = float(cfg["min_move"])
    need_mult = float(cfg["volume_multiple"])
    events = []
    live = None
    blocked = None
    for i in range(window, len(closed)):
        prefix = closed[: i + 1]
        stamp = int(closed[i]["time"]) + BAR_SEC
        point = evaluate(prefix, stamp, cfg, ticker_quote)
        if not point.get("ready"):
            continue
        move = float(point.get("move") or 0)
        minute_multiple = float(point.get("minute_multiple") or 0)
        if live:
            if minute_multiple + 1e-12 >= burst and abs(move) <= max_move + 1e-12:
                live["rising"] = int(point.get("rising") or 0)
                live["volume_multiple"] = point.get("volume_multiple")
                live["minute_multiple"] = minute_multiple
                live["move"] = move
                live["candle_time"] = int(closed[i]["time"])
                continue
            live["status"] = "ended"
            live["end_time"] = int(closed[i]["time"])
            live["end_reason"] = "move" if abs(move) > max_move + 1e-12 else "volume"
            live["volume_multiple"] = point.get("volume_multiple")
            live["minute_multiple"] = minute_multiple
            live["move"] = move
            events.append(live)
            live = None
            blocked = None
            continue
        volume_ok = float(point.get("volume_multiple") or 0) + 1e-12 >= need_mult
        burst_ok = _burst_tail(prefix, burst_need, float(point.get("base") or 0), burst)
        move_ok = abs(move) + 1e-12 >= min_move
        if not (volume_ok and burst_ok and move_ok):
            blocked = None
            continue
        if abs(move) > max_move + 1e-12:
            blocked = {
                "side": "LONG" if move > 0 else "SHORT",
                "volume_multiple": point.get("volume_multiple"),
                "minute_multiple": minute_multiple,
                "move": move,
                "rising": point.get("rising") or burst_need,
                "candle_time": int(closed[i]["time"]),
                "status": "blocked",
                "note": BLOCK_NOTE,
            }
            continue
        side = "LONG" if move > 0 else "SHORT"
        live = {
            "side": side,
            "start_time": int(closed[i]["time"]),
            "candle_time": int(closed[i]["time"]),
            "status": "live",
            "rising": int(point.get("rising") or burst_need),
            "volume_multiple": point.get("volume_multiple"),
            "minute_multiple": minute_multiple,
            "move": move,
            "end_time": 0,
            "end_reason": "",
        }
        blocked = None
    reading = dict(base)
    reading["signal"] = ""
    reading["status"] = ""
    reading["note"] = ""
    reading["start_time"] = 0
    reading["end_time"] = 0
    if live:
        reading["signal"] = live["side"]
        reading["status"] = "live"
        reading["rising"] = live["rising"]
        reading["start_time"] = live["start_time"]
        reading["volume_multiple"] = live["volume_multiple"]
        reading["minute_multiple"] = live["minute_multiple"]
        reading["move"] = live["move"]
        reading["note"] = _analysis(
            live["side"], live["volume_multiple"], live["minute_multiple"], live["move"], live["rising"], "live",
            "প্রতিটি নতুন 1m ক্যান্ডেল 3x এর উপরে",
        )
        events.append(live)
    elif blocked and int(blocked["candle_time"]) == int(closed[-1]["time"]):
        reading["status"] = "blocked"
        reading["note"] = BLOCK_NOTE
        reading["move"] = blocked["move"]
        reading["volume_multiple"] = blocked["volume_multiple"]
        reading["minute_multiple"] = blocked["minute_multiple"]
        reading["rising"] = blocked["rising"]
    elif events:
        last = events[-1]
        reading["status"] = "ended"
        reading["end_time"] = int(last.get("end_time") or 0)
        reading["start_time"] = int(last.get("start_time") or 0)
        reading["rising"] = int(last.get("rising") or 0)
        reading["volume_multiple"] = last.get("volume_multiple")
        reading["minute_multiple"] = last.get("minute_multiple")
        reading["move"] = last.get("move")
        reading["note"] = _analysis(
            last["side"], last.get("volume_multiple"), last.get("minute_multiple"), last.get("move"), last.get("rising") or 0, "ended",
            "1m ভলিউম 3x এর নিচে" if last.get("end_reason") != "move" else BLOCK_NOTE,
        )
    return {"reading": reading, "events": events}


def walk_signals_latest(point: dict, settings: dict | None = None) -> dict | None:
    """Start on this closed candle only. A new signal needs the full start again."""
    cfg = settings or SETTINGS
    if not point.get("ready"):
        return None
    move = float(point.get("move") or 0)
    volume_ok = float(point.get("volume_multiple") or 0) + 1e-12 >= float(cfg["volume_multiple"])
    burst_ok = int(point.get("rising") or 0) >= int(cfg["burst_candles"])
    move_ok = abs(move) + 1e-12 >= float(cfg["min_move"])
    if not (volume_ok and burst_ok and move_ok):
        return None
    if abs(move) > float(cfg["max_move"]) + 1e-12:
        point["status"] = "blocked"
        point["note"] = BLOCK_NOTE
        return None
    return {
        "side": "LONG" if move > 0 else "SHORT",
        "start_time": int(point["candle_time"]),
        "candle_time": int(point["candle_time"]),
        "status": "live",
        "rising": int(point.get("rising") or 0),
        "volume_multiple": point.get("volume_multiple"),
        "minute_multiple": point.get("minute_multiple"),
        "move": move,
        "end_time": 0,
        "end_reason": "",
    }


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


def step_signal(live: dict | None, point: dict, prefix: list[dict], settings: dict | None = None) -> tuple[dict | None, dict | None, bool]:
    """One closed candle. Same start, live, and end rule as the live signal.

    Returns (live run or None, finished event or None, blocked on this candle).
    """
    cfg = settings or SETTINGS
    if not point.get("ready"):
        return live, None, False
    move = float(point.get("move") or 0)
    minute_multiple = float(point.get("minute_multiple") or 0)
    burst = float(cfg["burst_multiple"])
    max_move = float(cfg["max_move"])
    candle = int(point.get("candle_time") or 0)
    if live:
        if minute_multiple + 1e-12 >= burst and abs(move) <= max_move + 1e-12:
            live = dict(live)
            live["candle_time"] = candle
            live["rising"] = int(point.get("rising") or 0)
            live["volume_multiple"] = point.get("volume_multiple")
            live["minute_multiple"] = minute_multiple
            live["move"] = move
            return live, None, False
        ended = dict(live)
        ended["status"] = "ended"
        ended["end_time"] = candle
        ended["end_reason"] = "move" if abs(move) > max_move + 1e-12 else "volume"
        ended["candle_time"] = candle
        ended["volume_multiple"] = point.get("volume_multiple")
        ended["minute_multiple"] = minute_multiple
        ended["move"] = move
        ended["rising"] = int(point.get("rising") or 0)
        return None, ended, False
    started = walk_signals_latest(dict(point), cfg)
    if started:
        return started, None, False
    blocked = abs(move) > max_move + 1e-12 and float(point.get("volume_multiple") or 0) + 1e-12 >= float(cfg["volume_multiple"])
    if blocked:
        burst_ok = _burst_tail(prefix, int(cfg["burst_candles"]), float(point.get("base") or 0), burst)
        move_ok = abs(move) + 1e-12 >= float(cfg["min_move"])
        blocked = bool(burst_ok and move_ok)
    return None, None, blocked


def replay_history(bars: list[dict], now: float, settings: dict | None = None) -> dict:
    """Replay the live rule on closed 1m candles. Each candle uses only its own prior 24h."""
    cfg = settings or SETTINGS
    day = int(cfg.get("day_minutes") or DAY_MINUTES)
    closed = closed_bars(bars, now)
    live = None
    events: list[dict] = []
    dots: list[dict] = []
    minutes: list[dict] = []
    if len(closed) < day:
        return {"ready": False, "events": [], "dots": [], "minutes": [], "signals": []}
    for index in range(day - 1, len(closed)):
        prefix = closed[: index + 1]
        stamp = int(closed[index]["time"]) + BAR_SEC
        day_quote = candle_day_quote(closed, index, day)
        if day_quote is None:
            continue
        point = evaluate(prefix, stamp, cfg, day_quote)
        live, finished, blocked = step_signal(live, point, prefix, cfg)
        candle = int(closed[index]["time"])
        if finished:
            events.append(finished)
        if live:
            dots.append({"time": candle, "side": live["side"]})
            minutes.append({
                "time": candle,
                "side": live["side"],
                "start_time": int(live["start_time"]),
                "volume_multiple": live.get("volume_multiple"),
                "minute_multiple": live.get("minute_multiple"),
                "move": live.get("move"),
                "status": "live",
            })
        elif blocked:
            minutes.append({"time": candle, "side": "", "status": "blocked"})
    if live:
        events.append(dict(live))
    cutoff = int(closed[-1]["time"]) - (SHOW_MINUTES - 1) * BAR_SEC
    dots = [dot for dot in dots if int(dot["time"]) >= cutoff]
    signals = []
    for event in events:
        start = int(event.get("start_time") or 0)
        end = int(event.get("end_time") or event.get("candle_time") or start)
        last_live = end - BAR_SEC if event.get("status") == "ended" else int(event.get("candle_time") or start)
        if last_live < cutoff and start < cutoff:
            continue
        signals.append({
            "side": event.get("side") or "",
            "start_time": start,
            "end_time": int(event.get("end_time") or 0),
            "status": event.get("status") or "",
            "minutes": max(1, int((last_live - start) / BAR_SEC) + 1),
            "volume_multiple": event.get("volume_multiple"),
            "move": event.get("move"),
        })
    return {"ready": True, "events": events, "dots": dots, "minutes": minutes, "signals": signals}


def chart_marks(bars: list[dict], chart_bars: list[dict], interval: str, now: float, settings: dict | None = None, ticker_quote: float | None = None) -> list[dict]:
    """Map 1m start and end times onto the candle that contains that time."""
    span = INTERVAL_SEC.get(interval) or BAR_SEC
    marks = []
    walked = walk_signals(bars, now, settings, ticker_quote)
    for event in walked["events"]:
        marks.append(_mark(chart_bars, span, int(event["start_time"]), event["side"], "start"))
        if event.get("status") == "ended" and event.get("end_time"):
            marks.append(_mark(chart_bars, span, int(event["end_time"]), event["side"], "end"))
    return [mark for mark in marks if mark]


def history_marks(replay: dict, chart_bars: list[dict], interval: str) -> list[dict]:
    """Live-minute dots, plus the start arrow and the end mark."""
    span = INTERVAL_SEC.get(interval) or BAR_SEC
    seen: set[tuple[int, str]] = set()
    marks = []
    for dot in replay.get("dots") or []:
        host = _host(chart_bars, span, int(dot["time"]))
        side = str(dot.get("side") or "")
        if host is None or (host, side) in seen:
            continue
        seen.add((host, side))
        marks.append(_mark(chart_bars, span, int(dot["time"]), side, "dot"))
    for event in replay.get("events") or []:
        marks.append(_mark(chart_bars, span, int(event.get("start_time") or 0), event.get("side") or "", "start"))
        if event.get("status") == "ended" and event.get("end_time"):
            marks.append(_mark(chart_bars, span, int(event["end_time"]), event.get("side") or "", "end"))
    marks = [mark for mark in marks if mark]
    marks.sort(key=lambda mark: (int(mark["time"]), 0 if mark.get("shape") == "circle" and not mark.get("text") else 1))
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
    if kind == "dot" and side == "LONG":
        return {"time": host, "position": "belowBar", "color": "#3dd68c", "shape": "circle", "text": ""}
    if kind == "dot":
        return {"time": host, "position": "aboveBar", "color": "#ff6b7a", "shape": "circle", "text": ""}
    if kind == "start" and side == "LONG":
        return {"time": host, "position": "belowBar", "color": "#3dd68c", "shape": "arrowUp", "text": "LONG"}
    if kind == "start":
        return {"time": host, "position": "aboveBar", "color": "#ff6b7a", "shape": "arrowDown", "text": "SHORT"}
    return {"time": host, "position": "aboveBar" if side == "LONG" else "belowBar", "color": "#c9d4ee", "shape": "circle", "text": "end"}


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

    def note_closed(self, symbol: str, bar: dict) -> None:
        symbol = str(symbol).upper()
        with self.lock:
            rows = [row for row in self.bars.get(symbol) or [] if int(row["time"]) != int(bar["time"])]
            rows.append(bar)
            rows.sort(key=lambda row: int(row["time"]))
            self.bars[symbol] = rows[-SEED_LIMIT:]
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
                    subscribed: set[str] = set()
                    request_id = 1
                    while not self._stop.is_set():
                        with self.lock:
                            current = set(self._wanted)
                        request_id = self._sync_streams(socket, subscribed, current, request_id)
                        try:
                            raw = socket.recv(timeout=1)
                        except TimeoutError:
                            continue
                        self._note_stream(raw)
            except Exception:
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
        if not kline.get("x"):
            return
        symbol = str(row.get("s") or kline.get("s") or "").upper()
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
        if symbol:
            self.note_closed(symbol, bar)


class SignalHistory:
    """48h of 1m candles for the coin on the chart. Other coins are not pulled."""

    def __init__(self, path: Path, api) -> None:
        self.path = path
        self.api = api
        self.lock = threading.Lock()
        self.bars: dict[str, list[dict]] = {}
        self.replay_cache: dict[str, tuple[int, dict]] = {}
        self.last_weight = 0
        self._pulled_at: dict[str, float] = {}
        self._saved_stamp: dict[str, int] = {}
        self._load()

    def _load(self) -> None:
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
            if cleaned:
                self.bars[str(symbol).upper()] = cleaned[-HISTORY_BARS:]

    def _save(self) -> None:
        payload = {"bars": {symbol: rows[-HISTORY_BARS:] for symbol, rows in self.bars.items()}}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(self.path)

    def merge(self, symbol: str, rows: list[dict]) -> None:
        symbol = str(symbol).upper()
        if not rows:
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
            # Keep a few recently opened coins so a pair switch does not refetch 48h.
            if len(self.bars) > 4:
                keep = [symbol] + [key for key in self.bars if key != symbol][-3:]
                self.bars = {key: self.bars[key] for key in keep if key in self.bars}

    def snapshot(self, symbol: str) -> list[dict]:
        with self.lock:
            return list(self.bars.get(str(symbol).upper()) or [])

    def covered(self, symbol: str, now: float) -> bool:
        rows = self.snapshot(symbol)
        closed = closed_bars(rows, now)
        if len(closed) < HISTORY_BARS - 5:
            return False
        return int(closed[-1]["time"]) + BAR_SEC >= int(now) - BAR_SEC

    def ensure(self, symbol: str, feed_bars: list[dict], now: float) -> list[dict]:
        """Load 48h once for this coin, then follow the live 1m feed."""
        symbol = str(symbol).upper()
        self.merge(symbol, feed_bars)
        rows = self.snapshot(symbol)
        closed = closed_bars(rows, now)
        stamp = int(closed[-1]["time"]) if closed else 0
        if stamp and self._saved_stamp.get(symbol) != stamp and self.covered(symbol, now):
            self._save()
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
        self._save()
        rows = self.snapshot(symbol)
        closed = closed_bars(rows, now)
        if closed:
            self._saved_stamp[symbol] = int(closed[-1]["time"])
        return rows

    def _pull(self, symbol: str) -> int:
        latest = self.api.klines(symbol, "1m", HISTORY_PAGE, max_age=30, tries=2)
        spent = 10
        self.merge(symbol, latest or [])
        if latest:
            end_time = int(latest[0]["time"]) * 1000 - 1
            older = self.api.klines(symbol, "1m", HISTORY_PAGE, max_age=3600, tries=2, end_time=end_time)
            spent += 10
            self.merge(symbol, older or [])
        return spent

    def replay(self, symbol: str, now: float, settings: dict | None = None) -> dict:
        rows = self.snapshot(symbol)
        closed = closed_bars(rows, now)
        stamp = int(closed[-1]["time"]) if closed else 0
        cached = self.replay_cache.get(symbol)
        if cached and cached[0] == stamp:
            return cached[1]
        result = replay_history(rows, now, settings)
        self.replay_cache[symbol] = (stamp, result)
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
        self._load_runs()

    def stop(self) -> None:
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

    def advance(self, symbol: str, point: dict) -> dict:
        """Apply start, live, and end to the latest closed 1m candle."""
        reading = dict(point)
        reading["signal"] = ""
        reading["status"] = ""
        reading["note"] = ""
        reading["start_time"] = 0
        reading["end_time"] = 0
        if not point.get("ready"):
            return reading
        run = self.runs.get(symbol)
        candle = int(point.get("candle_time") or 0)
        move = float(point.get("move") or 0)
        minute_multiple = float(point.get("minute_multiple") or 0)
        burst = float(self.settings["burst_multiple"])
        max_move = float(self.settings["max_move"])
        if run and run.get("status") == "live" and int(run.get("candle_time") or 0) < candle:
            if minute_multiple + 1e-12 >= burst and abs(move) <= max_move + 1e-12:
                run["candle_time"] = candle
                run["rising"] = int(point.get("rising") or 0)
                run["volume_multiple"] = point.get("volume_multiple")
                run["minute_multiple"] = minute_multiple
                run["move"] = move
            else:
                run["status"] = "ended"
                run["end_time"] = candle
                run["end_reason"] = "move" if abs(move) > max_move + 1e-12 else "volume"
                run["candle_time"] = candle
                run["volume_multiple"] = point.get("volume_multiple")
                run["minute_multiple"] = minute_multiple
                run["move"] = move
                run["rising"] = int(point.get("rising") or 0)
                self._remember_event(symbol, run)
        elif not run or run.get("status") != "live":
            started = walk_signals_latest(point, self.settings)
            if started:
                self.runs[symbol] = started
                self._remember_event(symbol, started)
                run = started
        run = self.runs.get(symbol)
        if run and run.get("status") == "live":
            reading["signal"] = run["side"]
            reading["status"] = "live"
            reading["start_time"] = run["start_time"]
            reading["rising"] = run.get("rising") or 0
            reading["note"] = _analysis(run["side"], run.get("volume_multiple"), run.get("minute_multiple"), run.get("move"), run.get("rising") or 0, "live", "প্রতিটি নতুন 1m ক্যান্ডেল 3x এর উপরে")
        elif run and run.get("status") == "ended":
            reading["status"] = "ended"
            reading["start_time"] = run.get("start_time") or 0
            reading["end_time"] = run.get("end_time") or 0
            reading["rising"] = run.get("rising") or 0
            reading["note"] = _analysis(run["side"], run.get("volume_multiple"), run.get("minute_multiple"), run.get("move"), run.get("rising") or 0, "ended", "1m ভলিউম 3x এর নিচে" if run.get("end_reason") != "move" else BLOCK_NOTE)
        elif point.get("status") == "blocked":
            reading["status"] = "blocked"
            reading["note"] = BLOCK_NOTE
        return reading

    def _remember_event(self, symbol: str, run: dict) -> None:
        """Keep one chart event per start. Ending updates that event."""
        events = self.events.setdefault(symbol, [])
        key = (int(run.get("start_time") or 0), str(run.get("side") or ""))
        for index, event in enumerate(events):
            if (int(event.get("start_time") or 0), str(event.get("side") or "")) == key:
                events[index] = dict(run)
                return
        events.append(dict(run))

    def chart_history(self, symbol: str, now: float | None = None) -> dict:
        stamp = time.time() if now is None else now
        self.history.ensure(symbol, self.feed.snapshot(symbol), stamp)
        return self.history.replay(symbol, stamp, self.settings)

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
        self.feed.watch(symbols)
        self.last_seed_weight = self.feed.seed_some(stamp)
        volumes = {str(row.get("symbol")): float(row.get("quote_volume") or 0) for row in coins}
        candidates = []
        readings = {}
        fallbacks = 0
        for symbol in symbols:
            if fallbacks < SEED_PER_TICK:
                before = self.feed.snapshot(symbol)
                self.feed.refresh_stale(symbol, stamp)
                if self.feed.snapshot(symbol) != before:
                    fallbacks += 1
                    self.last_seed_weight += kline_weight(SEED_LIMIT)
            bars = self.feed.snapshot(symbol)
            ticker_quote = volumes.get(symbol, 0.0)
            point = evaluate(bars, stamp, self.settings, ticker_quote)
            reading = self.advance(symbol, point)
            reading["first_seen"] = (int(reading["start_time"]) + BAR_SEC) if reading.get("signal") else 0
            reading["signal_time"] = (int(reading["start_time"]) + BAR_SEC) if reading.get("signal") else 0
            readings[symbol] = reading
            self.windows[symbol] = {"15": reading}
            self.ticker_quote[symbol] = ticker_quote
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
        self._save_runs()
        self.feed.flush_cache(stamp)
        candidates.sort(key=lambda item: item[0], reverse=True)
        opened = []
        slots = max(0, int(free_slots))
        for _volume, symbol, side, reading in candidates:
            sid = self.state.signal_id(symbol, int(reading["candle_time"]), side)
            self.state.seen.add(sid)
            self.state.disarmed.add(symbol)
            if DISPLAY_ONLY or not self.settings.get("enabled"):
                continue
            if slots <= 0:
                continue
            price = float(reading["close"])
            stop, take = levels(side, price, self.settings)
            trade = open_trade(symbol, side, price, stop, take)
            if trade:
                slots -= 1
                opened.append(trade)
        self.state.save()
        return opened
