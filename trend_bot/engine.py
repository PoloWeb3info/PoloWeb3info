"""Scan liquid futures and trade chart structure with a candle pattern at the level."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from trend_bot.binance import BinancePublic
from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook
from trend_bot.strategy import NEAR, WING, _read, analyze, chart_overlays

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
        self.book.entry_guard = self.confirm_entry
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
            ready = [
                s for s in signals
                if s.get("fresh")
                and s["side"] in {"LONG", "SHORT"}
                and s.get("entry_ok", True)
                and s["symbol"] not in open_side
                and not s.get("stale")
                and not self.book.blocked_same_side(s["symbol"], s["side"])
            ]
            ready.sort(key=signal_volume, reverse=True)
            for s in ready:
                try:
                    self.book.open_trade(s)
                except Exception as exc:
                    self.last_error = str(exc)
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
        ov = chart_overlays(bars, overlay_sig if entry_name else trade, pattern_time)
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
            "strategy": "Chart plan on closed 15m: structure, held level, level state, rejection, location, stop, then target. A closed 5m or 15m pattern confirms only after that plan. No chase outside the 0.25% level band. Profit close on a closed 5m swing break",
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
        }
