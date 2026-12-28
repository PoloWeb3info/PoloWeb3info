"""Fast page data, built from what the engine already holds in memory.

A page request here never syncs the book, never replays history and never writes a file.
Each poll carries only what changed since the page's last poll. The one background thread
reads the exchange PnL while someone is watching, and collects the few 4h candles that are
older than the 1m history. It steps aside while an order is being placed.
"""

from __future__ import annotations

import secrets
import threading
import time

from trend_bot.ban_guard import pause_message, paused
from trend_bot.signal_board import SignalBoard
from trend_bot.signal_trade import exit_dollars, side_trade_on, trade_switch_on
from trend_bot.volume_spike import BAR_SEC, INTERVAL_SEC, chart_limit

BUILD_SEC = 0.9
MARKS_SEC = 1.8
VIEWER_SEC = 6
FRESH_SEC = 2 * BAR_SEC + 15  # A streamed coin closes a candle every minute.
FIRST_BARS = 300
TAIL_BARS = 300
OLDER_INTERVAL = "4h"  # The only chart that reaches back further than the 72h of 1m candles.
WEIGHT_SOFT_CAP = 1000
WARM_WEIGHT_CAP = 500


def roll(bars: list[dict], span: int) -> list[list]:
    """Join 1m candles into [time, open, high, low, close, quote volume] rows."""
    out: list[list] = []
    for bar in bars:
        stamp = int(bar["time"])
        start = stamp - stamp % span
        if out and out[-1][0] == start:
            row = out[-1]
            row[2] = max(row[2], bar["high"])
            row[3] = min(row[3], bar["low"])
            row[4] = bar["close"]
            row[5] += bar["quote_volume"]
        elif out or stamp == start:  # A bucket that starts mid-way would show a wrong open.
            out.append([start, bar["open"], bar["high"], bar["low"], bar["close"], bar["quote_volume"]])
    return out


def unbroken_tail(bars: list[dict]) -> list[dict]:
    """The newest run of 1m candles without a gap."""
    if not bars or int(bars[-1]["time"]) - int(bars[0]["time"]) == BAR_SEC * (len(bars) - 1):
        return bars
    start = len(bars) - 1
    while start > 0 and int(bars[start]["time"]) - int(bars[start - 1]["time"]) == BAR_SEC:
        start -= 1
    return bars[start:]


def as_rows(bars: list[dict]) -> list[list]:
    return [[int(b["time"]), b["open"], b["high"], b["low"], b["close"], b["quote_volume"]] for b in bars or []]


class PageFeed:
    def __init__(self, engine, board: SignalBoard) -> None:
        self.engine = engine
        self.board = board
        self.epoch = secrets.token_hex(4)
        self.lock = threading.Lock()
        self.rev = 0
        self.built_at = 0.0
        self.coins: dict[str, dict] = {}
        self.coin_rev: dict[str, int] = {}
        self.gone: dict[str, int] = {}
        self.parts: dict[str, object] = {}
        self.part_rev: dict[str, int] = {}
        self.rolled: dict[tuple[str, str], tuple[tuple, list[list]]] = {}
        self.older: dict[str, list[list]] = {}
        self.older_tried: dict[str, float] = {}
        self.seen_at = 0.0
        self.marks_at = 0.0
        self.thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self._stop.clear()
        self.thread = threading.Thread(target=self._loop, name="trend-bot-page", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.refresh_marks():
                    self.warm_one()
            except Exception:
                pass
            self._stop.wait(0.5)

    def refresh_marks(self, now: float | None = None) -> bool:
        """Read mark price and PnL while a page is open. The scan keeps doing the full sync."""
        stamp = time.time() if now is None else now
        book = self.engine.book
        if stamp - self.seen_at > VIEWER_SEC or stamp - self.marks_at < MARKS_SEC:
            return False
        if paused() or not book.ready() or not book.state.get("open") or book.order_lock.locked():
            return False
        self.marks_at = stamp
        book.sync_marks()
        return True

    def warm_one(self, now: float | None = None) -> str:
        """Fetch the older 4h candles of one listed coin, once, at weight 1."""
        stamp = time.time() if now is None else now
        if paused() or self._weight() >= WARM_WEIGHT_CAP or self.engine.book.order_lock.locked():
            return ""
        symbols = [str(row.get("symbol") or "") for row in list(self.engine.coins)]
        symbol = next((name for name in symbols if name and stamp - self.older_tried.get(name, 0) >= 600), "")
        if not symbol:
            return ""
        rows = self._memory(symbol, OLDER_INTERVAL)
        # History still loading: look again soon. Already joined: look again later.
        self.older_tried[symbol] = stamp if rows else stamp - 540
        if not rows or self._joined(symbol, OLDER_INTERVAL, rows) is not rows:
            return ""
        self.older[symbol] = as_rows(self.engine.api.klines(symbol, OLDER_INTERVAL, 90, max_age=60, tries=1))
        return symbol

    def _weight(self) -> int:
        return int(getattr(self.engine.api, "used_weight_1m", 0) or 0)

    # Live state

    def _coin_rows(self, signals: list[dict]) -> dict[str, dict]:
        engine = self.engine
        with engine.lock:
            listed = list(engine.coins)
        held = {row["symbol"] for row in signals}
        state = self.board.add_missing({"coins": listed, "open": self.parts.get("open") or []}, signals)
        out = {}
        for coin in state:
            symbol = str(coin.get("symbol") or "")
            row = {
                "symbol": symbol,
                "price": self._price(symbol, float(coin.get("price") or 0)),
                "change_pct": coin.get("change_pct"),
                # Only the order of the list uses it, so small moves are not worth sending.
                "volume": round(float(coin.get("quote_volume") or 0) / 1e6),
            }
            if symbol not in held:
                reading = engine.spike.reading(symbol)
                row["ready"] = bool(reading.get("ready"))
                row["reason"] = reading.get("reason") or ""
                row["note"] = reading.get("note") or ""
            out[symbol] = row
        return out

    def _price(self, symbol: str, listed: float) -> float:
        """The stream price is newer than the scan's ticker."""
        feed = self.engine.spike.feed
        bar = feed.forming.get(symbol)
        if bar and time.time() - float(feed.forming_at.get(symbol) or 0) < 10:
            return float(bar.get("close") or listed)
        return listed

    def _meta(self, snap: dict) -> dict:
        engine = self.engine
        keys = engine.keys.public()
        pause = pause_message()
        enabled = engine.trade_enabled()
        stop_usd, take_usd = exit_dollars(engine.exits_path)
        return {
            "live_orders": bool(keys["configured"] and engine.book.ready()),
            "keys": keys,
            "error": pause or engine.last_error or engine.book.last_error,
            "binance_pause": pause,
            "last_scan_at": engine.last_scan_at,
            "signal_enabled": enabled,
            "signal_display_only": not enabled,
            "trade_switch": trade_switch_on(engine.switch_path),
            "buy_trades": side_trade_on(engine.sides_path, "LONG"),
            "sell_trades": side_trade_on(engine.sides_path, "SHORT"),
            "stop_usd": stop_usd,
            "take_usd": take_usd,
            **{name: snap.get(name) for name in ("equity", "margin_usdt", "leverage", "max_open")},
        }

    def _build(self, now: float) -> None:
        if now - self.built_at < BUILD_SEC:
            return
        snap = self.engine.book.snapshot()
        signals = self.board.rows(now)
        rev = self.rev + 1
        opened = [dict(pos) for pos in snap.get("open") or []]
        fresh = {
            "open": opened,
            "unrealized": snap.get("unrealized"),
            "signals": signals,
            "closed": snap.get("closed") or [],
            "stats": snap.get("stats") or {},
            "meta": self._meta(snap),
        }
        for name, value in fresh.items():
            if name not in self.parts or self.parts[name] != value:
                self.parts[name] = value
                self.part_rev[name] = rev
        coins = self._coin_rows(signals)
        for symbol, row in coins.items():
            if self.coins.get(symbol) != row:
                self.coin_rev[symbol] = rev
            self.gone.pop(symbol, None)
        for symbol in self.coins:
            if symbol not in coins:
                self.coin_rev.pop(symbol, None)
                self.gone[symbol] = rev
        self.coins = coins
        self.rev = rev
        self.built_at = now

    def live(self, since: int = 0, epoch: str = "") -> dict:
        """Everything on the first call, then only what changed after `since`."""
        now = time.time()
        self.seen_at = now
        with self.lock:
            self._build(now)
            full = epoch != self.epoch or since <= 0 or since > self.rev
            after = 0 if full else since
            out = {"epoch": self.epoch, "rev": self.rev, "now": now, "full": full}
            out.update({name: value for name, value in self.parts.items() if self.part_rev[name] > after})
            out["coins"] = [row for symbol, row in self.coins.items() if self.coin_rev[symbol] > after]
            if not full:
                out["gone"] = [symbol for symbol, rev in self.gone.items() if rev > after]
        return out

    def first_symbol(self) -> str:
        """Same order as the All tab: coins with a signal first, then by volume."""
        with self.lock:
            held = {row["symbol"] for row in self.parts.get("signals") or []}
            rows = sorted(self.coins.values(), key=lambda row: (row["symbol"] not in held, -row["volume"]))
        return rows[0]["symbol"] if rows else self.engine.selected

    # Chart

    def _memory(self, symbol: str, interval: str) -> list[list]:
        """Candles rolled up from the 1m history and the running candle. Empty when they are stale."""
        spike = self.engine.spike
        closed = spike.history.snapshot(symbol)
        now = time.time()
        if closed and now - int(closed[-1]["time"]) >= BAR_SEC + FRESH_SEC:
            return []
        listed = symbol in {row.get("symbol") for row in self.engine.coins}
        if not listed and now - float(spike.feed.forming_at.get(symbol) or 0) > 15:
            return []  # A coin that is off the list and no longer streamed stands still in memory.
        if closed and int(closed[-1]["time"]) + BAR_SEC > now:
            closed = closed[:-1]
        if not closed:
            return []
        stamp = (int(closed[0]["time"]), int(closed[-1]["time"]), len(closed))
        cached = self.rolled.get((symbol, interval))
        if cached and cached[0] == stamp:
            rows = cached[1]
        else:
            rows = roll(unbroken_tail(closed), INTERVAL_SEC[interval])
            if len(self.rolled) > 200:
                self.rolled.clear()
            self.rolled[(symbol, interval)] = (stamp, rows)
        forming, _at = spike.feed.forming_bar(symbol)
        if not forming or int(forming["time"]) <= stamp[1]:
            return rows
        span = INTERVAL_SEC[interval]
        start = int(forming["time"]) - int(forming["time"]) % span
        if rows and rows[-1][0] == start:
            last = rows[-1]
            last = [start, last[1], max(last[2], forming["high"]), min(last[3], forming["low"]), forming["close"], last[5] + forming["quote_volume"]]
            return rows[:-1] + [last]
        return rows + [[start, forming["open"], forming["high"], forming["low"], forming["close"], forming["quote_volume"]]]

    def _joined(self, symbol: str, interval: str, rows: list[list]) -> list[list]:
        """Put the older 4h candles in front, when they meet the memory without a gap."""
        if interval != OLDER_INTERVAL or not rows:
            return rows
        older = [row for row in self.older.get(symbol) or [] if row[0] < rows[0][0]]
        if not older or older[-1][0] != rows[0][0] - INTERVAL_SEC[interval]:
            return rows
        return older + rows

    def _bars(self, symbol: str, interval: str, since: int = 0) -> list[list]:
        rows = self._joined(symbol, interval, self._memory(symbol, interval))
        limit = chart_limit(interval)
        if len(rows) >= 12:
            return rows[-limit:]
        # The coin is not streamed, or its history is still loading. An update asks for a few candles only.
        if since:
            limit = min(limit, int(time.time() - since) // INTERVAL_SEC[interval] + 2)
        try:
            if not paused() and self._weight() < WEIGHT_SOFT_CAP:
                return as_rows(self.engine.api.klines(symbol, interval, limit, max_age=5, tries=1))
        except Exception:
            pass
        return rows or roll(unbroken_tail(self.engine.spike.history.snapshot(symbol)), INTERVAL_SEC[interval])[-limit:]

    def _chart_info(self, symbol: str, interval: str, rows: list[list]) -> dict:
        engine = self.engine
        tick = engine._price_tick(symbol)
        price = float(rows[-1][4]) if rows else 0.0
        reading = engine._priced_reading(symbol, engine.spike.reading(symbol))
        signal = str(reading.get("signal") or "") if reading.get("ready") else ""
        note = str(reading.get("note") or "") if reading.get("ready") else ""
        if not signal:
            signal, note = self.board.last_reading(symbol, price, tick) or (signal, note)
        return {
            "symbol": symbol,
            "interval": interval,
            "price_tick": tick,
            "signal": signal,
            "analysis": note or ("" if reading.get("ready") else "waiting for data"),
            "history_ready": symbol in engine.spike.history.walk,
        }

    def chart(self, symbol: str, interval: str) -> dict:
        """The newest candles, back far enough to hold every signal of the last 24 hours."""
        interval = interval if interval in INTERVAL_SEC else "4h"
        rows = self._bars(symbol, interval)
        signals = self.board.for_symbol(symbol)
        start = max(0, len(rows) - FIRST_BARS)
        if signals and start:
            need = int(signals[0]["start_time"]) - 40 * INTERVAL_SEC[interval]
            while start > 0 and rows[start][0] > need:
                start -= 1
        shown = rows[start:]
        return {
            **self._chart_info(symbol, interval, shown),
            "bars": shown,
            "more": start > 0 or len(rows) < chart_limit(interval),
        }

    def older_bars(self, symbol: str, interval: str, before: int) -> dict:
        interval = interval if interval in INTERVAL_SEC else "4h"
        limit = chart_limit(interval)
        rows = [row for row in self._joined(symbol, interval, self._memory(symbol, interval))[-limit:] if row[0] < before]
        if not rows and not paused() and self._weight() < WEIGHT_SOFT_CAP:
            rows = [row for row in as_rows(self.engine.api.klines(symbol, interval, limit, max_age=60, tries=1)) if row[0] < before]
        return {"symbol": symbol, "interval": interval, "bars": rows}

    def tail(self, symbol: str, interval: str, since: int) -> dict:
        """Candles from the page's last one onward. `reload` means the page is too far behind."""
        interval = interval if interval in INTERVAL_SEC else "4h"
        rows = self._bars(symbol, interval, since)
        fresh = [row for row in rows if row[0] >= since]
        behind = bool(rows) and rows[0][0] > since
        info = self._chart_info(symbol, interval, rows)
        if behind or len(fresh) > TAIL_BARS:
            return {**info, "bars": [], "reload": True}
        return {**info, "bars": fresh}
