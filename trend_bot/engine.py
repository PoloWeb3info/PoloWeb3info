"""Scan liquid futures, mark paper positions, open only 2R trend setups."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from trend_bot.binance import BinancePublic
from trend_bot.paper import PaperBook
from trend_bot.strategy import analyze, chart_overlays


class Engine:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.book = PaperBook(data_dir / "paper.json")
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
        self.scan_sec = 45
        self.auto_trade = True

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

    def _loop(self) -> None:
        while self.running:
            try:
                self.scan()
            except Exception as exc:
                self.last_error = str(exc)
            time.sleep(self.scan_sec)

    def scan(self) -> None:
        uni = self.api.top_symbols(30)
        self.api_ok = True
        prices: dict[str, float] = {}
        signals = []
        for row in uni:
            sym = row["symbol"]
            prices[sym] = float(row["price"])
            try:
                b15 = self.api.klines(sym, "15m", 250)
                b1h = self.api.klines(sym, "1h", 120)
                sig = analyze(sym, b15, b1h)
                item = {**row, **sig.as_dict()}
                signals.append(item)
            except Exception as exc:
                self.last_error = f"{sym}: {exc}"
            time.sleep(0.04)
        self.book.mark(prices)
        if self.auto_trade:
            ready = [s for s in signals if s["side"] in {"LONG", "SHORT"}]
            ready.sort(key=lambda s: abs(float(s.get("change_pct") or 0)))
            for s in ready:
                self.book.open_trade(s)
        with self.lock:
            self.universe = uni
            self.signals = signals
            self.last_scan_at = int(time.time())
            if signals and self.selected not in {s["symbol"] for s in signals}:
                self.selected = signals[0]["symbol"]

    def chart(self, symbol: str) -> dict:
        bars = self.api.klines(symbol, "15m", 180)
        ov = chart_overlays(bars)
        sig = next((s for s in self.signals if s["symbol"] == symbol), None)
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        return {
            "symbol": symbol,
            "bars": bars,
            "overlays": ov,
            "signal": sig,
            "position": pos,
        }

    def state(self) -> dict:
        snap = self.book.snapshot()
        with self.lock:
            signals = list(self.signals)
            selected = self.selected
            last_scan = self.last_scan_at
            err = self.last_error
        longs = sum(1 for s in signals if s.get("side") == "LONG")
        shorts = sum(1 for s in signals if s.get("side") == "SHORT")
        return {
            "ok": True,
            "product": "Trend Bot",
            "mode": "PAPER",
            "live_orders": False,
            "strategy": "Supertrend + EMA pullback",
            "rr_target": 2.0,
            "risk_per_trade_pct": 0.5,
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
