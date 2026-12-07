"""In-process bot hub: controls, market, signals, trades, chart, activity + WS."""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Deque

from futures_ai_bot.dashboard.secrets_store import api_key_status, load_api_credentials
from futures_ai_bot.market_data.binance_futures_public import (
    BinanceFuturesPublicClient,
    parse_kline_rows,
)


@dataclass
class DashboardControls:
    trading_enabled: bool = False
    margin_per_trade_usdt: float = 3.0
    leverage: int = 10
    margin_type: str = "CROSSED"  # CROSSED | ISOLATED
    symbol: str = "BTCUSDT"
    mode: str = "live"  # paper | live (server arming still required)
    interval: str = "15m"
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    chart_source: str = "live"  # live public fapi | demo
    kill_switch: bool = False
    trigger_type: str = "MARK_PRICE"  # MARK_PRICE | LAST_PRICE

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BotHub:
    controls: DashboardControls = field(default_factory=DashboardControls)
    signals: Deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=100))
    activities: Deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=200))
    open_trades: list[dict[str, Any]] = field(default_factory=list)
    closed_trades: Deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=100))
    open_orders: list[dict[str, Any]] = field(default_factory=list)
    exchange_positions: list[dict[str, Any]] = field(default_factory=list)
    candles: list[dict[str, Any]] = field(default_factory=list)
    market: dict[str, Any] = field(default_factory=dict)
    account_summary: dict[str, Any] = field(default_factory=dict)
    analysis: dict[str, Any] = field(default_factory=dict)
    analysis_history: Deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=40))
    last_price: float = 50_000.0
    mark_price: float = 50_000.0
    subscribers: set[Any] = field(default_factory=set)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _tick_task: asyncio.Task | None = None
    _public: BinanceFuturesPublicClient = field(default_factory=BinanceFuturesPublicClient)
    _last_kline_fetch: float = 0.0
    _last_account_fetch: float = 0.0
    _last_analysis_fetch: float = 0.0
    _last_analysis_trade_ts: float = 0.0

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "state",
            "ts": time.time(),
            "controls": self.controls.as_dict(),
            "last_price": self.last_price,
            "mark_price": self.mark_price,
            "market": dict(self.market),
            "account": dict(self.account_summary),
            "analysis": dict(self.analysis),
            "analysis_history": list(self.analysis_history)[-20:],
            "api_keys": api_key_status().as_dict(),
            "signals": list(self.signals)[-30:],
            "activities": list(self.activities)[-50:],
            "open_trades": list(self.open_trades),
            "closed_trades": list(self.closed_trades)[-30:],
            "open_orders": list(self.open_orders)[-50:],
            "exchange_positions": list(self.exchange_positions),
            "chart": {
                "symbol": self.controls.symbol,
                "interval": self.controls.interval,
                "source": self.controls.chart_source,
                "candles": self.candles[-180:],
                "markers": self._markers(),
            },
            "safety": {
                "kill_switch": self.controls.kill_switch,
                "live_default_off": True,
                "withdrawals_must_stay_off": True,
                "honesty": "No profitability promise. Paper-first; live stays gated.",
            },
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
                    "reason": t.get("reason") or t.get("why"),
                    "structure": t.get("structure_type"),
                    "score": t.get("score"),
                    "label": f"ENTRY {t.get('side')} · {t.get('reason') or t.get('structure_type') or ''}",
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
                    "reason": t.get("reason"),
                    "label": f"EXIT {t.get('exit_reason')} · {t.get('reason') or ''}",
                }
            )
        # Structure event markers from latest analysis
        for ev in (self.analysis.get("events") or [])[-8:]:
            marks.append(
                {
                    "time": (ev.get("open_time") or 0) / 1000 if (ev.get("open_time") or 0) > 2e10 else ev.get("open_time"),
                    "price": ev.get("level"),
                    "side": "BUY" if ev.get("direction") == "bullish" else "SELL",
                    "kind": "structure",
                    "reason": f"{ev.get('event_type')} {ev.get('direction')} · {ev.get('note') or ''}",
                    "label": f"{ev.get('event_type')} {ev.get('direction')}",
                }
            )
        # Latest decision marker at current price
        if self.analysis.get("decision"):
            d = self.analysis["decision"]
            marks.append(
                {
                    "time": self.analysis.get("ts") or time.time(),
                    "price": self.last_price,
                    "side": d.get("side") or "BUY",
                    "kind": "signal" if d.get("ok") else "reject",
                    "reason": d.get("reason"),
                    "score": d.get("score"),
                    "label": (
                        f"SIGNAL {d.get('side')} score={d.get('score')} · {d.get('reason')}"
                        if d.get("ok")
                        else f"NO TRADE · {d.get('reason')}"
                    ),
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
            extra={k: v for k, v in signal.items() if k != "extra"},
        )

    async def update_controls(self, patch: dict[str, Any]) -> DashboardControls:
        async with self._lock:
            c = self.controls
            if "trading_enabled" in patch:
                if c.kill_switch and bool(patch["trading_enabled"]):
                    await self.log_activity("Start blocked — kill switch ON", level="warn")
                else:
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
            if "interval" in patch and patch["interval"] in {
                "1m",
                "3m",
                "5m",
                "15m",
                "30m",
                "1h",
                "4h",
                "1d",
            }:
                c.interval = str(patch["interval"])
                self._last_kline_fetch = 0.0
            if "stop_loss_pct" in patch:
                c.stop_loss_pct = max(0.1, min(20.0, float(patch["stop_loss_pct"])))
            if "take_profit_pct" in patch:
                c.take_profit_pct = max(0.1, min(50.0, float(patch["take_profit_pct"])))
            if "chart_source" in patch and patch["chart_source"] in {"live", "demo"}:
                c.chart_source = patch["chart_source"]
                self._last_kline_fetch = 0.0
            if "kill_switch" in patch:
                c.kill_switch = bool(patch["kill_switch"])
                if c.kill_switch:
                    c.trading_enabled = False
            if "trigger_type" in patch and str(patch["trigger_type"]).upper() in {
                "MARK_PRICE",
                "LAST_PRICE",
            }:
                c.trigger_type = str(patch["trigger_type"]).upper()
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
        self.mark_price = price

    async def ensure_demo_loop(self) -> None:
        if self._tick_task and not self._tick_task.done():
            return
        if not self.candles:
            self.seed_candles()
        self._tick_task = asyncio.create_task(self._loop())

    async def refresh_market(self) -> None:
        sym = self.controls.symbol
        try:
            ticker = await asyncio.to_thread(self._public.ticker_24hr, sym)
            prem = await asyncio.to_thread(self._public.premium_index, sym)
            if isinstance(ticker, dict):
                last = float(ticker.get("lastPrice") or self.last_price)
                self.last_price = last
                self.market = {
                    "symbol": sym,
                    "last": last,
                    "mark": float(prem.get("markPrice") or last) if isinstance(prem, dict) else last,
                    "index": float(prem.get("indexPrice") or last) if isinstance(prem, dict) else last,
                    "change_pct_24h": float(ticker.get("priceChangePercent") or 0),
                    "high_24h": float(ticker.get("highPrice") or 0),
                    "low_24h": float(ticker.get("lowPrice") or 0),
                    "volume_24h": float(ticker.get("volume") or 0),
                    "quote_volume_24h": float(ticker.get("quoteVolume") or 0),
                    "funding_rate": float(prem.get("lastFundingRate") or 0) if isinstance(prem, dict) else 0,
                    "next_funding_time": int(prem.get("nextFundingTime") or 0) if isinstance(prem, dict) else 0,
                }
                self.mark_price = float(self.market["mark"])
        except Exception as exc:  # noqa: BLE001
            await self.log_activity(f"market_refresh_error: {exc}", level="warn")

    async def refresh_klines(self) -> None:
        if self.controls.chart_source != "live":
            return
        try:
            rows = await asyncio.to_thread(
                self._public.klines,
                self.controls.symbol,
                self.controls.interval,
                limit=120,
            )
            parsed = parse_kline_rows(rows)
            candles = [
                {
                    "time": int(c["open_time"] // 1000),
                    "open": c["open"],
                    "high": c["high"],
                    "low": c["low"],
                    "close": c["close"],
                    "volume": c["volume"],
                }
                for c in parsed
            ]
            if candles:
                self.candles = candles
                self.last_price = float(candles[-1]["close"])
                self._last_kline_fetch = time.time()
        except Exception as exc:  # noqa: BLE001
            await self.log_activity(f"kline_refresh_error: {exc}", level="warn")

    async def refresh_analysis(self) -> None:
        """Live MTF structure + BOS/CHoCH/Regression triple gate (why trade / why not)."""
        from futures_ai_bot.analysis.decision import decide_trade
        from futures_ai_bot.analysis.regression import compute_regression_trend
        from futures_ai_bot.analysis.scoring import SoftContext
        from futures_ai_bot.config import load_settings
        from futures_ai_bot.structure.mtf import summarize_mtf_structure

        sym = self.controls.symbol
        settings = load_settings()
        try:
            dir_rows = await asyncio.to_thread(
                self._public.klines, sym, settings.direction_timeframe, limit=120
            )
            conf_rows = await asyncio.to_thread(
                self._public.klines, sym, settings.confirmation_timeframe, limit=120
            )
            direction = parse_kline_rows(dir_rows)
            confirmation = parse_kline_rows(conf_rows)
            if len(direction) < 20 or len(confirmation) < 20:
                self.analysis = {
                    "ts": time.time(),
                    "symbol": sym,
                    "status": "warming",
                    "why": "need_more_candles",
                }
                return
            mtf = summarize_mtf_structure(
                direction_candles=direction,
                confirmation_candles=confirmation,
                settings=settings,
            )
            # Regression Trend on confirmation TF (15m) — TradingView-style channel
            regression = compute_regression_trend(
                confirmation,
                lookback=int(settings.regression_lookback),
                upper_deviation=float(settings.regression_upper_deviation),
                lower_deviation=float(settings.regression_lower_deviation),
                min_pearson_abs=float(settings.regression_min_pearson_abs),
                extend_lines=True,
            )
            # Soft volume context from confirmation TF
            vols = [c["volume"] for c in confirmation[-21:-1] if c.get("volume")]
            avg = sum(vols) / len(vols) if vols else 0.0
            last_vol = float(confirmation[-1].get("volume") or 0.0)
            ratio = (last_vol / avg) if avg > 0 else 0.0
            soft = SoftContext(volume_ratio=ratio)
            decision = decide_trade(
                mtf,
                settings=settings,
                soft=soft,
                signal_age_sec=0.0,
                regression=regression,
            )
            last_ev = mtf.confirmation.last_event or mtf.direction.last_event
            events = []
            for snap in (mtf.direction, mtf.confirmation):
                for ev in snap.events[-4:]:
                    events.append(ev.as_dict())
            # Chart times for regression (seconds for lightweight-charts)
            reg_times: list[int] = []
            for c in confirmation[regression.start_index : regression.end_index + 1]:
                t = int(c.get("open_time") or 0)
                if t > 2_000_000_000_000:
                    t = t // 1000
                elif t > 2_000_000_000:
                    pass
                reg_times.append(t)
            if regression.extend_lines and reg_times:
                # Extend right by ~same window length in seconds (approx from last step)
                step = max(1, reg_times[-1] - reg_times[-2]) if len(reg_times) >= 2 else 900
                reg_times = [reg_times[0], reg_times[-1] + step * 8]
            why_place = None
            why_reject = None
            triple = decision.triple or {}
            if decision.ok:
                why_place = (
                    f"{decision.side} — BOS+CHoCH+Regression same way; "
                    f"15m/30m match ({mtf.reason}); score {decision.score:.1f}; "
                    f"r={regression.pearson_r:.2f}"
                )
            else:
                why_reject = (
                    f"No trade: {decision.reason}; rejects={list(decision.rejects)}; "
                    f"MTF {mtf.reason}; BOS={triple.get('bos_direction')} "
                    f"CHoCH={triple.get('choch_direction')} Reg={triple.get('regression_bias')}; "
                    f"score={decision.score:.1f}"
                )
            payload = {
                "ts": time.time(),
                "symbol": sym,
                "status": "ok",
                "bias": mtf.bias,
                "mtf_agreed": mtf.agreed,
                "mtf_reason": mtf.reason,
                "direction_tf": mtf.direction_timeframe,
                "confirmation_tf": mtf.confirmation_timeframe,
                "direction_character": mtf.direction.character,
                "confirmation_character": mtf.confirmation.character,
                "last_event": last_ev.as_dict() if last_ev else None,
                "events": events,
                "regression": regression.as_dict(),
                "regression_lines": regression.chart_lines(times=reg_times),
                "triple": triple,
                "decision": decision.as_dict(),
                "why_place": why_place,
                "why_reject": why_reject,
                "volume_ratio": round(ratio, 3),
                "mark": self.mark_price,
                "last": self.last_price,
            }
            self.analysis = payload
            self.analysis_history.append(
                {
                    "ts": payload["ts"],
                    "ok": decision.ok,
                    "side": decision.side,
                    "score": decision.score,
                    "reason": decision.reason,
                    "why": why_place or why_reject,
                }
            )
            self._last_analysis_fetch = time.time()
            await self.broadcast({"type": "analysis", "analysis": payload})
        except Exception as exc:  # noqa: BLE001
            self.analysis = {"ts": time.time(), "status": "error", "why": str(exc)[:180]}
            await self.log_activity(f"analysis_error: {exc}", level="warn")

    async def refresh_account_readonly(self) -> None:
        key, secret = load_api_credentials()
        if not key or not secret:
            self.account_summary = {"configured": False}
            self.exchange_positions = []
            self.open_orders = []
            return
        try:
            from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient

            client = BinanceFuturesSignedClient(api_key=key, api_secret=secret)
            ping = await asyncio.to_thread(client.ping_signed)
            positions = await asyncio.to_thread(client.position_risk, self.controls.symbol)
            orders = await asyncio.to_thread(client.open_orders, self.controls.symbol)
            algos = await asyncio.to_thread(client.open_algo_orders, self.controls.symbol)
            open_pos = []
            for p in positions:
                amt = float(p.get("positionAmt") or 0)
                if abs(amt) < 1e-12:
                    continue
                open_pos.append(
                    {
                        "symbol": p.get("symbol"),
                        "side": "BUY" if amt > 0 else "SELL",
                        "size": abs(amt),
                        "entry_price": float(p.get("entryPrice") or 0),
                        "mark_price": float(p.get("markPrice") or 0),
                        "unrealized_pnl": float(p.get("unRealizedProfit") or 0),
                        "leverage": p.get("leverage"),
                        "margin_type": p.get("marginType"),
                        "liquidation_price": float(p.get("liquidationPrice") or 0),
                    }
                )
            self.exchange_positions = open_pos
            self.open_orders = [
                {
                    "order_id": o.get("orderId"),
                    "symbol": o.get("symbol"),
                    "side": o.get("side"),
                    "type": o.get("type"),
                    "price": o.get("price"),
                    "orig_qty": o.get("origQty"),
                    "status": o.get("status"),
                }
                for o in orders
            ] + [
                {
                    "order_id": a.get("algoId") or a.get("clientAlgoId"),
                    "symbol": a.get("symbol"),
                    "side": a.get("side"),
                    "type": a.get("orderType") or a.get("type"),
                    "price": a.get("triggerPrice"),
                    "orig_qty": a.get("quantity"),
                    "status": a.get("algoStatus") or "ALGO",
                    "kind": "algo",
                }
                for a in algos
            ]
            self.account_summary = {
                "configured": True,
                "can_trade": ping.get("can_trade"),
                "can_withdraw": ping.get("can_withdraw"),
                "wallet_balance": ping.get("total_wallet_balance"),
                "available_balance": ping.get("available_balance"),
                "withdraw_warning": bool(ping.get("can_withdraw")),
            }
            self._last_account_fetch = time.time()
            if ping.get("can_withdraw"):
                await self.log_activity(
                    "WARNING: API key can withdraw — disable withdrawals on Binance",
                    level="warn",
                )
        except Exception as exc:  # noqa: BLE001
            self.account_summary = {"configured": True, "error": str(exc)[:160]}
            await self.log_activity(f"account_refresh_error: {exc}", level="warn")

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(1.0)
                now = time.time()
                if self.controls.chart_source == "live":
                    if now - self._last_kline_fetch > 12:
                        await self.refresh_klines()
                        await self.refresh_market()
                else:
                    # demo walk
                    shock = random.uniform(-0.0007, 0.0007)
                    self.last_price = max(1.0, self.last_price * (1.0 + shock))
                    self.mark_price = self.last_price
                    ts = int(time.time())
                    if self.candles and ts - int(self.candles[-1]["time"]) >= 60:
                        o = float(self.candles[-1]["close"])
                        c = self.last_price
                        self.candles.append(
                            {
                                "time": ts,
                                "open": o,
                                "high": max(o, c),
                                "low": min(o, c),
                                "close": c,
                                "volume": 1.0,
                            }
                        )
                        if len(self.candles) > 200:
                            self.candles = self.candles[-200:]
                    elif self.candles:
                        bar = dict(self.candles[-1])
                        bar["close"] = self.last_price
                        bar["high"] = max(float(bar["high"]), self.last_price)
                        bar["low"] = min(float(bar["low"]), self.last_price)
                        self.candles[-1] = bar
                    self.market = {
                        "symbol": self.controls.symbol,
                        "last": self.last_price,
                        "mark": self.mark_price,
                        "index": self.mark_price,
                        "change_pct_24h": 0,
                        "high_24h": 0,
                        "low_24h": 0,
                        "volume_24h": 0,
                        "quote_volume_24h": 0,
                        "funding_rate": 0,
                        "next_funding_time": 0,
                        "demo": True,
                    }

                if now - self._last_account_fetch > 20:
                    await self.refresh_account_readonly()
                if self.controls.chart_source == "live" and now - self._last_analysis_fetch > 15:
                    await self.refresh_analysis()

                await self.broadcast(
                    {
                        "type": "price",
                        "symbol": self.controls.symbol,
                        "price": self.last_price,
                        "mark_price": self.mark_price,
                        "market": self.market,
                        "analysis": self.analysis,
                        "ts": time.time(),
                        "chart": {
                            "candles": self.candles[-180:],
                            "markers": self._markers(),
                            "interval": self.controls.interval,
                            "source": self.controls.chart_source,
                        },
                        "account": self.account_summary,
                        "exchange_positions": self.exchange_positions,
                        "open_orders": self.open_orders,
                    }
                )

                # Manage paper open trades vs SL/TP using mark or last
                ref = self.mark_price if self.controls.trigger_type == "MARK_PRICE" else self.last_price
                still_open: list[dict[str, Any]] = []
                for t in self.open_trades:
                    side = t.get("side")
                    sl = float(t.get("sl") or 0)
                    tp = float(t.get("tp") or 0)
                    hit = None
                    if side == "BUY":
                        if sl and ref <= sl:
                            hit = "sl"
                        elif tp and ref >= tp:
                            hit = "tp"
                    else:
                        if sl and ref >= sl:
                            hit = "sl"
                        elif tp and ref <= tp:
                            hit = "tp"
                    if hit:
                        closed = dict(t)
                        closed["exit_price"] = ref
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

                # Analysis-driven entries when Start is on (paper or live)
                if (
                    self.controls.trading_enabled
                    and not self.controls.kill_switch
                    and self.controls.mode in {"paper", "live"}
                    and len(self.open_trades) < 3
                    and len(self.exchange_positions) < 3
                    and self.analysis.get("decision", {}).get("ok")
                    and now - self._last_analysis_trade_ts > 90
                ):
                    d = self.analysis["decision"]
                    side = str(d.get("side") or "").upper()
                    score = float(d.get("score") or 0)
                    if side in {"BUY", "SELL"} and score >= 80:
                        structure = (
                            (self.analysis.get("last_event") or {}).get("event_type")
                            or self.analysis.get("bias")
                            or "structure"
                        )
                        why = self.analysis.get("why_place") or d.get("reason")
                        sig = {
                            "symbol": self.controls.symbol,
                            "side": side,
                            "score": score,
                            "reason": d.get("reason"),
                            "why": why,
                            "structure": structure,
                            "tf": f"{self.analysis.get('direction_tf')}+{self.analysis.get('confirmation_tf')}",
                            "breakdown": d.get("breakdown") or {},
                            "when": time.strftime("%Y-%m-%d %H:%M:%S"),
                        }
                        await self.push_signal(sig)
                        if self.controls.mode == "live":
                            await self.place_live_trade(
                                side=side,
                                score=score,
                                structure=str(structure),
                                reason=str(d.get("reason") or "structure_score_ok"),
                                why=str(why or ""),
                            )
                        else:
                            await self.place_paper_trade(
                                side=side,
                                score=score,
                                structure=str(structure),
                                reason=str(d.get("reason") or "structure_score_ok"),
                                why=str(why or ""),
                            )
                        self._last_analysis_trade_ts = now
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                await self.log_activity(f"loop_error: {exc}", level="error")

    def _rounded_qty(self, symbol: str, mark: float, settings: Any) -> float:
        import math

        info = self._public.exchange_info()
        row = next((s for s in info.get("symbols", []) if s.get("symbol") == symbol), None)
        step = 0.001
        min_qty = 0.001
        min_notional = 5.0
        if row:
            for f in row.get("filters", []):
                ft = f.get("filterType")
                if ft == "LOT_SIZE":
                    step = float(f.get("stepSize") or step)
                    min_qty = float(f.get("minQty") or min_qty)
                if ft in {"MIN_NOTIONAL", "NOTIONAL"}:
                    min_notional = float(f.get("notional") or f.get("minNotional") or min_notional)
        notional = max(float(settings.notional_usdt()), float(min_notional))
        raw = notional / float(mark)
        if step <= 0 or mark <= 0:
            return 0.0
        # Round UP to exchange step so we clear MIN_NOTIONAL after floor truncation
        qty = math.ceil(raw / step - 1e-12) * step
        if qty + 1e-12 < min_qty:
            qty = float(min_qty)
        guard = 0
        while qty * mark + 1e-9 < min_notional and guard < 20:
            qty = round(qty + step, 10)
            guard += 1
        avail = float(self.account_summary.get("available_balance") or 0)
        lev = max(int(self.controls.leverage), 1)
        # Only enforce wallet cap when we know balance; required margin ≈ notional/lev
        if avail > 0 and (qty * mark) / lev > avail + 1e-9:
            return 0.0
        return float(f"{qty:.10f}".rstrip("0").rstrip(".") or 0)

    async def place_live_trade(
        self,
        *,
        side: str,
        score: float,
        structure: str = "unknown",
        reason: str = "structure_score_ok",
        why: str = "",
    ) -> dict[str, Any]:
        """Arming-gated live entry with algo SL/TP via LiveBroker."""
        if self.controls.kill_switch:
            raise PermissionError("kill_switch_on")
        from futures_ai_bot.config import load_settings
        from futures_ai_bot.execution.live import LiveBroker
        from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
        from futures_ai_bot.risk.state import AccountRiskState

        settings = load_settings()
        if not settings.live_armed():
            await self.log_activity("Live trade blocked — server not live-armed", level="warn")
            return {"ok": False, "reason": "live_not_armed"}

        key, secret = load_api_credentials()
        if not key or not secret:
            await self.log_activity("Live trade blocked — API keys missing", level="error")
            return {"ok": False, "reason": "missing_credentials"}

        # Sync risk state from last account snapshot
        bal = float(self.account_summary.get("available_balance") or self.account_summary.get("wallet_balance") or 0)
        if bal <= 0:
            await self.refresh_account_readonly()
            bal = float(self.account_summary.get("available_balance") or self.account_summary.get("wallet_balance") or 0)
        state = AccountRiskState(
            wallet_balance_usdt=bal,
            available_balance_usdt=bal,
            equity_usdt=bal,
            peak_equity_usdt=max(bal, 1.0),
            open_positions=len(self.exchange_positions),
        )
        # Apply dashboard sizing overrides into env-backed settings via replace
        from dataclasses import replace

        settings = replace(
            settings,
            margin_per_trade_usdt=float(self.controls.margin_per_trade_usdt),
            default_leverage=int(self.controls.leverage),
            margin_type=self.controls.margin_type,
            stop_loss_pct=float(self.controls.stop_loss_pct),
            take_profit_pct=float(self.controls.take_profit_pct),
            max_position_notional_usdt=max(
                float(settings.max_position_notional_usdt),
                float(self.controls.margin_per_trade_usdt) * float(self.controls.leverage),
            ),
        )
        client = BinanceFuturesSignedClient(api_key=key, api_secret=secret)
        broker = LiveBroker(settings=settings, client=client, state=state)
        mark = float(self.mark_price or self.last_price)
        # Round qty to exchange LOT_SIZE / MIN_NOTIONAL
        qty = await asyncio.to_thread(self._rounded_qty, self.controls.symbol, mark, settings)
        if qty <= 0:
            await self.log_activity(
                f"LIVE entry blocked — qty below exchange filters for {self.controls.symbol} "
                f"(need ~min notional; try higher margin or lower-priced symbol)",
                level="error",
            )
            return {"ok": False, "reason": "qty_below_exchange_filters"}
        result = await asyncio.to_thread(
            lambda: broker.open_entry(
                symbol=self.controls.symbol,
                side=side,
                mark_price=mark,
                quantity=qty,
                structure_type=structure,
                score=score,
            )
        )
        if not result.get("ok"):
            await self.log_activity(
                f"LIVE entry failed: {result.get('reason')} {result.get('rejects')}",
                level="error",
                extra={k: v for k, v in result.items() if k not in {"entry", "sl", "tp", "open_algo_orders"}},
            )
            return result

        qty = float(result.get("quantity") or 0)
        sl_pct = float(self.controls.stop_loss_pct)
        tp_pct = float(self.controls.take_profit_pct)
        if side == "BUY":
            sl = mark * (1 - sl_pct / 100)
            tp = mark * (1 + tp_pct / 100)
        else:
            sl = mark * (1 + sl_pct / 100)
            tp = mark * (1 - tp_pct / 100)
        why_text = why or f"LIVE {side} · {reason} · {structure}"
        lev = int(self.controls.leverage)
        requested_margin = float(self.controls.margin_per_trade_usdt)
        requested_notional = requested_margin * float(lev)
        actual_notional = float(qty) * float(mark)
        actual_margin = actual_notional / float(lev) if lev else actual_notional
        trade = {
            "position_id": f"live-{result.get('entry', {}).get('orderId') or uuid.uuid4().hex[:8]}",
            "symbol": self.controls.symbol,
            "side": side,
            "entry_price": mark,
            "quantity": qty,
            "margin_usdt": round(actual_margin, 4),
            "requested_margin_usdt": requested_margin,
            "leverage": lev,
            "margin_type": self.controls.margin_type,
            "notional_usdt": round(actual_notional, 4),
            "requested_notional_usdt": round(requested_notional, 4),
            "size_bumped": actual_notional > requested_notional * 1.01,
            "sl": sl,
            "tp": tp,
            "score": score,
            "structure_type": structure,
            "reason": reason,
            "why": why_text,
            "opened_at": time.time(),
            "mode": "live",
            "when": time.strftime("%Y-%m-%d %H:%M:%S"),
            "live_result": {
                "reason": result.get("reason"),
                "reconcile": result.get("reconcile"),
            },
        }
        self.open_trades.append(trade)
        await self.broadcast({"type": "trade", "event": "opened", "trade": trade})
        bump_note = (
            f" (size raised ${requested_notional:.2f}→${actual_notional:.2f} for exchange min)"
            if trade.get("size_bumped")
            else ""
        )
        await self.log_activity(
            f"LIVE trade placed {side} {trade['symbol']} qty={qty} "
            f"size=${actual_notional:.2f} margin≈${actual_margin:.2f} @ {mark:.4f} "
            f"SL={sl:.4f} TP={tp:.4f}{bump_note} WHY: {why_text}",
            level="trade",
            extra=trade,
        )
        await self.refresh_account_readonly()
        return {"ok": True, "trade": trade, "broker": result}

    async def place_paper_trade(
        self,
        *,
        side: str,
        score: float,
        structure: str = "unknown",
        reason: str = "manual_or_signal",
        why: str = "",
    ) -> dict[str, Any]:
        if self.controls.kill_switch:
            raise PermissionError("kill_switch_on")
        px = float(self.last_price)
        lev = int(self.controls.leverage)
        margin = float(self.controls.margin_per_trade_usdt)
        notional = margin * lev
        qty = notional / px if px > 0 else 0.0
        sl_pct = float(self.controls.stop_loss_pct)
        tp_pct = float(self.controls.take_profit_pct)
        if side == "BUY":
            sl = px * (1 - sl_pct / 100)
            tp = px * (1 + tp_pct / 100)
        else:
            sl = px * (1 + sl_pct / 100)
            tp = px * (1 - tp_pct / 100)
        why_text = why or f"{side} @ score {score} · {reason} · {structure}"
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
            "reason": reason,
            "why": why_text,
            "opened_at": time.time(),
            "mode": self.controls.mode,
            "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.open_trades.append(trade)
        await self.broadcast(
            {"type": "trade", "event": "opened", "trade": trade, "chart_markers": self._markers()}
        )
        await self.log_activity(
            f"Trade placed {side} {trade['symbol']} @ {px:.4f} SL={sl:.4f} TP={tp:.4f} "
            f"WHY: {why_text}",
            level="trade",
            extra=trade,
        )
        return trade


HUB = BotHub()
