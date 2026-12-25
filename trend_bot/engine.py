"""Scan liquid futures and trade chart structure with a candle pattern at the level."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

from trend_bot.binance import BinancePublic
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
        self.auto_trade = True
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
        """Recheck the pending zone on the executable price. None means do not send the order."""
        symbol = str(signal.get("symbol") or "")
        side = str(signal.get("side") or "")
        zone_low = float(signal.get("zone_low") or 0)
        zone_high = float(signal.get("zone_high") or 0)
        if not symbol or side not in {"LONG", "SHORT"} or zone_low <= 0 or zone_high < zone_low:
            return None
        price = float(self.api.last_price(symbol) or 0)
        if not price_in_zone(price, zone_low, zone_high):
            return None
        b15 = self.api.klines(symbol, "15m", 250, max_age=2)
        if len(b15) < 42:
            return None
        view = _read(b15)
        fresh = analyze(symbol, b15, price, self.api.klines(symbol, "1h", 99, max_age=30), bars_5m=self.api.klines(symbol, "5m", 250, max_age=2))
        close_side = str(fresh.close_side or "WAIT")
        if close_side in {"LONG", "SHORT"} and close_side != side:
            return None
        support = float(signal.get("support") or 0)
        resistance = float(signal.get("resistance") or 0)
        closed_close = float(view["closed"][-1]["close"]) if view.get("closed") else 0.0
        if side == "LONG" and (price < support or (closed_close and closed_close < support * (1 - NEAR)) or view.get("broke_low")):
            return None
        if side == "SHORT" and (price > resistance or (closed_close and closed_close > resistance * (1 + NEAR)) or view.get("broke_high")):
            return None
        stop = float(signal.get("stop") or 0)
        take = float(signal.get("take") or 0)
        if side == "LONG" and not (stop < price < take):
            return None
        if side == "SHORT" and not (take < price < stop):
            return None
        noise = _normal_15m_noise(view.get("closed") or [])
        sl_pct = abs(price - stop) / price if price else 0.0
        if sl_pct < MIN_SL or (noise and sl_pct < noise) or sl_pct > MAX_SL:
            return None
        risk = abs(price - stop)
        reward = abs(take - price)
        if risk <= 0 or reward / risk < 1:
            return None
        checked = dict(signal)
        checked["entry"] = price
        checked["price"] = price
        checked["stop"] = stop
        checked["take"] = take
        checked["sl_pct"] = sl_pct
        checked["rr"] = round(reward / risk, 2)
        checked["entry_ok"] = True
        checked["side"] = side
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

    def _scan(self) -> None:
        if self.book.ready():
            try:
                self._sync_book(force=True)
            except Exception as exc:
                self.last_error = str(exc)
        uni = self._with_open_pairs(self.api.top_movers(50, min_quote_volume=20_000_000))
        self.api_ok = True
        previous = {row["symbol"]: row for row in self.signals}
        signals: list[dict] = []
        scan_error = ""
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(self._analyze_row, row): row for row in uni}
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
                        signals.append({**old, **row, "stale": True})
        if not scan_error:
            self.last_error = ""
        order = {row["symbol"]: i for i, row in enumerate(uni)}
        signals.sort(key=lambda s: order.get(s["symbol"], 99))
        if self.book.ready():
            for s in signals:
                if not s.get("stale"):
                    self.book.note_signal(s["symbol"], str(s.get("side") or "WAIT"))
        seeded = self.book.signals_seeded() if self.book.ready() else False
        for s in signals:
            side = str(s.get("side") or "WAIT")
            s["fresh"] = bool(seeded and not s.get("stale") and self.book.is_new_signal(s["symbol"], side))
        if self.book.ready() and self.auto_trade:
            try:
                self.book.adopt_missing(signals)
            except Exception as exc:
                self.last_error = str(exc)
            open_pos = {p["symbol"]: p for p in self.book.snapshot().get("open") or []}
            # WAIT is not a signal change. An opposite closed signal, or a closed swing break, closes now.
            for s in signals:
                if s.get("stale"):
                    continue
                pos = open_pos.get(s["symbol"])
                if not pos or pos.get("legacy"):
                    s["flip_wait"] = 0
                    continue
                # A 5m opposite print does not close. Only the closed 15m side can flip the trade.
                side = str(s.get("close_side") or "WAIT")
                why = close_reason(
                    pos.get("side"),
                    side,
                    float(s.get("closed_close") or 0),
                    float(pos.get("support") or s.get("support") or 0),
                    float(pos.get("resistance") or s.get("resistance") or 0),
                    bool(s.get("broke_low")),
                    bool(s.get("broke_high")),
                )
                if not why:
                    try:
                        bars_5m = self.api.klines(s["symbol"], "5m", 250, max_age=8)
                        if profit_swing_break(
                            pos.get("side"),
                            float(pos.get("entry") or 0),
                            float(pos.get("opened_at") or 0),
                            bars_5m,
                        ):
                            why = "SWING"
                    except Exception as exc:
                        self.last_error = str(exc)
                if why:
                    try:
                        self.book.close_symbol(s["symbol"], why)
                    except Exception as exc:
                        self.last_error = str(exc)
                    s["flip_wait"] = 0
                else:
                    try:
                        self.book.clear_opposite(s["symbol"])
                    except Exception as exc:
                        self.last_error = str(exc)
                    s["flip_wait"] = 0
            open_side = {p["symbol"]: p["side"] for p in self.book.snapshot().get("open") or []}
            self._review_setups(signals, open_side)
            ready = [
                s for s in signals
                if s.get("fresh")
                and s["side"] in {"LONG", "SHORT"}
                and s.get("entry_ok", True)
                and s["symbol"] not in open_side
                and s["symbol"] not in self.book.pending_setups()
                and not s.get("stale")
                and not self.book.blocked_same_side(s["symbol"], s["side"])
                and not self.book.setup_consumed(s)
            ]
            ready.sort(key=signal_volume, reverse=True)
            for s in ready:
                try:
                    self._arm_setup(s)
                except Exception as exc:
                    self.last_error = str(exc)
            self._try_zone_entries(signals)
        if self.book.ready():
            self.book.remember_signals(signals)
        open_pos = {p["symbol"]: p for p in self.book.snapshot().get("open") or []}
        held_now = {sym: pos.get("side") for sym, pos in open_pos.items()}
        for s in signals:
            pos = open_pos.get(s["symbol"])
            if not pos:
                s["hold"] = ""
                s["hold_reason"] = ""
            elif pos.get("legacy"):
                s["hold"] = "HOLD"
                s["hold_reason"] = "Old analysis trade. Stays until its own SL or TP."
            else:
                s["hold"] = "HOLD"
                s["hold_reason"] = "Open trade. WAIT is not a change. An opposite closed signal, or a closed swing break, closes it now. SL and TP still close it."
            signal_side = str(s.get("side") or "")
            held = held_now.get(s["symbol"])
            if not held and self.book.blocked_same_side(s["symbol"], signal_side):
                s["blocked"] = True
                s["reason"] = "Closed already. Waiting for a fresh signal."
            elif not held and signal_side in {"LONG", "SHORT"} and not s.get("fresh") and not s.get("stale"):
                s["blocked"] = True
                s["old_signal"] = True
                s["reason"] = "Old signal. Trade only when a new signal appears."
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

    def chart(self, symbol: str, interval: str = "15m") -> dict:
        allowed = {"1m", "5m", "15m", "1h", "4h"}
        interval = interval if interval in allowed else "15m"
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
        b15 = bars if interval == "15m" else self.api.klines(symbol, "15m", 250, max_age=2)
        b1h = bars if interval == "1h" else self.api.klines(symbol, "1h", 99, max_age=30)
        b5 = bars if interval == "5m" else self.api.klines(symbol, "5m", 250, max_age=15)
        cached = next((s for s in self.signals if s["symbol"] == symbol), None) or {}
        live_px = float(cached.get("price") or 0)
        if not live_px:
            try:
                live_px = float(self.api.last_price(symbol) or 0)
            except Exception:
                live_px = 0.0
        trade = analyze(symbol, b15, live_px or None, b1h, bars_5m=b5)
        live = trade.as_dict()
        pattern_time = int(trade.pattern_time or 0) or (int(b15[-2]["time"]) if len(b15) >= 2 else 0)
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        entry_name = ""
        entry_tf = "15m"
        entry_time = 0
        if pos:
            entry_name = str(pos.get("pattern") or "") or entry_pattern(str(pos.get("reason") or ""))
            entry_tf, guessed = entry_candle(float(pos.get("opened_at") or 0), str(pos.get("reason") or ""))
            entry_time = int(pos.get("pattern_time") or 0) or guessed
            if pos.get("pattern_tf"):
                entry_tf = str(pos.get("pattern_tf"))
        overlay_sig = trade
        if entry_name:
            overlay_sig = analyze(symbol, b15, live_px or None, b1h, bars_5m=b5)
            overlay_sig.pattern = entry_name
            if pos and pos.get("side") in {"LONG", "SHORT"}:
                overlay_sig.side = str(pos.get("side"))
            pattern_time = entry_time or pattern_time
        pending = chart_pending_setup(self.book.pending_setups(), symbol, {**cached, **live, "symbol": symbol, "price": live_px})
        if pending:
            pattern_time = int(pending.get("pattern_time") or 0) or pattern_time
            if pending.get("pattern"):
                overlay_sig = replace(
                    trade,
                    pattern=str(pending.get("pattern") or ""),
                    side=str(pending.get("side") or trade.side),
                )
        ov = chart_overlays(bars, overlay_sig if (entry_name or pending) else trade, pattern_time)
        if pending:
            if float(pending.get("support") or 0) > 0:
                ov["support"] = float(pending["support"])
            if float(pending.get("resistance") or 0) > 0:
                ov["resistance"] = float(pending["resistance"])
            ov["pattern"] = str(pending.get("pattern") or ov.get("pattern") or "")
        sig = {**cached, **live, "symbol": symbol}
        if entry_name:
            sig["entry_pattern"] = entry_name
            sig["entry_pattern_time"] = entry_time
            sig["entry_tf"] = entry_tf
        if cached.get("old_signal") and live.get("side") == cached.get("side"):
            sig["old_signal"] = True
            sig["blocked"] = True
            sig["reason"] = "Old signal. Trade only when a new signal appears."
        live["flip_wait"] = 0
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
            "strategy": "Chart plan on closed 15m: structure, held level, level state, rejection, location, stop, then target. A closed 5m or 15m pattern confirms a pending setup. Entry waits for price inside the level zone. Profit close on a closed 5m swing break",
            "universe": "Futures top 50 gainers + top 50 losers, 20M+ volume, plus open trades",
            "min_quote_volume": 20_000_000,
            "chart_refresh_sec": 1,
            "scan_sec": self.scan_sec,
            "rr_target": 1.0,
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
            "pending_setups": public_pending_setups(self.book.pending_setups(), signals),
            "pending_count": len(self.book.pending_setups()),
        }
