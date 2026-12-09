"""Runtime hub — schedules selective scans; paper only."""

from __future__ import annotations

import threading
import time
from typing import Any

from ai_futures_pro.analysis.candle_engine import analyze_symbol
from ai_futures_pro.config.settings import Settings
from ai_futures_pro.engine.paper_broker import PaperBroker
from ai_futures_pro.engine.position_plan import build_scaled_plan
from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.scanner.selective import SelectiveScanner


class Hub:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = BinancePublicClient(settings.futures_rest)
        self.broker = PaperBroker(
            capital=settings.initial_capital_usdt,
            trading_enabled=settings.trading_enabled,
            paper_mode=settings.paper_mode,
        )
        self.watchlist: list[dict[str, Any]] = []
        self.last_scan: dict[str, Any] = {}
        self.selected: str | None = None
        self.detail: dict[str, Any] | None = None
        self.klines: list[list[Any]] = []
        self.error: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="afp-scan", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.client.close()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh_scan()
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self.error = f"{type(exc).__name__}: {exc}"
            self._stop.wait(45)

    def refresh_scan(self) -> None:
        scanner = SelectiveScanner(
            self.client,
            universe_size=self.settings.scan_universe_size,
            watchlist_size=self.settings.watchlist_size,
            min_quote=self.settings.min_quote_volume_usdt,
            min_confirmations=self.settings.min_confirmations,
        )
        result = scanner.run()
        with self._lock:
            self.watchlist = result.watchlist
            self.last_scan = {
                "ts": time.time(),
                "universe_size": result.universe_size,
                "scanned": result.scanned,
                "actionable": sum(
                    1 for w in result.watchlist if w.get("decision") in {"LONG", "SHORT"}
                ),
            }
            self.error = None
            if not self.selected and result.watchlist:
                self.selected = result.watchlist[0]["symbol"]
            if self.selected:
                self._load_detail_locked(self.selected)

    def _load_detail_locked(self, symbol: str) -> None:
        kl = self.client.klines(symbol, "15m", 120)
        self.klines = kl
        rep = analyze_symbol(
            symbol,
            kl,
            min_confirmations=self.settings.min_confirmations,
        )
        atr = float((rep.volatility or {}).get("atr") or rep.last_close * 0.01)
        plan = None
        if rep.decision in {"LONG", "SHORT"}:
            plan = build_scaled_plan(rep.decision, rep.last_close, atr).to_dict()
        self.detail = {
            "report": rep.to_dict(),
            "plan": plan,
            "engine": "ai_futures_pro.deep_candle_v1",
            "legacy": False,
        }

    def select(self, symbol: str) -> None:
        with self._lock:
            self.selected = symbol
            self._load_detail_locked(symbol)

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "product": "AI Expert Futures Trading System",
                "version": "0.1.2",
                "architecture": "clean",
                "db_namespace": self.settings.db_namespace,
                "app_root": str(self.settings.app_root),
                "data_dir": str(self.settings.data_dir),
                "legacy_bot": False,
                "paper_mode": self.settings.paper_mode,
                "trading_enabled": self.settings.trading_enabled,
                "live_armed": self.settings.live_armed,
                "capital": self.settings.initial_capital_usdt,
                "watchlist": list(self.watchlist),
                "last_scan": dict(self.last_scan),
                "selected": self.selected,
                "detail": self.detail,
                "klines": self.klines[-80:],
                "broker": self.broker.snapshot(),
                "error": self.error,
            }

    def paper_place_selected(self) -> dict[str, Any]:
        with self._lock:
            if not self.detail or not self.detail.get("plan"):
                return {"ok": False, "error": "no_trade_ready_plan"}
            rep = self.detail["report"]
            plan = self.detail["plan"]
            if not rep.get("decision") in {"LONG", "SHORT"}:
                return {"ok": False, "error": "wait_only"}
            return self.broker.open_paper(
                symbol=rep["symbol"],
                side=rep["decision"],
                entry=float(rep["last_close"]),
                stop=float(plan["stop_loss"]),
                tps=list(plan["take_profits"]),
            )
