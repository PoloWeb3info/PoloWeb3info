"""Scan liquid futures and trade chart structure with a candle pattern at the level."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

from trend_bot.binance import BinancePublic

# Live universe stays the current movers board. Research used a fixed pair basket.
MOVERS_PER_SIDE = 50
DAY_KLINE_LIMIT = 1500
DAY_ROLL_LIMIT = 5
DAY_SEED_PER_MINUTE = 4
RETEST_KLINE_LIMIT = 40
from trend_bot.four_hour import (
    breakout,
    cancel_reason,
    chart_read,
    dhaka_day,
    entry_ready,
    plan_from_setup,
    prior_quote_volume,
)
from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook, chart_pending_setup, public_pending_setups
from trend_bot.strategy import (
    MAX_SL,
    MIN_SL,
    NEAR,
    WING,
    _normal_15m_noise,
    _read,
    analyze,
    chart_overlays,
    entry_zone,
    price_in_zone,
    zone_confirm_close,
    zone_expires_at,
)

_ENTRY_PATTERNS = (
    "morning doji star",
    "evening doji star",
    "three outside up",
    "three outside down",
    "three white soldiers",
    "three black crows",
    "head and shoulders bottom",
    "head and shoulders top",
    "bearish engulfing",
    "bullish engulfing",
    "shooting star",
    "hammer",
    "evening star",
    "morning star",
    "inside bar break down",
    "inside bar break up",
    "bearish liquidity sweep",
    "bullish liquidity sweep",
    "double top",
    "double bottom",
    "break and retest",
)


def signal_volume(signal: dict) -> float:
    return float(signal.get("quote_volume") or 0)


FLIP_WAIT_SEC = 0


def should_reverse(held: str | None, signal_side: str | None) -> bool:
    """True only when the chart signal is the opposite LONG or SHORT. WAIT is not a change."""
    return held in {"LONG", "SHORT"} and signal_side in {"LONG", "SHORT"} and signal_side != held


def should_leave(held: str | None, signal_side: str | None) -> bool:
    """WAIT does not close an open trade and is not a signal change."""
    return False


def should_close_move(
    held: str | None,
    close: float = 0.0,
    support: float = 0.0,
    resistance: float = 0.0,
    broke_low: bool = False,
    broke_high: bool = False,
) -> bool:
    """A close inside the level's noise band is still at the level. A wick alone is not a break."""
    if held == "LONG":
        return bool(broke_low or (support and close and close < support * (1 - NEAR)))
    if held == "SHORT":
        return bool(broke_high or (resistance and close and close > resistance * (1 + NEAR)))
    return False


def _swing_indexes(bars: list[dict], kind: str) -> list[int]:
    found = []
    for i in range(WING, len(bars) - WING):
        window = bars[i - WING : i + WING + 1]
        if kind == "low" and float(bars[i]["low"]) == min(float(bar["low"]) for bar in window):
            found.append(i)
        if kind == "high" and float(bars[i]["high"]) == max(float(bar["high"]) for bar in window):
            found.append(i)
    return found


def profit_swing_break(side: str | None, entry: float, opened_at: float, bars_5m: list[dict]) -> bool:
    """After a closed 5m candle trades into profit, a later closed 5m close through the recent confirmed swing closes the trade."""
    if side not in {"LONG", "SHORT"} or entry <= 0 or len(bars_5m) < WING * 2 + 3:
        return False
    closed = bars_5m[:-1]
    opened = int(opened_at or 0)
    in_profit = False
    for i, bar in enumerate(closed):
        end = int(bar["time"]) + 300
        if opened and end <= opened:
            continue
        if side == "LONG" and float(bar["high"]) > entry:
            in_profit = True
        if side == "SHORT" and float(bar["low"]) < entry:
            in_profit = True
        if not in_profit:
            continue
        confirmed = closed[: i + 1]
        if side == "LONG":
            lows = [idx for idx in _swing_indexes(confirmed, "low") if int(confirmed[idx]["time"]) >= opened - 300]
            if lows and i > lows[-1] and float(bar["close"]) < float(confirmed[lows[-1]]["low"]):
                return True
        else:
            highs = [idx for idx in _swing_indexes(confirmed, "high") if int(confirmed[idx]["time"]) >= opened - 300]
            if highs and i > highs[-1] and float(bar["close"]) > float(confirmed[highs[-1]]["high"]):
                return True
    return False


def close_reason(
    held: str | None,
    signal_side: str | None,
    close: float = 0.0,
    support: float = 0.0,
    resistance: float = 0.0,
    broke_low: bool = False,
    broke_high: bool = False,
) -> str:
    """SIGNAL when the closed read flips. MOVE when the closed candle breaks the level. Empty means stay."""
    if should_reverse(held, signal_side):
        return "SIGNAL"
    if should_close_move(held, close, support, resistance, broke_low, broke_high):
        return "MOVE"
    return ""


def flip_ready(opposite_since: float, now: float, wait: int = FLIP_WAIT_SEC) -> bool:
    return opposite_since > 0 and now - opposite_since >= wait


def entry_pattern(reason: str) -> str:
    """Pattern named in the reason that opened the trade."""
    text = reason or ""
    for name in _ENTRY_PATTERNS:
        if name in text:
            return name
    return ""


def entry_candle(opened_at: float, reason: str) -> tuple[str, int]:
    """Timeframe and open time of the closed candle that opened the trade."""
    step = 300 if "· 5m " in (reason or "") else 900
    opened = int(opened_at or 0)
    if opened <= 0:
        return ("5m" if step == 300 else "15m", 0)
    closed_open = opened - (opened % step) - step
    return ("5m" if step == 300 else "15m", closed_open)


def trend_supports(side: str | None, trend_15m: str | None, trend_1h: str | None) -> bool | None:
    """True when both timeframes still match the open side. None means the trend is unknown."""
    if side not in {"LONG", "SHORT"}:
        return None
    if trend_15m not in {"UP", "DOWN"} or trend_1h not in {"UP", "DOWN"}:
        return None
    want = "UP" if side == "LONG" else "DOWN"
    return trend_15m == want and trend_1h == want


def should_exit_trend(held: str | None, trend_15m: str | None, trend_1h: str | None, stale: bool = False) -> bool:
    if stale:
        return False
    return trend_supports(held, trend_15m, trend_1h) is False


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
        self._day_volume: dict[str, tuple[int, float | None]] = {}
        self._day_bars: dict[str, list[tuple[int, float]]] = {}
        self._day_lock = threading.Lock()
        self._seed_bucket = 0
        self._seed_used = 0
        self._sync_at = 0.0
        self._marks_at = 0.0
        self._chart_cache: dict[tuple[str, str], dict] = {}
        self.book.entry_guard = self.confirm_zone_entry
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

    def _confirm_candle(self, signal: dict) -> dict | None:
        tf = str(signal.get("pattern_tf") or "15m")
        stamp = int(signal.get("pattern_time") or 0)
        if stamp <= 0:
            return None
        bars = self.api.klines(str(signal.get("symbol") or ""), tf, 80, max_age=2)
        for bar in bars:
            if int(bar["time"]) == stamp:
                return bar
        return None

    def _arm_setup(self, signal: dict) -> None:
        if self.book.setup_consumed(signal):
            self.last_error = f"{signal.get('symbol')}: setup already used, waiting for a new confirmation or level"
            return
        candle = self._confirm_candle(signal)
        if not candle:
            self.last_error = f"{signal.get('symbol')}: confirmation candle missing, setup not armed"
            return
        zone = entry_zone(
            str(signal.get("side") or ""),
            float(signal.get("support") or 0),
            float(signal.get("resistance") or 0),
            float(candle["open"]),
            float(candle["close"]),
        )
        if not zone:
            return
        pattern_time = int(signal.get("pattern_time") or 0)
        pattern_tf = str(signal.get("pattern_tf") or "15m")
        setup = {
            "symbol": signal["symbol"],
            "side": signal["side"],
            "zone_low": zone[0],
            "zone_high": zone[1],
            "support": float(signal.get("support") or 0),
            "resistance": float(signal.get("resistance") or 0),
            "stop": float(signal.get("stop") or 0),
            "take": float(signal.get("take") or 0),
            "rr": float(signal.get("rr") or 1),
            "pattern": signal.get("pattern") or "",
            "pattern_tf": pattern_tf,
            "pattern_time": pattern_time,
            "confirm_close_at": zone_confirm_close(pattern_time, pattern_tf),
            "expires_at": zone_expires_at(pattern_time, pattern_tf),
            "quote_volume": float(signal.get("quote_volume") or 0),
            "size_scale": signal.get("size_scale", 1),
            "reason": signal.get("reason") or "",
            "created_at": int(time.time()),
        }
        self.book.save_setup(setup)

    def _setup_cancel_reason(self, setup: dict, signal: dict | None, now: int) -> str:
        if now >= int(setup.get("expires_at") or 0):
            return "expired"
        if not signal or signal.get("stale"):
            return "stale setup"
        side = str(setup.get("side") or "")
        close_side = str(signal.get("close_side") or "WAIT")
        if close_side in {"LONG", "SHORT"} and close_side != side:
            return "opposite closed side"
        support = float(setup.get("support") or 0)
        resistance = float(setup.get("resistance") or 0)
        close = float(signal.get("closed_close") or 0)
        price = float(signal.get("price") or 0)
        if side == "LONG":
            if support and ((close and close < support * (1 - NEAR)) or (price and price < support) or signal.get("broke_low")):
                return "level break"
            if signal.get("side") in {"LONG", "SHORT"} and (
                signal.get("side") != side or int(signal.get("pattern_time") or 0) != int(setup.get("pattern_time") or 0)
            ):
                return "changed setup"
        if side == "SHORT":
            if resistance and ((close and close > resistance * (1 + NEAR)) or (price and price > resistance) or signal.get("broke_high")):
                return "level break"
            if signal.get("side") in {"LONG", "SHORT"} and (
                signal.get("side") != side or int(signal.get("pattern_time") or 0) != int(setup.get("pattern_time") or 0)
            ):
                return "changed setup"
        return ""

    def _review_setups(self, signals: list[dict], open_side: dict) -> None:
        by_symbol = {row["symbol"]: row for row in signals}
        now = int(time.time())
        for symbol, setup in list(self.book.pending_setups().items()):
            if symbol in open_side:
                self.book.drop_setup(symbol)
                continue
            if self.book.setup_consumed(setup):
                self.book.drop_setup(symbol, "setup already used")
                continue
            why = self._setup_cancel_reason(setup, by_symbol.get(symbol), now)
            if why:
                self.book.drop_setup(symbol, why)

    def _try_zone_entries(self, signals: list[dict]) -> None:
        by_symbol = {row["symbol"]: row for row in signals}
        pending = list(self.book.pending_setups().values())
        pending.sort(key=lambda row: float(row.get("quote_volume") or 0), reverse=True)
        for setup in pending:
            symbol = setup["symbol"]
            signal = by_symbol.get(symbol) or {}
            if signal.get("stale"):
                continue
            price = float(signal.get("price") or 0)
            volume = float(signal.get("quote_volume") or 0)
            if volume < 20_000_000:
                continue
            if not price_in_zone(price, float(setup["zone_low"]), float(setup["zone_high"])):
                continue
            order = {
                **setup,
                "entry": price,
                "price": price,
                "entry_ok": True,
                "quote_volume": volume,
            }
            try:
                opened = self.book.open_trade(order)
            except Exception as exc:
                self.last_error = str(exc)
                opened = None
            if opened:
                self.book.drop_setup(symbol)

    def confirm_zone_entry(self, signal: dict) -> dict | None:
        """Recheck the 4h retest on the executable price. None means do not send the order."""
        plan = plan_from_setup(signal)
        if plan is None or plan.side not in {"LONG", "SHORT"}:
            return None
        now = int(time.time())
        price = float(self.api.last_price(plan.symbol) or 0)
        minutes = self._retest_minutes(plan.symbol)
        volume = self._cached_day_volume(plan.symbol, now)
        if volume is None or volume < 20_000_000:
            return None
        why = cancel_reason(plan, price, minutes, now, True)
        if why or not entry_ready(plan, price, now):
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
        return checked

    def confirm_entry(self, signal: dict) -> dict | None:
        """Re-run the chart plan on the current executable price. None means do not send the order."""
        symbol = str(signal.get("symbol") or "")
        side = str(signal.get("side") or "")
        if not symbol or side not in {"LONG", "SHORT"}:
            return None
        price = float(self.api.last_price(symbol) or 0)
        if price <= 0:
            return None
        b15 = self.api.klines(symbol, "15m", 250, max_age=2)
        b1h = self.api.klines(symbol, "1h", 99, max_age=30)
        b5 = self.api.klines(symbol, "5m", 250, max_age=2)
        fresh = analyze(symbol, b15, price, b1h, bars_5m=b5)
        if fresh.side != side or not fresh.entry_ok or fresh.stop <= 0 or fresh.take <= 0:
            return None
        level = float(fresh.support or 0) if side == "LONG" else float(fresh.resistance or 0)
        if side == "LONG" and (level <= 0 or price < level):
            return None
        if side == "SHORT" and (level <= 0 or price > level):
            return None
        checked = dict(signal)
        checked.update(fresh.as_dict())
        checked["entry"] = price
        checked["price"] = price
        checked["quote_volume"] = signal.get("quote_volume")
        checked["size_scale"] = signal.get("size_scale", fresh.size_scale)
        return checked

    def _analyze_row(self, row: dict) -> dict:
        sym = row["symbol"]
        b15 = self.api.klines(sym, "15m", 250, max_age=8)
        b1h = self.api.klines(sym, "1h", 99, max_age=30)
        # A closed 5m candle is enough. Do not refetch the forming 5m candle on every scan.
        b5 = self.api.klines(sym, "5m", 250, max_age=30)
        sig = analyze(sym, b15, float(row.get("price") or 0), b1h, bars_5m=b5)
        out = {**row, **sig.as_dict()}
        view = _read(b15) if len(b15) >= 2 else {}
        closed = (view.get("closed") or [None])[-1]
        # The close decision uses the closed 15m candle, even when the entry came from 5m.
        out["closed_close"] = float(closed["close"]) if closed else 0.0
        out["broke_low"] = bool(view.get("broke_low"))
        out["broke_high"] = bool(view.get("broke_high"))
        if not out.get("pattern_time") and len(b15) >= 2:
            out["pattern_time"] = int(b15[-2]["time"])
        out["pattern_tf"] = sig.pattern_tf or "15m"
        out["close_side"] = sig.close_side or "WAIT"
        return out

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

    def _four_hour_row(self, row: dict) -> dict:
        symbol = row["symbol"]
        now = int(time.time())
        bars = self.api.klines(symbol, "4h", 8, max_age=20)
        pending = self.book.pending_setups().get(symbol) if self.book.ready() else None
        read = chart_read(symbol, bars, now, float(row.get("price") or 0), pending)
        plan = breakout(symbol, bars, now)
        volume = None
        if plan or pending:
            volume = self._cached_day_volume(symbol, now)
        out = {**row, **read}
        # Confirmation volume is the prior 1,440 closed minutes. Ticker volume is not a substitute.
        out["quote_volume"] = float(volume) if volume is not None else 0.0
        out["plan"] = plan
        out["stale"] = False
        return out

    def _review_four_hour(self) -> None:
        now = int(time.time())
        open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
        for symbol, setup in list(self.book.pending_setups().items()):
            if symbol in open_syms:
                self.book.drop_setup(symbol)
                continue
            plan = plan_from_setup(setup)
            if plan is None or str(setup.get("pattern_tf") or "") != "4h":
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
            why = cancel_reason(plan, price, minutes, now, volume >= 20_000_000)
            if why:
                self.book.drop_setup(symbol, why)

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
            if plan.symbol in open_syms or plan.symbol in pending:
                continue
            if self.book.setup_issued(plan.key):
                continue
            if float(row.get("quote_volume") or 0) < 20_000_000:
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
        now = int(time.time())
        pending = list(self.book.pending_setups().values())
        pending.sort(key=lambda row: float(row.get("quote_volume") or 0), reverse=True)
        for setup in pending:
            plan = plan_from_setup(setup)
            if plan is None:
                continue
            try:
                price = float(self.api.last_price(plan.symbol) or 0)
                minutes = self._retest_minutes(plan.symbol)
                volume = self._cached_day_volume(plan.symbol, now)
            except Exception as exc:
                self.last_error = str(exc)
                continue
            if volume is None or volume < 20_000_000:
                continue
            if cancel_reason(plan, price, minutes, now, True) or not entry_ready(plan, price, now):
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
                "entry": price,
                "price": price,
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
            if opened:
                self.book.drop_setup(plan.symbol)

    def _scan(self) -> None:
        if self.book.ready():
            try:
                self._sync_book(force=True)
            except Exception as exc:
                self.last_error = str(exc)
        uni = self._with_open_pairs(self.api.top_movers(MOVERS_PER_SIDE, min_quote_volume=20_000_000))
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
        open_pos = {p["symbol"]: p for p in self.book.snapshot().get("open") or []}
        for s in signals:
            pos = open_pos.get(s["symbol"])
            s["fresh"] = bool(s.get("plan")) and not s.get("stale")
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
        allowed = {"1m", "5m", "15m", "1h", "4h"}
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
        read = chart_read(symbol, bars_4h, int(time.time()), live_px, pending)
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

    def state(self) -> dict:
        if self.book.ready():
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
            "universe": f"Futures top {MOVERS_PER_SIDE} gainers + top {MOVERS_PER_SIDE} losers, 20M+ volume, plus open trades",
            "movers_per_side": MOVERS_PER_SIDE,
            "auto_trade": bool(self.auto_trade),
            "signal_rule": self.book.state.get("signal_rule") or "",
            "hard_notional": 30,
            "issued_today": self.book.issued_today(dhaka_day(int(time.time()))),
            "min_quote_volume": 20_000_000,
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
            "error": err,
            "longs": longs,
            "shorts": shorts,
            "signals": signals,
            **snap,
            "rr_target": 4.0,
            "pending_setups": public_pending_setups(self.book.pending_setups(), signals),
            "pending_count": len(self.book.pending_setups()),
        }
