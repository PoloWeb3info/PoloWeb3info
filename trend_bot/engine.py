"""Scan liquid futures and place live 2R trend setups when API keys are saved."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from trend_bot.binance import BinancePublic
from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook
from trend_bot.live import HOT_SL_USD, HOT_TP_USD, dollar_exits
from trend_bot.strategy import analyze, chart_overlays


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
        b15 = self.api.klines(sym, "15m", 250)
        b1h = self.api.klines(sym, "1h", 120)
        hot = row.get("bucket") == "HOT"
        sig = analyze(sym, b15, b1h, fixed_exit=hot)
        out = {**row, **sig.as_dict()}
        if hot and out.get("side") in {"LONG", "SHORT"} and float(out.get("entry") or 0) > 0:
            qty = (self.book.margin_usdt * self.book.leverage) / float(out["entry"])
            stop, take = dollar_exits(float(out["entry"]), qty, out["side"])
            out["stop"] = round(stop, 8)
            out["take"] = round(take, 8)
            out["rr"] = round(HOT_TP_USD / HOT_SL_USD, 2)
            out["reason"] = f"{out.get('reason') or ''} · hot SL ${HOT_SL_USD:.2f} / TP ${HOT_TP_USD:.2f}"
        return out

    def scan(self) -> None:
        uni = self.api.top_movers(10)
        self.api_ok = True
        signals: list[dict] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = {pool.submit(self._analyze_row, row): row["symbol"] for row in uni}
            for fut in as_completed(futs):
                sym = futs[fut]
                try:
                    signals.append(fut.result())
                except Exception as exc:
                    self.last_error = f"{sym}: {exc}"
        order = {row["symbol"]: i for i, row in enumerate(uni)}
        signals.sort(key=lambda s: order.get(s["symbol"], 99))
        if self.book.ready():
            try:
                self._sync_book(force=True)
            except Exception as exc:
                self.last_error = str(exc)
            hot_symbols = {row["symbol"] for row in uni if row.get("bucket") == "HOT"}
            try:
                self.book.apply_hot_exits(hot_symbols)
            except Exception as exc:
                self.last_error = str(exc)
            if self.auto_trade:
                ready = [s for s in signals if s["side"] in {"LONG", "SHORT"}]
                ready.sort(key=lambda s: abs(float(s.get("change_pct") or 0)))
                for s in ready:
                    try:
                        self.book.open_trade(s)
                    except Exception as exc:
                        self.last_error = str(exc)
        with self.lock:
            self.universe = uni
            self.signals = signals
            self.last_scan_at = int(time.time())
            if signals and self.selected not in {s["symbol"] for s in signals}:
                self.selected = signals[0]["symbol"]

    def _sync_book(self, force: bool = False) -> None:
        if not self.book.ready():
            return
        now = time.time()
        if not force and now - self._sync_at < 2:
            return
        self.book.sync()
        self._sync_at = now

    def chart(self, symbol: str, interval: str = "15m") -> dict:
        allowed = {"1m", "5m", "15m", "1h", "4h"}
        interval = interval if interval in allowed else "15m"
        bars = self.api.klines(symbol, interval, 250, max_age=0.8)
        b15 = bars if interval == "15m" else self.api.klines(symbol, "15m", 250, max_age=0.8)
        b1h = self.api.klines(symbol, "1h", 120)
        ov = chart_overlays(bars)
        cached = next((s for s in self.signals if s["symbol"] == symbol), None) or {}
        hot = cached.get("bucket") == "HOT" or any(
            row.get("symbol") == symbol and row.get("bucket") == "HOT" for row in self.universe
        )
        live = analyze(symbol, b15, b1h, fixed_exit=hot).as_dict()
        sig = {**cached, **live, "symbol": symbol}
        if hot and sig.get("side") in {"LONG", "SHORT"} and float(sig.get("entry") or 0) > 0:
            qty = (self.book.margin_usdt * self.book.leverage) / float(sig["entry"])
            stop, take = dollar_exits(float(sig["entry"]), qty, sig["side"])
            sig["stop"] = round(stop, 8)
            sig["take"] = round(take, 8)
            sig["rr"] = round(HOT_TP_USD / HOT_SL_USD, 2)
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
            "strategy": "Supertrend + EMA pullback",
            "universe": "Futures top 10 gainers + top 10 losers + 10 hot",
            "chart_refresh_sec": 1,
            "scan_sec": self.scan_sec,
            "rr_target": 2.0,
            "risk_per_trade_pct": 0.5,
            "margin_usdt": self.book.margin_usdt,
            "leverage": self.book.leverage,
            "max_open": self.book.max_open,
            "hot_sl_usd": HOT_SL_USD,
            "hot_tp_usd": HOT_TP_USD,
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
