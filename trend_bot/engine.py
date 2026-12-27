"""Scan liquid futures for the closed 4h inside-bar setup."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from trend_bot.ban_guard import pause_message, paused
from trend_bot.binance import BinancePublic

# Live universe stays the current movers board. Research used a fixed pair basket.
MOVERS_PER_SIDE = 50
DAY_KLINE_LIMIT = 1500
DAY_ROLL_LIMIT = 5
DAY_SEED_PER_MINUTE = 4
RETEST_KLINE_LIMIT = 40
# Replay fill: minute open, then 0.02% adverse slippage, both inside the zone.
ENTRY_SLIP = 0.0002
ENTRY_WINDOW_SEC = 5
ENTRY_RETRY_SEC = 0.25
CLOCK_DRIFT_SEC = 2
LOG = logging.getLogger("trend_bot.engine")
from trend_bot.four_hour import (
    FOUR_HOURS,
    MIN_QUOTE,
    breakout,
    cancel_reason,
    chart_read,
    dhaka_day,
    entry_ready,
    minimum_order_reason,
    plan_from_setup,
    prior_quote_volume,
)
from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook, chart_pending_setup, public_pending_setups
from trend_bot.chart_patterns import read_chart_pattern
from trend_bot.two_hour import TwoHourWatch


def signal_volume(signal: dict) -> float:
    return float(signal.get("quote_volume") or 0)


class Engine:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.keys = KeyStore(data_dir / "binance_keys.json")
        self.book = LiveBook(data_dir / "live.json")
        self.api = BinancePublic()
        self.lock = threading.Lock()
        self.scan_lock = threading.Lock()
        self.running = False
        self.thread: threading.Thread | None = None
        self.last_scan_at = 0
        self.last_error = ""
        self._away: dict[str, int] = {}
        self.api_ok = False
        self.universe: list[dict] = []
        self.signals: list[dict] = []
        self.selected = "BTCUSDT"
        self.scan_sec = 2
        # Missing saved state stays paused. Auto orders run only for the 4h rule.
        saved_auto = self.book.state.get("auto_trade")
        rule = self.book.state.get("signal_rule")
        self.auto_trade = bool(saved_auto) and rule == "four_hour_inside"
        self.started_at = int(time.time())
        self.two_hour = TwoHourWatch(self.api, self.started_at)
        self.two_hour.limits = self.book.two_hour_limits()
        self._day_volume: dict[str, tuple[int, float | None]] = {}
        self._day_bars: dict[str, list[tuple[int, float]]] = {}
        self._day_lock = threading.Lock()
        self._logged_four_close = 0
        self._four_read_ms: dict[str, int] = {}
        self._four_close_seen: dict[str, int] = {}
        self._scan_symbols: list[str] = []
        self._weight_gate = threading.Lock()
        self._seed_bucket = 0
        self._seed_used = 0
        self._sync_at = 0.0
        self._marks_at = 0.0
        self._chart_cache: dict[tuple[str, str], dict] = {}
        self._entry_minutes: set[tuple[str, int]] = set()
        self._exchange_sample: tuple[float, float] | None = None
        self._pending_entry_minute = 0
        self._minute_missing = False
        self._entry_rate_limited = False
        self._logged_minute_bars: set[tuple[str, int]] = set()
        self.book.entry_guard = self.confirm_zone_entry
        self.book.entry_still_open = self._entry_still_open
        self.book.entry_commit = self._commit_entry_minute
        self._connect_saved_keys()

    def _connect_saved_keys(self) -> None:
        key, secret = self.keys.load()
        if not key or not secret:
            return
        try:
            self.book.connect(key, secret)
        except Exception as exc:
            self.last_error = str(exc)

    def save_keys(self, api_key: str, api_secret: str) -> dict:
        api_key = (api_key or "").strip()
        api_secret = (api_secret or "").strip()
        if len(api_key) < 8 or len(api_secret) < 8:
            raise RuntimeError("API key and secret are required")
        self.book.connect(api_key, api_secret)
        self.keys.save(api_key, api_secret)
        return {"ok": True, **self.keys.public(), "wallet": self.book.wallet}

    def clear_keys(self) -> dict:
        self.book.disconnect()
        self.keys.clear()
        return {"ok": True, **self.keys.public()}

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self.book.seed_reentry_blocks()
        self.book.drop_signal_blocks()
        self.thread = threading.Thread(target=self._loop, name="trend-bot", daemon=True)
        self.thread.start()
        # Its own thread, so a slow 2h read cannot delay the 4h scan or a 4h entry.
        threading.Thread(target=self._loop_two_hour, name="trend-bot-2h", daemon=True).start()

    def stop(self) -> None:
        self.running = False
        try:
            self.api.close()
        except Exception:
            pass
        self.book.disconnect()

    def _loop(self) -> None:
        while self.running:
            try:
                self.scan()
            except Exception as exc:
                self.last_error = str(exc)
            time.sleep(self.scan_sec)

    def _loop_two_hour(self) -> None:
        while self.running:
            rows = []
            try:
                with self.lock:
                    rows = [(row["symbol"], float(row.get("price") or 0)) for row in self.signals]
                    scanned_at = self.last_scan_at
                self.two_hour.step(rows, scanned_at)
            except Exception as exc:
                self.two_hour.error = f"2h read failed: {exc}"
            now = int(time.time())
            symbols = [symbol for symbol, _ in rows]
            time.sleep(0.2 if self.two_hour.catching_up(symbols, now) else self.scan_sec)

    def _exchange_now(self) -> float | None:
        getter = getattr(self.api, "server_time", None)
        local = time.time()
        if getter is None and hasattr(self.api, "_get"):
            def getter():
                row = self.api._get("/fapi/v1/time", tries=1)
                return float(row["serverTime"]) / 1000.0
        if getter is None:
            return local
        held = self._exchange_sample
        if held and local - held[0] < 1.0:
            return held[1] + (local - held[0])
        try:
            exchange = float(getter())
        except Exception as exc:
            self.last_error = f"exchange time failed: {exc}"
            return None
        self._exchange_sample = (local, exchange)
        return exchange

    def _rate_limited(self, exc: Exception) -> bool:
        status = getattr(getattr(exc, "response", None), "status_code", 0)
        return status in {418, 429}

    def _klines_once(self, symbol: str) -> list[dict]:
        try:
            return self.api.klines(symbol, "1m", 3, max_age=0, tries=1)
        except TypeError:
            return self.api.klines(symbol, "1m", 3, max_age=0)

    def _minute_trade(self, symbol: str, minute: int) -> float:
        getter = getattr(self.api, "first_minute_trade", None)
        if getter is None:
            return 0.0
        price = float(getter(symbol, minute) or 0)
        return price if price > 0 else 0.0

    def _minute_open(self, symbol: str, minute: int) -> float:
        traded = self._minute_trade(symbol, minute)
        if traded > 0:
            self._log_minute_bar(symbol, minute, traded, "trade")
            return traded
        bars = self._klines_once(symbol)
        for bar in bars or []:
            if int(bar.get("time") or 0) == minute:
                opened = float(bar.get("open") or 0)
                if opened > 0:
                    self._log_minute_bar(symbol, minute, opened, "bar")
                return opened
        return 0.0

    def _log_minute_bar(self, symbol: str, minute: int, opened: float, source: str = "bar") -> None:
        key = (symbol, minute)
        logged = getattr(self, "_logged_minute_bars", None)
        if logged is None:
            self._logged_minute_bars = set()
            logged = self._logged_minute_bars
        if key in logged:
            return
        logged.add(key)
        exchange = self._exchange_now()
        delay_ms = 0 if exchange is None else max(0, int((exchange - minute) * 1000))
        LOG.info("minute %s %s %s open %s after %sms", source, symbol, minute, opened, delay_ms)

    def _window_open(self, minute: int) -> bool:
        exchange = self._exchange_now()
        return exchange is not None and exchange < minute + ENTRY_WINDOW_SEC

    def _entry_still_open(self, signal: dict) -> bool:
        minute = int(signal.get("entry_minute") or getattr(self, "_pending_entry_minute", 0) or 0)
        return minute > 0 and self._window_open(minute)

    def _commit_entry_minute(self, signal: dict) -> None:
        minute = int(signal.get("entry_minute") or getattr(self, "_pending_entry_minute", 0) or 0)
        symbol = str(signal.get("symbol") or "")
        if symbol and minute:
            self._mark_entry_minute(symbol, minute)

    def _skip_entry_minute(self, symbol: str, minute: int, reason: str) -> None:
        key = (symbol, minute)
        if key in self._entry_minutes:
            return
        self._entry_minutes.add(key)
        LOG.warning("entry minute skipped %s %s: %s", symbol, minute, reason)
        pending = self.book.pending_setups().get(symbol)
        if pending:
            pending["entry_minute"] = minute
            self.book.state.setdefault("pending_setups", {})[symbol] = pending
            self.book.save()

    def _minute_entry(self, setup: dict, plan, wait: bool = True) -> float | None:
        """Return the minute open only inside the short window at a new minute."""
        self._minute_missing = False
        local = time.time()
        exchange = self._exchange_now()
        minute = int(local) - int(local) % 60
        if exchange is None:
            self._skip_entry_minute(plan.symbol, minute, "exchange time unavailable")
            return None
        if abs(exchange - local) > CLOCK_DRIFT_SEC:
            self._skip_entry_minute(plan.symbol, minute, "clock drift")
            return None
        minute = int(exchange) - int(exchange) % 60
        expires = int(setup.get("expires_at") or plan.expires)
        if minute < plan.confirmed + 60 or minute >= expires:
            return None
        saved = int(setup.get("entry_minute") or 0)
        if saved == minute or (plan.symbol, minute) in self._entry_minutes:
            return None
        if exchange >= minute + ENTRY_WINDOW_SEC:
            self._skip_entry_minute(plan.symbol, minute, "late scan")
            return None
        opened = 0.0
        while True:
            try:
                opened = self._minute_open(plan.symbol, minute)
            except Exception as exc:
                self.last_error = str(exc)
                if self._rate_limited(exc):
                    self._entry_rate_limited = True
                    return None
                self._skip_entry_minute(plan.symbol, minute, "late API reply")
                return None
            after = self._exchange_now()
            if after is None or after >= minute + ENTRY_WINDOW_SEC:
                if opened <= 0:
                    self._skip_entry_minute(plan.symbol, minute, "minute open missing")
                else:
                    self._skip_entry_minute(plan.symbol, minute, "late API reply")
                return None
            if opened > 0:
                break
            if not wait or getattr(self, "_entry_rate_limited", False):
                self._minute_missing = True
                return None
            time.sleep(ENTRY_RETRY_SEC)
        if not plan.in_zone(opened):
            self._skip_entry_minute(plan.symbol, minute, "minute open outside zone")
            return None
        slipped = opened * (1 + ENTRY_SLIP * plan.sign)
        if not plan.in_zone(slipped):
            self._skip_entry_minute(plan.symbol, minute, "slipped fill outside zone")
            return None
        if not plan.valid(opened) or not plan.valid(slipped):
            self._skip_entry_minute(plan.symbol, minute, "risk band")
            return None
        self._pending_entry_minute = minute
        return opened

    def _mark_entry_minute(self, symbol: str, minute: int) -> None:
        self._entry_minutes.add((symbol, minute))
        pending = self.book.pending_setups().get(symbol)
        if not pending:
            return
        pending["entry_minute"] = minute
        self.book.state.setdefault("pending_setups", {})[symbol] = pending
        self.book.save()

    def confirm_zone_entry(self, signal: dict) -> dict | None:
        """Recheck the retest on this minute's open. None means do not send the order."""
        plan = plan_from_setup(signal)
        if plan is None or plan.side not in {"LONG", "SHORT"}:
            return None
        now = int(time.time())
        price = self._minute_entry(signal, plan)
        if price is None:
            return None
        minutes = self._retest_minutes(plan.symbol)
        volume = self._cached_day_volume(plan.symbol, now)
        tf = str(signal.get("pattern_tf") or "4h")
        limits = self.book.two_hour_limits() if tf == "2h" else {}
        min_quote = float(limits.get("min_quote", MIN_QUOTE))
        if volume is None or volume < min_quote:
            return None
        expires = int(signal.get("expires_at") or 0) or None
        delay = int(limits.get("retest_delay", 60))
        last = float(self.api.last_price(plan.symbol) or 0)
        why = cancel_reason(plan, last, minutes, now, True, expires)
        if why or not entry_ready(plan, price, now, delay, expires, float(limits.get("min_risk", 0.009)), float(limits.get("max_risk", 0.0125))):
            return None
        mark = float(self.api.mark_price(plan.symbol) or 0)
        if mark <= 0 or plan.sign * (mark - plan.stop) <= 0:
            return None
        checked = dict(signal)
        checked["entry"] = price
        checked["price"] = price
        checked["stop"] = plan.stop
        checked["take"] = plan.take
        checked["quote_volume"] = volume
        checked["entry_ok"] = True
        checked["side"] = plan.side
        checked["fixed_stop"] = True
        checked["hard_notional"] = 30
        checked["size_price"] = plan.high
        checked["entry_minute"] = self._pending_entry_minute
        return checked

    def _with_open_pairs(self, uni: list[dict]) -> list[dict]:
        seen = {row["symbol"] for row in uni}
        extra = []
        for pos in self.book.snapshot().get("open") or []:
            sym = str(pos.get("symbol") or "")
            if not sym or sym in seen:
                continue
            try:
                extra.append(self.api.ticker_row(sym))
            except Exception as exc:
                self.last_error = f"{sym}: {exc}"
                extra.append({"symbol": sym, "price": 0, "change_pct": 0, "quote_volume": 0, "bucket": "OPEN"})
            seen.add(sym)
        return uni + extra

    def scan(self) -> None:
        if not self.scan_lock.acquire(blocking=False):
            return
        try:
            self._scan()
        finally:
            self.scan_lock.release()

    def _retest_minutes(self, symbol: str) -> list[dict]:
        """Short window for breach and target checks. This is not the 24h volume pull."""
        return self.api.klines(symbol, "1m", RETEST_KLINE_LIMIT, max_age=5)

    def _closed_minutes(self, bars: list[dict], now: int) -> list[tuple[int, float]]:
        rows = []
        for bar in bars or []:
            stamp = int(bar.get("time") or 0)
            quote = bar.get("quote_volume")
            if stamp <= 0 or stamp % 60 or stamp + 60 > now or quote is None:
                continue
            rows.append((stamp, float(quote)))
        rows.sort()
        return rows

    def _window_volume(self, rows: list[tuple[int, float]], now: int) -> float | None:
        if len(rows) < 1440:
            return None
        window = rows[-1440:]
        expected = now - (now % 60) - 60
        if window[-1][0] != expected:
            return None
        if window[-1][0] - window[0][0] != 1439 * 60:
            return None
        return sum(quote for _, quote in window)

    def _cached_day_volume(self, symbol: str, now: int) -> float | None:
        """Seed the prior day once, then roll forward with a few new minutes."""
        bucket = now - (now % 60)
        with self._day_lock:
            hit = self._day_volume.get(symbol)
            if hit and hit[0] == bucket:
                return hit[1]
            rows = list(self._day_bars.get(symbol) or [])
        expected = bucket - 60
        if rows and rows[-1][0] == expected - 60:
            fresh = self._closed_minutes(self.api.klines(symbol, "1m", DAY_ROLL_LIMIT, max_age=5), now)
            known = {stamp for stamp, _ in rows}
            for stamp, quote in fresh:
                if stamp not in known and stamp > rows[-1][0]:
                    rows.append((stamp, quote))
            rows = rows[-1440:]
            volume = self._window_volume(rows, now)
            if volume is not None:
                with self._day_lock:
                    self._day_bars[symbol] = rows
                    self._day_volume[symbol] = (bucket, volume)
                return volume
        with self._day_lock:
            if self._seed_bucket != bucket:
                self._seed_bucket = bucket
                self._seed_used = 0
            if self._seed_used >= DAY_SEED_PER_MINUTE:
                return None
            self._seed_used += 1
        bars = self.api.klines(symbol, "1m", DAY_KLINE_LIMIT, max_age=55)
        rows = self._closed_minutes(bars, now)[-1440:]
        volume = self._window_volume(rows, now)
        if volume is None:
            volume = prior_quote_volume(bars, now)
        with self._day_lock:
            if volume is not None:
                self._day_bars[symbol] = rows
            self._day_volume[symbol] = (bucket, volume)
        return volume

    def _unread_two_hour(self, now: int) -> int:
        """2H coins still unread for this close. Each close read is weight 1."""
        boundary = now - now % 7200
        symbols = list(getattr(self, "_scan_symbols", []) or []) or [str(row.get("symbol") or "") for row in self.signals]
        watch = getattr(self, "two_hour", None)
        if watch is None:
            return 0
        unread = 0
        for symbol in symbols:
            if not symbol:
                continue
            held = watch.bars.get(symbol)
            if not held or held[0] != boundary:
                unread += 1
        return unread

    def _four_weight_ready(self, now: int) -> bool:
        left_fn = getattr(self.api, "weight_left", None)
        if left_fn is None:
            return True
        boundary = now - now % FOUR_HOURS
        if now - boundary > 60:
            return True
        try:
            left = int(left_fn())
        except Exception:
            return True
        return left >= 1 + self._unread_two_hour(now)

    def _await_four_weight(self, now: int) -> bool:
        """4H and 2H share the soft cap. At a shared close, leave the unread 2H reads their weight."""
        boundary = now - now % FOUR_HOURS
        if now - boundary > 60:
            return True
        deadline = boundary + 45
        while True:
            if self._four_weight_ready(int(time.time())):
                return True
            if time.time() >= deadline:
                return False
            time.sleep(0.2)

    def _closed_four_bars(self, symbol: str, now: int) -> list[dict]:
        """After a 4H close, do not judge a series that still ends before the new candle."""
        bars = self.api.klines(symbol, "4h", 8, max_age=20)
        boundary = now - now % FOUR_HOURS
        if now >= boundary and (not bars or int(bars[-1].get("time") or 0) < boundary):
            bars = self.api.klines(symbol, "4h", 8, max_age=0)
        return bars

    def _four_hour_row(self, row: dict) -> dict:
        symbol = row["symbol"]
        now = int(time.time())
        weight_ok = self._await_four_weight(now)
        started = time.time()
        now = int(time.time())
        if weight_ok:
            bars = self._closed_four_bars(symbol, now)
        else:
            # Keep the 2H reserve. A later scan reads this coin once the minute has room.
            bars = []
        times = getattr(self, "_four_read_ms", None)
        if times is None:
            self._four_read_ms = {}
            times = self._four_read_ms
        times[symbol] = int((time.time() - started) * 1000)
        boundary = now - now % FOUR_HOURS
        saw_close = bool(bars) and int(bars[-1].get("time") or 0) >= boundary
        if saw_close:
            seen = getattr(self, "_four_close_seen", None)
            if seen is None:
                self._four_close_seen = {}
                seen = self._four_close_seen
            seen[symbol] = boundary
        pending = self.book.pending_setups().get(symbol) if self.book.ready() else None
        plan = breakout(symbol, bars, now) if saw_close or now >= boundary + 120 else None
        # A series that still ends before this close is the previous candle. Do not issue it.
        if now < boundary + 120 and not saw_close:
            plan = None
        volume = None
        if plan or pending:
            volume = self._cached_day_volume(symbol, now)
        read = chart_read(
            symbol, bars, now, float(row.get("price") or 0), pending, self.started_at, **self._issue_status(plan)
        )
        out = {**row, **read}
        # Only the open chart needs the lines. The board is sent every second.
        out.pop("levels", None)
        # Confirmation volume is the prior 1,440 closed minutes. Ticker volume is not a substitute.
        out["quote_volume"] = float(volume) if volume is not None else 0.0
        out["plan"] = plan
        out["stale"] = bool(now < boundary + 120 and not saw_close)
        return out

    def _issue_status(self, plan) -> dict:
        """Why a confirmed 4h plan is not a signal. Display only: reads saved state and cached volume."""
        if plan is None:
            return {}
        if self.book.setup_issued(plan.key):
            return {"was_issued": True}
        with self._day_lock:
            hit = self._day_volume.get(plan.symbol)
        volume = hit[1] if hit else None
        if any(p["symbol"] == plan.symbol for p in self.book.snapshot().get("open") or []):
            gate = "This coin already has an open trade."
        elif not self.auto_trade:
            gate = "Auto is paused."
        elif volume is None:
            gate = "The 24h volume check is not complete."
        elif volume < MIN_QUOTE:
            gate = f"24h volume is {volume / 1e6:.1f}M USDT; the minimum is 10M."
        elif self.book.issued_today(dhaka_day(int(time.time()))) >= 2:
            gate = "Both 4h plans for today are used."
        else:
            gate = self._minimum_block(plan.symbol, plan.low, plan.high) or "The next scan will check it."
        blocked = gate.startswith("Not traded:")
        return {"gate": gate, "trade_block": gate if blocked else ""}

    def _minimum_block(self, symbol: str, zone_low: float, zone_high: float) -> str:
        """Why this zone cannot be ordered. Empty when the current margin and filters allow it."""
        if not getattr(self, "auto_trade", False) and not self.book.two_hour_trade():
            return ""
        client = getattr(self.book, "client", None)
        getter = getattr(client, "known_filters", None)
        if getter is None or float(zone_low or 0) <= 0 or float(zone_high or 0) <= 0:
            return ""
        try:
            filters = getter(symbol)
        except Exception as exc:
            self.last_error = f"{symbol}: exchange filters unavailable ({exc})"
            return "Not traded: exchange filters unavailable"
        if not filters:
            return "Not traded: exchange filters unavailable"
        cap = float(self.book.margin_usdt) * float(self.book.leverage)
        reason = minimum_order_reason(
            float(zone_low),
            float(zone_high),
            float(filters.get("step") or 0),
            float(filters.get("min_qty") or 0),
            float(filters.get("min_notional") or 0),
            cap,
        )
        note = ""
        try:
            note = str(getattr(client, "filter_note", "") or "")
        except Exception:
            note = ""
        if note == "stale":
            if reason:
                return reason + " Exchange filters are stale; last good filters were used."
            self.last_error = f"{symbol}: exchange filters are stale; last good filters were used"
        return reason

    def _review_four_hour(self) -> None:
        now = int(time.time())
        open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
        for symbol, setup in list(self.book.pending_setups().items()):
            if symbol in open_syms:
                self.book.drop_setup(symbol)
                continue
            if self.book.setup_consumed(setup):
                self.book.drop_setup(symbol, "setup already used")
                continue
            plan = plan_from_setup(setup)
            tf = str(setup.get("pattern_tf") or "4h")
            if plan is None or tf != "4h":
                if tf == "2h":
                    continue
                self.book.drop_setup(symbol, "stale")
                continue
            if now >= plan.expires:
                self.book.drop_setup(symbol, "expired")
                continue
            try:
                price = float(self.api.last_price(symbol) or 0)
                minutes = self._retest_minutes(symbol)
                volume = self._cached_day_volume(symbol, now)
            except Exception as exc:
                self.last_error = f"{symbol}: {exc}"
                continue
            if volume is None:
                continue
            why = cancel_reason(plan, price, minutes, now, volume >= MIN_QUOTE)
            if why:
                self.book.drop_setup(symbol, why)

    def _drop_two_hour_pending(self) -> None:
        for symbol, setup in list(self.book.pending_setups().items()):
            if str(setup.get("pattern_tf") or "4h") == "2h":
                self.book.drop_setup(symbol, "2h trading off")

    def _two_hour_bars(self, symbol: str, now: int) -> list[dict] | None:
        """Use the 2h candles the analysis watch already loaded. No extra request."""
        held = self.two_hour.bars.get(symbol)
        if not held:
            return None
        boundary = now - now % 7200
        ready, bars = held
        if ready != boundary:
            return None
        return bars

    def _review_two_hour(self) -> None:
        now = int(time.time())
        limits = self.book.two_hour_limits()
        open_pos = {p["symbol"]: p for p in self.book.snapshot().get("open") or []}
        for symbol, setup in list(self.book.pending_setups().items()):
            if str(setup.get("pattern_tf") or "4h") != "2h":
                continue
            pos = open_pos.get(symbol)
            if pos:
                self.book.drop_setup(symbol)
                continue
            plan = plan_from_setup(setup)
            if plan is None:
                self.book.drop_setup(symbol, "stale")
                continue
            if now >= int(setup.get("expires_at") or plan.expires):
                self.book.drop_setup(symbol, "expired")
                continue
            try:
                price = float(self.api.last_price(symbol) or 0)
                minutes = self._retest_minutes(symbol)
                volume = self._cached_day_volume(symbol, now)
            except Exception as exc:
                self.last_error = f"{symbol}: {exc}"
                continue
            if volume is None:
                continue
            why = cancel_reason(plan, price, minutes, now, volume >= float(limits["min_quote"]), int(setup.get("expires_at") or 0) or None)
            if why:
                self.book.drop_setup(symbol, why)

    def _issue_two_hour(self, signals: list[dict]) -> None:
        now = int(time.time())
        day = dhaka_day(now)
        limits = self.book.two_hour_limits()
        open_pos = {p["symbol"]: p for p in self.book.snapshot().get("open") or []}
        pending = self.book.pending_setups()
        ready = []
        for row in signals:
            symbol = row["symbol"]
            if row.get("stale") or symbol in open_pos or symbol in pending:
                continue
            # A live 4H plan on this coin wins, even before it is issued.
            if row.get("plan") is not None:
                continue
            bars = self._two_hour_bars(symbol, now)
            if not bars:
                continue
            plan = breakout(symbol, bars, now, 7200, limits)
            if plan is None or now < plan.confirmed or now >= plan.confirmed + int(limits["retest_window"]):
                continue
            if plan.confirmed < self.started_at:
                continue
            held = open_pos.get(symbol)
            if held and str(held.get("side") or "") != plan.side:
                continue
            volume = self._cached_day_volume(symbol, now)
            if volume is None or volume < float(limits["min_quote"]):
                continue
            if self._minimum_block(plan.symbol, plan.low, plan.high):
                continue
            ready.append((volume, symbol, plan))
        ready.sort(key=lambda item: (-float(item[0]), item[1]))
        for volume, symbol, plan in ready:
            if self.book.issued_two_hour_today(day) >= (2 if self.book.daily_limit_mode() == "shared" else int(limits["max_issued_per_day"])):
                break
            setup = plan.as_setup(float(volume), "2h")
            # Research cancels an unfilled 2H plan at 2R. The fill still targets 4R.
            cancel_r = float(limits["cancel_r"])
            setup["take"] = plan.level + plan.sign * cancel_r * abs(plan.level - plan.stop)
            setup["cancel_r"] = cancel_r
            if isinstance(setup.get("plan"), dict):
                setup["plan"]["take"] = setup["take"]
            setup["expires_at"] = plan.confirmed + int(limits["retest_window"])
            setup["retest_delay"] = int(limits["retest_delay"])
            if not self.book.record_two_hour_issue(day, setup["setup_key"]):
                continue
            self.book.save_setup(setup)

    def _try_two_hour_entries(self) -> None:
        self._run_pending_entries("2h")

    def _issue_four_hour(self, signals: list[dict]) -> None:
        now = int(time.time())
        day = dhaka_day(now)
        open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
        pending = self.book.pending_setups()
        ready = []
        for row in signals:
            plan = row.get("plan")
            if plan is None or row.get("stale"):
                continue
            if now < plan.confirmed or now >= plan.expires:
                continue
            # A confirmation that closed before this process started is a restart catch-up.
            if plan.confirmed < self.started_at:
                continue
            held = pending.get(plan.symbol)
            if plan.symbol in open_syms:
                continue
            if held and str(held.get("pattern_tf") or "4h") == "4h":
                continue
            if held and str(held.get("pattern_tf") or "") == "2h":
                # 4H wins the coin. Drop the unfilled 2H plan before issuing the 4H one.
                self.book.drop_setup(plan.symbol, "4h wins")
                pending = self.book.pending_setups()
            if self.book.setup_issued(plan.key):
                continue
            if float(row.get("quote_volume") or 0) < MIN_QUOTE:
                continue
            if self._minimum_block(plan.symbol, plan.low, plan.high):
                continue
            ready.append(row)
        ready.sort(key=lambda row: (-float(row.get("quote_volume") or 0), row["symbol"]))
        for row in ready:
            if self.book.issued_today(day) >= 2:
                break
            plan = row["plan"]
            if not self.book.record_issue(day, plan.key):
                continue
            self.book.save_setup(plan.as_setup(float(row.get("quote_volume") or 0)))

    def _try_four_hour_entries(self) -> None:
        self._run_pending_entries("4h")

    def _run_pending_entries(self, tf: str) -> None:
        """Check every pending coin once, then retry only the coins whose minute bar is still missing."""
        self._entry_rate_limited = False
        watch = getattr(self.api, "watch_minute_trades", None)
        if watch:
            symbols = [
                symbol
                for symbol, setup in self.book.pending_setups().items()
                if str(setup.get("pattern_tf") or "4h") == tf
            ]
            watch(symbols)
        waiting = self._entry_round(tf, wait=False)
        while waiting and not self._entry_rate_limited:
            minute = int(time.time()) - int(time.time()) % 60
            exchange = self._exchange_now()
            if exchange is not None:
                minute = int(exchange) - int(exchange) % 60
            if exchange is None or exchange >= minute + ENTRY_WINDOW_SEC:
                break
            left = (minute + ENTRY_WINDOW_SEC) - exchange
            pause = ENTRY_RETRY_SEC if left > ENTRY_RETRY_SEC else max(0.0, left - 0.01)
            if pause <= 0:
                break
            time.sleep(pause)
            try:
                self._sync_book()
            except Exception as exc:
                self.last_error = str(exc)
            if tf == "2h":
                self._review_two_hour()
            else:
                self._review_four_hour()
            waiting = self._entry_round(tf, wait=False, only=set(waiting))
            exchange = self._exchange_now()
            if waiting and exchange is not None and exchange >= minute + ENTRY_WINDOW_SEC - 0.001:
                break
        if waiting and not self._entry_rate_limited:
            exchange = self._exchange_now()
            minute = int(exchange) - int(exchange) % 60 if exchange is not None else int(time.time()) - int(time.time()) % 60
            left = 0.0 if exchange is None else (minute + ENTRY_WINDOW_SEC) - exchange
            if left > 0:
                time.sleep(left)
            for symbol in waiting:
                self._skip_entry_minute(symbol, minute, "minute open missing")

    def _entry_round(self, tf: str, wait: bool, only: set[str] | None = None) -> list[str]:
        now = int(time.time())
        limits = self.book.two_hour_limits() if tf == "2h" else {}
        pending = [
            row for row in self.book.pending_setups().values()
            if str(row.get("pattern_tf") or "4h") == tf and (only is None or row.get("symbol") in only)
        ]
        pending.sort(key=lambda row: float(row.get("quote_volume") or 0), reverse=True)
        missing = []
        for setup in pending:
            plan = plan_from_setup(setup)
            if plan is None:
                continue
            if tf == "2h":
                open_pos = next((p for p in self.book.snapshot().get("open") or [] if p["symbol"] == plan.symbol), None)
                if open_pos and str(open_pos.get("side") or "") != plan.side:
                    self.book.drop_setup(plan.symbol, "opposite side")
                    continue
            try:
                price = float(self.api.last_price(plan.symbol) or 0)
                minutes = self._retest_minutes(plan.symbol)
                volume = self._cached_day_volume(plan.symbol, now)
            except Exception as exc:
                self.last_error = str(exc)
                continue
            min_quote = float(limits.get("min_quote", MIN_QUOTE))
            if volume is None or volume < min_quote:
                continue
            expires = int(setup.get("expires_at") or 0) or None
            if cancel_reason(plan, price, minutes, now, True, expires if tf == "2h" else None):
                continue
            opened_px = self._minute_entry(setup, plan, wait=wait)
            if opened_px is None:
                if getattr(self, "_minute_missing", False):
                    missing.append(plan.symbol)
                if getattr(self, "_entry_rate_limited", False):
                    break
                continue
            minute = self._pending_entry_minute
            ready = entry_ready(
                plan,
                opened_px,
                now,
                int(limits.get("retest_delay", 60)),
                expires,
                float(limits.get("min_risk", 0.009)),
                float(limits.get("max_risk", 0.0125)),
            ) if tf == "2h" else entry_ready(plan, opened_px, now)
            if not ready:
                self._mark_entry_minute(plan.symbol, minute)
                continue
            try:
                mark = float(self.api.mark_price(plan.symbol) or 0)
            except Exception as exc:
                self.last_error = str(exc)
                continue
            if mark <= 0 or plan.sign * (mark - plan.stop) <= 0:
                self.book.drop_setup(plan.symbol, "mark_beyond_stop")
                continue
            order = {
                **setup,
                "entry": opened_px,
                "price": opened_px,
                "entry_ok": True,
                "quote_volume": volume,
                "fixed_stop": True,
                "hard_notional": 30,
                "size_price": plan.high,
            }
            try:
                opened = self.book.open_trade(order)
            except Exception as exc:
                self.last_error = str(exc)
                opened = None
            self._mark_entry_minute(plan.symbol, minute)
            if opened:
                self.book.drop_setup(plan.symbol)
        return missing

    def _scan(self) -> None:
        if paused():
            self.last_error = pause_message()
            if self.book.ready() and self.book.state.get("open"):
                try:
                    self._sync_book(force=True)
                except Exception as exc:
                    self.last_error = str(exc)
            return
        if self.book.ready():
            try:
                self._sync_book(force=True)
            except Exception as exc:
                self.last_error = str(exc)
        # Pending retests are checked before the universe scan, so a slow scan cannot miss the minute.
        if self.book.ready() and self.auto_trade and self.book.pending_setups():
            self._review_four_hour()
            self._try_four_hour_entries()
            if self.book.two_hour_trade():
                self._review_two_hour()
                self._try_two_hour_entries()
        uni = self._with_open_pairs(self.api.top_movers(MOVERS_PER_SIDE, min_quote_volume=MIN_QUOTE))
        self._scan_symbols = [str(row.get("symbol") or "") for row in uni]
        self.api_ok = True
        previous = {row["symbol"]: row for row in self.signals}
        signals: list[dict] = []
        scan_error = ""
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(self._four_hour_row, row): row for row in uni}
            for fut in as_completed(futs):
                row = futs[fut]
                sym = row["symbol"]
                try:
                    signals.append(fut.result())
                except Exception as exc:
                    scan_error = f"{sym}: {exc}"
                    self.last_error = scan_error
                    old = previous.get(sym)
                    if old:
                        signals.append({**old, **row, "stale": True, "plan": None})
        if not scan_error:
            self.last_error = ""
        self._log_four_close(signals)
        order = {row["symbol"]: i for i, row in enumerate(uni)}
        signals.sort(key=lambda s: order.get(s["symbol"], 99))
        if self.book.ready() and self.auto_trade:
            try:
                self.book.adopt_missing(signals)
            except Exception as exc:
                self.last_error = str(exc)
            # Existing positions keep their own stop and target. No swing or flip close.
            self._review_four_hour()
            self._issue_four_hour(signals)
            self._try_four_hour_entries()
            # 2H orders stay off unless the saved setting is on. 4H runs first, so 4H wins a shared coin.
            if self.book.two_hour_trade():
                self._review_two_hour()
                self._issue_two_hour(signals)
                self._try_two_hour_entries()
            else:
                self._drop_two_hour_pending()
        open_pos = {p["symbol"]: p for p in self.book.snapshot().get("open") or []}
        pending_now = self.book.pending_setups() if self.book.ready() else {}
        for s in signals:
            pos = open_pos.get(s["symbol"])
            pending = pending_now.get(s["symbol"])
            # Issue uses the raw plan. The board shows a trade signal only after that plan is issued.
            if pending:
                s["side"] = str(pending.get("side") or "WAIT")
                s["reason"] = str(pending.get("reason") or "Pending 4h retest.")
                s["entry_ok"] = True
                s["pattern"] = "inside bar breakout"
                s["pattern_tf"] = str(pending.get("pattern_tf") or "4h")
                s["zone_low"] = float(pending.get("zone_low") or 0)
                s["zone_high"] = float(pending.get("zone_high") or 0)
                s["issue_state"] = "issued"
                s["fresh"] = not s.get("stale")
            else:
                s["fresh"] = False
                if s.get("side") in {"LONG", "SHORT"}:
                    s["side"] = "WAIT"
                    s["entry_ok"] = False
            s.pop("plan", None)
            if not pos:
                s["hold"] = ""
                s["hold_reason"] = ""
            else:
                s["hold"] = "HOLD"
                s["hold_reason"] = "Open trade stays on its own stop and target."
        with self.lock:
            self.universe = uni
            self.signals = signals
            self.last_scan_at = int(time.time())
            open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
            if signals and self.selected not in {s["symbol"] for s in signals} and self.selected not in open_syms:
                self.selected = signals[0]["symbol"]

    def _log_four_close(self, signals: list[dict]) -> None:
        now = int(time.time())
        boundary = now - now % 14400
        logged = getattr(self, "_logged_four_close", 0)
        if logged == boundary or now - boundary > 120 or not signals:
            return
        seen = getattr(self, "_four_close_seen", {})
        if any(seen.get(row["symbol"]) != boundary for row in signals):
            return
        times = getattr(self, "_four_read_ms", {})
        parts = [f"{row['symbol']}+{times.get(row['symbol'], 0)}ms" for row in signals]
        used = int(getattr(self.api, "used_weight_1m", 0) or 0)
        LOG.info("4h close read %s coins in %ss: %s", len(signals), now - boundary, " ".join(parts))
        LOG.info("4h close used weight %s", used)
        self._logged_four_close = boundary

    def _sync_book(self, force: bool = False) -> None:
        if not self.book.ready():
            return
        now = time.time()
        if not force and now - self._sync_at < 1:
            return
        self.book.sync()
        self._sync_at = now

    def refresh_marks(self) -> None:
        if not self.book.ready():
            return
        now = time.time()
        if now - self._marks_at < 0.8:
            return
        if not self.book.sync_marks():
            self._sync_book(force=True)
        self._marks_at = time.time()

    def chart(self, symbol: str, interval: str = "4h") -> dict:
        allowed = {"1m", "5m", "15m", "1h", "2h", "4h"}
        interval = interval if interval in allowed else "4h"
        try:
            return self._chart_live(symbol, interval)
        except Exception as exc:
            self.last_error = f"{symbol}: {exc}"
            cached = self._chart_cache.get((symbol, interval))
            if cached:
                return {**cached, "stale": True}
            raise

    def _chart_live(self, symbol: str, interval: str) -> dict:
        bars = self.api.klines(symbol, interval, 250, max_age=2)
        if interval == "2h":
            return self._chart_two_hour(symbol, bars)
        bars_4h = bars if interval == "4h" else self.api.klines(symbol, "4h", 8, max_age=20)
        cached = next((s for s in self.signals if s["symbol"] == symbol), None) or {}
        live_px = float(cached.get("price") or 0)
        if not live_px:
            try:
                live_px = float(self.api.last_price(symbol) or 0)
            except Exception:
                live_px = 0.0
        pending = chart_pending_setup(
            self.book.pending_setups(),
            symbol,
            {**cached, "symbol": symbol, "price": live_px},
        )
        now = int(time.time())
        read = chart_read(
            symbol, bars_4h, now, live_px, pending, self.started_at,
            **self._issue_status(breakout(symbol, bars_4h, now)),
        )
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        markers = []
        marker_time = int(read.get("pattern_time") or 0)
        if marker_time and bars:
            containing = [bar for bar in bars if int(bar["time"]) <= marker_time]
            if containing:
                marker_time = int(containing[-1]["time"])
        if marker_time:
            markers.append({
                "time": marker_time,
                "text": "inside bar breakout",
                "position": "belowBar" if read.get("side") == "LONG" else "aboveBar",
                "color": "#3dd68c" if read.get("side") == "LONG" else "#ff6b7a",
                "shape": "arrowUp" if read.get("side") == "LONG" else "arrowDown",
            })
        ov = {
            "support": read.get("support") or 0,
            "resistance": read.get("resistance") or 0,
            "support_note": read.get("support_note") or "",
            "resistance_note": read.get("resistance_note") or "",
            "pattern": read.get("pattern") or "",
            "markers": markers,
            "plan_steps": read.get("plan_steps") or [],
            "zone_low": read.get("zone_low") or 0,
            "zone_high": read.get("zone_high") or 0,
        }
        # Display only. Uses the 4h candles already loaded for this chart. Never a plan.
        if interval == "4h":
            ov["chart_pattern"] = read_chart_pattern(bars, now)
        sig = {**cached, **read, "symbol": symbol}
        payload = {
            "symbol": symbol,
            "interval": interval,
            "bars": bars,
            "overlays": ov,
            "signal": sig,
            "position": pos,
            "pending": pending,
            "price": live_px or (float(bars[-1]["close"]) if bars else 0.0),
            "analyzed_at": int(time.time()),
            "live": True,
        }
        self._chart_cache[(symbol, interval)] = payload
        return payload

    def _chart_two_hour(self, symbol: str, bars: list[dict]) -> dict:
        """2h view. Any 4h order on this coin is reported beside the read, never as a 2h setup."""
        now = int(time.time())
        row = next((s for s in self.signals if s["symbol"] == symbol), None) or {}
        price = float(row.get("price") or 0) or (float(bars[-1]["close"]) if bars else 0.0)
        read = self.two_hour.chart(symbol, bars, now, price)
        block = self._minimum_block(symbol, read.get("zone_low"), read.get("zone_high"))
        if block and read.get("state") in {"waiting", "retest"}:
            read = {**read, "trade_block": block, "reason": block, "active": False}
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        held = self.book.pending_setups().get(symbol)
        two_pending = held if held and str(held.get("pattern_tf") or "") == "2h" else None
        payload = {
            "symbol": symbol,
            "interval": "2h",
            "bars": bars,
            "overlays": {},
            "signal": read,
            "position": pos if pos and str(pos.get("pattern_tf") or "") == "2h" else None,
            "pending": chart_pending_setup({symbol: two_pending}, symbol, {"symbol": symbol, "price": price}) if two_pending else None,
            "four_hour_order": (
                {"kind": "open", "side": pos.get("side")} if pos and str(pos.get("pattern_tf") or "4h") != "2h"
                else {"kind": "pending", "side": held.get("side")} if held and str(held.get("pattern_tf") or "4h") != "2h" else None
            ),
            "price": price,
            "analyzed_at": now,
            "live": True,
        }
        self._chart_cache[(symbol, "2h")] = payload
        return payload

    def _two_hour_board(self, total: int) -> dict:
        board = {**self.two_hour.public(total), "analysis_only": not self.book.two_hour_trade(), "trading": self.book.two_hour_trade()}
        rows = board.get("rows") or {}
        for symbol, row in rows.items():
            block = self._minimum_block(symbol, row.get("zone_low"), row.get("zone_high"))
            if block and row.get("state") in {"waiting", "retest"}:
                row["trade_block"] = block
                row["reason"] = block
                row["active"] = False
        return board

    def state(self) -> dict:
        if paused():
            self.last_error = pause_message()
        if self.book.ready() and (not paused() or self.book.state.get("open")):
            try:
                self._sync_book()
            except Exception as exc:
                self.last_error = str(exc)
        snap = self.book.snapshot()
        with self.lock:
            signals = list(self.signals)
            selected = self.selected
            last_scan = self.last_scan_at
            err = self.last_error or self.book.last_error
        longs = sum(1 for s in signals if s.get("side") == "LONG")
        shorts = sum(1 for s in signals if s.get("side") == "SHORT")
        keys = self.keys.public()
        return {
            "ok": True,
            "product": "Trend Bot",
            "mode": "LIVE",
            "live_orders": bool(keys["configured"] and self.book.ready()),
            "keys": keys,
            "strategy": "Closed aligned 4h inside-bar breakout, both sides. Retest in the zone after 60s and before 30m. Fixed stop 0.95% behind the mother edge. Target 4R from the fill. Max 2 issued plans per Dhaka day.",
            "universe": f"Futures top {MOVERS_PER_SIDE} gainers + top {MOVERS_PER_SIDE} losers, 10M+ volume, plus open trades",
            "movers_per_side": MOVERS_PER_SIDE,
            "auto_trade": bool(self.auto_trade),
            "signal_rule": self.book.state.get("signal_rule") or "",
            "hard_notional": 30,
            "issued_today": self.book.issued_today(dhaka_day(int(time.time()))),
            "issued_2h_today": self.book.issued_two_hour_today(dhaka_day(int(time.time()))),
            "two_hour_trade": self.book.two_hour_trade(),
            "daily_limit_mode": self.book.daily_limit_mode(),
            "return_unfilled_slot": self.book.return_unfilled_slot(),
            "two_hour_limits": self.book.two_hour_limits(),
            "min_quote_volume": MIN_QUOTE,
            "chart_refresh_sec": 1,
            "scan_sec": self.scan_sec,
            "rr_target": 4.0,
            "risk_per_trade_pct": 0.5,
            "margin_usdt": self.book.margin_usdt,
            "leverage": self.book.leverage,
            "max_open": self.book.max_open,
            "selected": selected,
            "last_scan_at": last_scan,
            "scan_age_sec": int(time.time() - last_scan) if last_scan else None,
            "api_ok": self.api_ok,
            "error": pause_message() or err,
            "binance_pause": pause_message(),
            "longs": longs,
            "shorts": shorts,
            "signals": signals,
            "two_hour": self._two_hour_board(len(signals)),
            **snap,
            "rr_target": 4.0,
            "pending_setups": public_pending_setups(self.book.pending_setups(), signals),
            "pending_count": len(self.book.pending_setups()),
        }
