"""Volume spike momentum on closed 5m candles.

Formula the backtest must match:
- Use only closed 5m candles. A candle is closed when open_time + 300 <= now.
- Window is WINDOW_MINUTES (30 or 60), so N = WINDOW_MINUTES / 5 bars.
- Current window is the last N closed candles.
- Window quote volume V is the sum of those N quote volumes.
- Previous 24h is the 288 closed candles immediately before that window.
- Same-length windows are the non-overlapping N-bar blocks that tile those 288 candles
  (48 windows for 30m, 24 for 60m). Average A is the mean of those window sums.
  That equals (sum of previous 24h quote volume) / number of windows.
- Volume multiple is V / A. A missing bar, a gap, A <= 0, or a last close older than
  one 5m interval plus 60 seconds means no signal.
- Move is close(t) / close(t - W) - 1. close(t) is the last closed 5m close.
  close(t - W) is the close of the candle that ended when the current window started.
- LONG when multiple >= VOLUME_MULTIPLE and move >= MIN_MOVE.
- SHORT when multiple >= VOLUME_MULTIPLE and move <= -MIN_MOVE.
- Exact thresholds count: 2.0x and +2% is LONG; 2.0x and -2% is SHORT.

Reset the backtest must match:
- One signal id is symbol + last closed candle open time + side. That id opens at most once.
- After a signal, that coin gives no new signal on either side until a closed 5m candle
  has multiple below VOLUME_MULTIPLE. A move back inside the band does not reset it.
- A restart does not trade a candle that closed at or before process start. The first fresh
  reading after start is recorded. If that reading is a signal, the coin stays disarmed
  until a later no-signal candle.
- When more new signals exist than free slots, higher 24h quote volume is taken first.
  A signal skipped for slots is still consumed and the coin stays disarmed until reset.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from trend_bot.ban_guard import paused
from trend_bot.binance import kline_weight

BAR_SEC = 300
DAY_BARS = 288
SEED_LIMIT = 320  # 60m needs 300 closed bars; the forming candle does not count. Weight stays 2.
SEED_PER_TICK = 4
SEED_WEIGHT_PAUSE = 800  # Hold the seed while the IP minute is already busy.
STALE_GRACE_SEC = 60
STREAM_URL = "wss://fstream.binance.com/market/stream"
STREAM_CHUNK = 40

# Orders from this signal stay off until the user says yes after the backtest.
# DISPLAY_ONLY keeps calculation and the page on, and blocks every entry.
DISPLAY_ONLY = True

# PLACEHOLDER values. The backtest supplies the final numbers.
# ENABLED is the one switch that turns trading on. It stays off until that decision.
SETTINGS = {
    "enabled": False,
    "window_minutes": 30,  # PLACEHOLDER: 30 or 60
    "volume_multiple": 2.0,  # PLACEHOLDER
    "min_move": 0.02,  # PLACEHOLDER
    "max_move": 0.10,  # No entry when the window move is beyond this.
    "rising_candles": 3,  # Start needs this many closed 5m candles, each with higher quote volume.
    "stop_pct": 0.01,  # PLACEHOLDER
    "target_pct": 0.02,  # PLACEHOLDER
    "trail_pct": 0.0,  # PLACEHOLDER: 0 means trailing stop off
    "max_hold_sec": 0,  # PLACEHOLDER: 0 means no max hold
}


def seed_weight(coins: int) -> int:
    """REST weight to seed `coins` histories once. Each seed is one kline call of limit 320."""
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


def first_seen(bars: list[dict], now: float, side: str, settings: dict | None = None) -> int:
    """Close time of the first candle in the current same-side signal streak."""
    if side not in {"LONG", "SHORT"}:
        return 0
    stamp = now
    first = 0
    for _ in range(DAY_BARS):
        reading = evaluate(bars, stamp, settings)
        if reading.get("signal") != side:
            break
        first = int(reading["candle_time"]) + BAR_SEC
        stamp = first - 1
    return first


def evaluate(bars: list[dict], now: float, settings: dict | None = None) -> dict:
    cfg = settings or SETTINGS
    window = int(cfg["window_minutes"])
    if window not in {30, 60}:
        return _blank("window")
    n = window // 5
    closed = closed_bars(bars, now)
    need = DAY_BARS + n
    if len(closed) < need:
        return _blank("missing")
    closed = closed[-need:]
    for prev, cur in zip(closed, closed[1:]):
        if int(cur["time"]) - int(prev["time"]) != BAR_SEC:
            return _blank("missing")
    last_close_at = int(closed[-1]["time"]) + BAR_SEC
    if now >= last_close_at + BAR_SEC:
        return _blank("waiting")
    current = closed[-n:]
    previous = closed[:-n]
    try:
        window_sums = []
        for i in range(DAY_BARS // n):
            chunk = previous[i * n : (i + 1) * n]
            window_sums.append(sum(float(bar["quote_volume"]) for bar in chunk))
        average = sum(window_sums) / len(window_sums)
        volume = sum(float(bar["quote_volume"]) for bar in current)
        prior_close = float(closed[-n - 1]["close"])
        last_close = float(current[-1]["close"])
    except (KeyError, TypeError, ValueError):
        return _blank("missing")
    if average <= 0 or prior_close <= 0 or last_close <= 0:
        return _blank("missing")
    multiple = volume / average
    move = last_close / prior_close - 1.0
    signal = ""
    if multiple >= float(cfg["volume_multiple"]) and move >= float(cfg["min_move"]):
        signal = "LONG"
    elif multiple >= float(cfg["volume_multiple"]) and move <= -float(cfg["min_move"]):
        signal = "SHORT"
    return {
        "ready": True,
        "reason": "",
        "volume_multiple": multiple,
        "move": move,
        "signal": signal,
        "candle_time": int(closed[-1]["time"]),
        "close": last_close,
        "status": "",
        "rising": 0,
        "start_time": 0,
        "end_time": 0,
        "note": "",
    }


def _rising_tail(closed: list[dict], count: int) -> bool:
    if count < 2 or len(closed) < count:
        return False
    tail = closed[-count:]
    try:
        return all(
            float(tail[i]["quote_volume"]) > float(tail[i - 1]["quote_volume"])
            for i in range(1, count)
        )
    except (KeyError, TypeError, ValueError):
        return False


def _analysis(side: str, multiple, move, rising: int, status: str, reason: str) -> str:
    move_pct = float(move or 0) * 100
    move_text = ("+" if move_pct > 0 else "") + f"{move_pct:.2f}%"
    state = "লাইভ" if status == "live" else "শেষ"
    return (
        f"{side} · ভলিউম {float(multiple or 0):.2f}x · মুভ {move_text} · "
        f"বাড়তি ক্যান্ডেল {int(rising)} · {state} · {reason}"
    )


def walk_signals(bars: list[dict], now: float, settings: dict | None = None) -> dict:
    """Start, continue, and end one window. Closed 5m candles only."""
    cfg = settings or SETTINGS
    base = evaluate(bars, now, cfg)
    if not base.get("ready"):
        return {"reading": base, "events": []}
    closed = closed_bars(bars, now)
    window = int(cfg["window_minutes"])
    need = DAY_BARS + window // 5
    rising_need = int(cfg["rising_candles"])
    max_move = float(cfg["max_move"])
    events = []
    live = None
    blocked = None
    for i in range(need - 1, len(closed)):
        prefix = closed[: i + 1]
        stamp = int(closed[i]["time"]) + BAR_SEC
        point = evaluate(prefix, stamp, cfg)
        if not point.get("ready"):
            continue
        try:
            volume = float(closed[i]["quote_volume"])
            previous = float(closed[i - 1]["quote_volume"])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        move = float(point.get("move") or 0)
        if live:
            if volume > previous and abs(move) <= max_move + 1e-12:
                live["rising"] = int(live["rising"]) + 1
                live["volume_multiple"] = point.get("volume_multiple")
                live["move"] = move
                live["candle_time"] = int(closed[i]["time"])
                continue
            live["status"] = "ended"
            live["end_time"] = int(closed[i]["time"])
            live["end_reason"] = "move" if abs(move) > max_move + 1e-12 else "volume"
            events.append(live)
            live = None
            blocked = None
            continue
        if not _rising_tail(prefix, rising_need):
            blocked = None
            continue
        side = point.get("signal") or ""
        stretched = abs(move) > max_move + 1e-12 and float(point.get("volume_multiple") or 0) >= float(cfg["volume_multiple"]) and abs(move) >= float(cfg["min_move"])
        if stretched:
            blocked = {
                "side": "LONG" if move > 0 else "SHORT",
                "volume_multiple": point.get("volume_multiple"),
                "move": move,
                "rising": rising_need,
                "candle_time": int(closed[i]["time"]),
                "status": "blocked",
                "note": BLOCK_NOTE,
            }
            continue
        if side not in {"LONG", "SHORT"}:
            blocked = None
            continue
        live = {
            "side": side,
            "start_time": int(closed[i]["time"]),
            "candle_time": int(closed[i]["time"]),
            "status": "live",
            "rising": rising_need,
            "volume_multiple": point.get("volume_multiple"),
            "move": move,
            "window_minutes": window,
            "end_time": 0,
            "end_reason": "",
        }
        blocked = None
    reading = dict(base)
    reading["signal"] = ""
    reading["status"] = ""
    reading["note"] = ""
    reading["rising"] = 0
    reading["start_time"] = 0
    reading["end_time"] = 0
    if live:
        reading["signal"] = live["side"]
        reading["status"] = "live"
        reading["rising"] = live["rising"]
        reading["start_time"] = live["start_time"]
        reading["volume_multiple"] = live["volume_multiple"]
        reading["move"] = live["move"]
        reading["note"] = _analysis(
            live["side"], live["volume_multiple"], live["move"], live["rising"], "live",
            "ভলিউম বাড়ছে",
        )
        events.append(live)
    elif blocked and int(blocked["candle_time"]) == int(closed[-1]["time"]):
        reading["status"] = "blocked"
        reading["note"] = BLOCK_NOTE
        reading["move"] = blocked["move"]
        reading["volume_multiple"] = blocked["volume_multiple"]
        reading["rising"] = blocked["rising"]
    elif events:
        last = events[-1]
        reading["status"] = "ended"
        reading["end_time"] = int(last.get("end_time") or 0)
        reading["start_time"] = int(last.get("start_time") or 0)
        reading["rising"] = int(last.get("rising") or 0)
        reading["note"] = _analysis(
            last["side"], last.get("volume_multiple"), last.get("move"), last.get("rising") or 0, "ended",
            "ভলিউম কমেছে" if last.get("end_reason") != "move" else BLOCK_NOTE,
        )
    return {"reading": reading, "events": events}


def chart_marks(bars: list[dict], chart_bars: list[dict], interval: str, now: float, settings: dict | None = None) -> list[dict]:
    """Map 5m start and end times onto the candle that contains that time."""
    span = INTERVAL_SEC.get(interval) or BAR_SEC
    marks = []
    cfg = dict(settings or SETTINGS)
    for minutes in (30, 60):
        cfg["window_minutes"] = minutes
        walked = walk_signals(bars, now, cfg)
        for event in walked["events"]:
            start_at = int(event["start_time"])
            marks.append(_mark(chart_bars, span, start_at, event["side"], "start", minutes))
            if event.get("status") == "ended" and event.get("end_time"):
                marks.append(_mark(chart_bars, span, int(event["end_time"]), event["side"], "end", minutes))
    return [mark for mark in marks if mark]


def _mark(chart_bars: list[dict], span: int, stamp: int, side: str, kind: str, minutes: int) -> dict | None:
    host = None
    for bar in chart_bars or []:
        start = int(bar["time"])
        if start <= stamp < start + span:
            host = start
            break
    if host is None:
        return None
    if kind == "start" and side == "LONG":
        return {"time": host, "position": "belowBar", "color": "#3dd68c", "shape": "arrowUp", "text": f"{minutes}m LONG"}
    if kind == "start":
        return {"time": host, "position": "aboveBar", "color": "#ff6b7a", "shape": "arrowDown", "text": f"{minutes}m SHORT"}
    return {"time": host, "position": "aboveBar" if side == "LONG" else "belowBar", "color": "#c9d4ee", "shape": "circle", "text": f"{minutes}m end"}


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
        if len(closed) < DAY_BARS + 12:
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
            self.bars[str(symbol).upper()] = rows[-SEED_LIMIT:]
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
                rows = self.api.klines(symbol, "5m", SEED_LIMIT, max_age=0, tries=1)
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
        if closed and now < int(closed[-1]["time"]) + 2 * BAR_SEC + 8:
            return
        try:
            rows = self.api.klines(symbol, "5m", SEED_LIMIT, max_age=0, tries=1)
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
                    "params": [f"{symbol.lower()}@kline_5m" for symbol in chunk],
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


class VolumeSpike:
    def __init__(self, data_dir: Path, api, settings: dict | None = None) -> None:
        self.settings = dict(settings or SETTINGS)
        self.feed = CandleFeed(api, data_dir / "volume_spike_bars.json")
        self.state = SignalState(data_dir / "volume_spike.json")
        self.started_at = time.time()
        self.readings: dict[str, dict] = {}
        self.windows: dict[str, dict] = {}
        self.last_seed_weight = 0

    def stop(self) -> None:
        self.feed.stop()

    def reading(self, symbol: str) -> dict:
        return self.readings.get(symbol) or _blank("missing")

    def window_reading(self, symbol: str, minutes: int) -> dict:
        row = (self.windows.get(symbol) or {}).get(str(minutes))
        return row or _blank("missing")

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
            reading = walk_signals(bars, stamp, self.settings)["reading"]
            readings[symbol] = reading
            both = {}
            for minutes in (30, 60):
                cfg = dict(self.settings)
                cfg["window_minutes"] = minutes
                item = walk_signals(bars, stamp, cfg)["reading"]
                item["first_seen"] = (int(item["start_time"]) + BAR_SEC) if item.get("signal") else 0
                item["signal_time"] = (int(item["start_time"]) + BAR_SEC) if item.get("signal") else 0
                both[str(minutes)] = item
            self.windows[symbol] = both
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
