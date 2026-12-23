"""Scan liquid futures and place live daily VWAP 1R setups when API keys are saved."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from trend_bot.binance import BinancePublic
from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook
from trend_bot.patterns import pattern_confirm
from trend_bot.strategy import analyze, chart_overlays, with_live_price


def signal_volume(signal: dict) -> float:
    return float(signal.get("quote_volume") or 0)


def should_reverse(held: str | None, signal_side: str | None) -> bool:
    return held in {"LONG", "SHORT"} and signal_side in {"LONG", "SHORT"} and signal_side != held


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
        self.api_ok = False
        self.universe: list[dict] = []
        self.signals: list[dict] = []
        self.selected = "BTCUSDT"
        self.scan_sec = 4
        self.auto_trade = True
        self._sync_at = 0.0
        self._marks_at = 0.0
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

    def _analyze_row(self, row: dict) -> dict:
        sym = row["symbol"]
        # Keep the old kline refresh so the scan does not trip Binance limits.
        # The ticker price is applied on every scan, so a forming-candle reverse
        # is seen even while the cached candle is a little old.
        b15 = with_live_price(self.api.klines(sym, "15m", 250, max_age=120), float(row.get("price") or 0))
        sig = analyze(sym, b15)
        # Fetch 1m candles only after a VWAP cross, so the scan stays inside Binance limits.
        if sig.side in {"LONG", "SHORT"}:
            try:
                bars_1m = self.api.klines(sym, "1m", 80, max_age=15)
                ok, detail = pattern_confirm(sig.side, bars_1m)
            except Exception as exc:
                ok, detail = False, f"Pattern check failed: {exc}"
            if not ok:
                waited = sig.as_dict()
                waited["side"] = "WAIT"
                waited["reason"] = detail
                waited["stop"] = 0.0
                waited["take"] = 0.0
                return {**row, **waited}
            sig.reason = f"{sig.reason} · {detail}"
        return {**row, **sig.as_dict()}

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
        uni = self._with_open_pairs(self.api.top_movers(50, min_quote_volume=10_000_000))
        self.api_ok = True
        previous = {row["symbol"]: row for row in self.signals}
        signals: list[dict] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(self._analyze_row, row): row for row in uni}
            for fut in as_completed(futs):
                row = futs[fut]
                sym = row["symbol"]
                try:
                    signals.append(fut.result())
                except Exception as exc:
                    self.last_error = f"{sym}: {exc}"
                    old = previous.get(sym)
                    if old:
                        signals.append({**old, **row, "stale": True})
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
            # Open trades, including ones from the previous analysis, stay until
            # their own exchange SL or TP. A new VWAP cross does not close them.
            open_side = {p["symbol"]: p["side"] for p in self.book.snapshot().get("open") or []}
            ready = [
                s for s in signals
                if s.get("fresh")
                and s["side"] in {"LONG", "SHORT"}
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
                s["hold_reason"] = "VWAP trade. Exit only at SL or TP."
            signal_side = str(s.get("side") or "")
            if not side and self.book.blocked_same_side(s["symbol"], signal_side):
                s["blocked"] = True
                s["reason"] = "Closed already. Waiting for a fresh signal."
            elif not side and signal_side in {"LONG", "SHORT"} and not s.get("fresh") and not s.get("stale"):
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
        bars = self.api.klines(symbol, interval, 250, max_age=0.8)
        b15 = bars if interval == "15m" else self.api.klines(symbol, "15m", 250, max_age=0.8)
        ov = chart_overlays(bars)
        cached = next((s for s in self.signals if s["symbol"] == symbol), None) or {}
        live = analyze(symbol, b15).as_dict()
        sig = {**cached, **live, "symbol": symbol}
        if cached.get("old_signal") and live.get("side") == cached.get("side"):
            sig["old_signal"] = True
            sig["blocked"] = True
            sig["reason"] = "Old signal. Trade only when a new signal appears."
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        return {
            "symbol": symbol,
            "interval": interval,
            "bars": bars,
            "overlays": ov,
            "signal": sig,
            "position": pos,
            "analyzed_at": int(time.time()),
            "live": True,
        }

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
            "strategy": "Daily VWAP cross 0.10%",
            "universe": "Futures top 50 gainers + top 50 losers, 10M+ volume, plus open trades",
            "min_quote_volume": 10_000_000,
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
