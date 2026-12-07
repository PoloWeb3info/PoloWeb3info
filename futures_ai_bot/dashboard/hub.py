"""In-process bot hub: controls, signals, trades, chart, activity + WS fanout."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Deque


@dataclass
class DashboardControls:
    trading_enabled: bool = False
    margin_per_trade_usdt: float = 3.0
    leverage: int = 10
    margin_type: str = "CROSSED"  # CROSSED | ISOLATED
    symbol: str = "BTCUSDT"
    mode: str = "paper"  # paper | live(blocked unless armed)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BotHub:
    controls: DashboardControls = field(default_factory=DashboardControls)
    signals: Deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=100))
    activities: Deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=200))
    open_trades: list[dict[str, Any]] = field(default_factory=list)
    closed_trades: Deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=100))
    candles: list[dict[str, Any]] = field(default_factory=list)
    last_price: float = 50_000.0
    subscribers: set[Any] = field(default_factory=set)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _tick_task: asyncio.Task | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "state",
            "ts": time.time(),
            "controls": self.controls.as_dict(),
            "last_price": self.last_price,
            "signals": list(self.signals)[-30:],
            "activities": list(self.activities)[-50:],
            "open_trades": list(self.open_trades),
            "closed_trades": list(self.closed_trades)[-30:],
            "chart": {
                "symbol": self.controls.symbol,
                "candles": self.candles[-120:],
                "markers": self._markers(),
            },
            "honesty": "No profitability promise. Paper-first; live stays gated.",
        }

    def _markers(self) -> list[dict[str, Any]]:
        marks: list[dict[str, Any]] = []
        for t in self.open_trades:
            marks.append(
                {
                    "time": t.get("opened_at"),
                    "price": t.get("entry_price"),
                    "side": t.get("side"),
                    "kind": "entry",
                    "sl": t.get("sl"),
                    "tp": t.get("tp"),
                    "position_id": t.get("position_id"),
                }
            )
        for t in list(self.closed_trades)[-20:]:
            marks.append(
                {
                    "time": t.get("closed_at"),
                    "price": t.get("exit_price"),
                    "side": t.get("side"),
                    "kind": "exit",
                    "exit_reason": t.get("exit_reason"),
                    "position_id": t.get("position_id"),
                }
            )
        return marks

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead: list[Any] = []
        for ws in list(self.subscribers):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.subscribers.discard(ws)

    async def log_activity(self, text: str, *, level: str = "info", extra: dict | None = None) -> None:
        item = {
            "id": uuid.uuid4().hex[:10],
            "ts": time.time(),
            "level": level,
            "text": text,
            "extra": extra or {},
        }
        self.activities.append(item)
        await self.broadcast({"type": "activity", "activity": item})

    async def push_signal(self, signal: dict[str, Any]) -> None:
        signal = dict(signal)
        signal.setdefault("id", uuid.uuid4().hex[:10])
        signal.setdefault("ts", time.time())
        self.signals.append(signal)
        await self.broadcast({"type": "signal", "signal": signal})
        await self.log_activity(
            f"Signal {signal.get('side')} {signal.get('symbol')} score={signal.get('score')} @ {signal.get('reason')}",
            extra=signal,
        )

    async def update_controls(self, patch: dict[str, Any]) -> DashboardControls:
        async with self._lock:
            c = self.controls
            if "trading_enabled" in patch:
                c.trading_enabled = bool(patch["trading_enabled"])
            if "margin_per_trade_usdt" in patch:
                c.margin_per_trade_usdt = max(0.5, float(patch["margin_per_trade_usdt"]))
            if "leverage" in patch:
                c.leverage = max(1, min(20, int(patch["leverage"])))
            if "margin_type" in patch:
                mt = str(patch["margin_type"]).upper()
                if mt in {"CROSSED", "CROSS"}:
                    c.margin_type = "CROSSED"
                elif mt == "ISOLATED":
                    c.margin_type = "ISOLATED"
            if "symbol" in patch and patch["symbol"]:
                c.symbol = str(patch["symbol"]).replace("/", "").upper()
            if "mode" in patch and patch["mode"] in {"paper", "live"}:
                c.mode = patch["mode"]
        await self.log_activity(f"Controls updated: {self.controls.as_dict()}")
        await self.broadcast({"type": "controls", "controls": self.controls.as_dict()})
        return self.controls

    def seed_candles(self, *, n: int = 80, start_price: float | None = None) -> None:
        price = float(start_price or self.last_price)
        now = int(time.time())
        step = 60
        candles: list[dict[str, Any]] = []
        for i in range(n):
            t = now - (n - i) * step
            o = price
            drift = ((i % 7) - 3) * 0.0008 * price
            c = max(1.0, o + drift)
            h = max(o, c) * 1.001
            l = min(o, c) * 0.999
            candles.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": 1.0})
            price = c
        self.candles = candles
        self.last_price = price

    async def ensure_demo_loop(self) -> None:
        if self._tick_task and not self._tick_task.done():
            return
        if not self.candles:
            self.seed_candles()
        self._tick_task = asyncio.create_task(self._demo_loop())

    async def _demo_loop(self) -> None:
        """Realtime paper demo movement + optional auto signal/trade when Start is on."""
        import math
        import random

        while True:
            try:
                await asyncio.sleep(1.0)
                # Price walk
                shock = random.uniform(-0.0007, 0.0007)
                self.last_price = max(1.0, self.last_price * (1.0 + shock))
                now = int(time.time())
                if self.candles and now - int(self.candles[-1]["time"]) >= 60:
                    o = float(self.candles[-1]["close"])
                    c = self.last_price
                    self.candles.append(
                        {
                            "time": now,
                            "open": o,
                            "high": max(o, c),
                            "low": min(o, c),
                            "close": c,
                            "volume": 1.0,
                        }
                    )
                    if len(self.candles) > 200:
                        self.candles = self.candles[-200:]
                else:
                    # update forming candle
                    if self.candles:
                        bar = dict(self.candles[-1])
                        bar["close"] = self.last_price
                        bar["high"] = max(float(bar["high"]), self.last_price)
                        bar["low"] = min(float(bar["low"]), self.last_price)
                        self.candles[-1] = bar

                await self.broadcast(
                    {
                        "type": "price",
                        "symbol": self.controls.symbol,
                        "price": self.last_price,
                        "ts": time.time(),
                        "chart": {
                            "candles": self.candles[-120:],
                            "markers": self._markers(),
                        },
                    }
                )

                # Manage open trades vs SL/TP
                still_open: list[dict[str, Any]] = []
                for t in self.open_trades:
                    side = t.get("side")
                    sl = float(t.get("sl") or 0)
                    tp = float(t.get("tp") or 0)
                    hit = None
                    if side == "BUY":
                        if sl and self.last_price <= sl:
                            hit = "sl"
                        elif tp and self.last_price >= tp:
                            hit = "tp"
                    else:
                        if sl and self.last_price >= sl:
                            hit = "sl"
                        elif tp and self.last_price <= tp:
                            hit = "tp"
                    if hit:
                        closed = dict(t)
                        closed["exit_price"] = self.last_price
                        closed["exit_reason"] = hit
                        closed["closed_at"] = time.time()
                        self.closed_trades.append(closed)
                        await self.broadcast({"type": "trade", "event": "closed", "trade": closed})
                        await self.log_activity(
                            f"Trade closed {closed.get('side')} {closed.get('symbol')} via {hit}",
                            level="trade",
                            extra=closed,
                        )
                    else:
                        still_open.append(t)
                self.open_trades = still_open

                # When Start Trade is on, occasionally emit a demo signal and place paper trade
                if self.controls.trading_enabled and len(self.open_trades) < 3:
                    if random.random() < 0.08:
                        side = "BUY" if math.sin(time.time() / 17) > 0 else "SELL"
                        score = round(80 + random.random() * 15, 1)
                        sig = {
                            "symbol": self.controls.symbol,
                            "side": side,
                            "score": score,
                            "reason": "structure_score_ok",
                            "structure": "bos_cont" if side == "BUY" else "choch_shift",
                            "tf": "15m",
                            "when": time.strftime("%Y-%m-%d %H:%M:%S"),
                        }
                        await self.push_signal(sig)
                        if score >= 80:
                            await self.place_paper_trade(side=side, score=score, structure=sig["structure"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                await self.log_activity(f"demo_loop_error: {exc}", level="error")

    async def place_paper_trade(
        self,
        *,
        side: str,
        score: float,
        structure: str = "unknown",
    ) -> dict[str, Any]:
        px = float(self.last_price)
        lev = int(self.controls.leverage)
        margin = float(self.controls.margin_per_trade_usdt)
        notional = margin * lev
        qty = notional / px if px > 0 else 0.0
        sl_pct = 1.0
        tp_pct = 1.5
        if side == "BUY":
            sl = px * (1 - sl_pct / 100)
            tp = px * (1 + tp_pct / 100)
        else:
            sl = px * (1 + sl_pct / 100)
            tp = px * (1 - tp_pct / 100)
        trade = {
            "position_id": f"pos-{uuid.uuid4().hex[:8]}",
            "symbol": self.controls.symbol,
            "side": side,
            "entry_price": px,
            "quantity": qty,
            "margin_usdt": margin,
            "leverage": lev,
            "margin_type": self.controls.margin_type,
            "notional_usdt": notional,
            "sl": sl,
            "tp": tp,
            "score": score,
            "structure_type": structure,
            "opened_at": time.time(),
            "mode": self.controls.mode,
            "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.open_trades.append(trade)
        await self.broadcast({"type": "trade", "event": "opened", "trade": trade, "chart_markers": self._markers()})
        await self.log_activity(
            f"Trade placed {side} {trade['symbol']} @ {px:.2f} SL={sl:.2f} TP={tp:.2f} "
            f"({self.controls.margin_type} {lev}x ${margin})",
            level="trade",
            extra=trade,
        )
        return trade


HUB = BotHub()
