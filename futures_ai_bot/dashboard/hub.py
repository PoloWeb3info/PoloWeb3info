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


# Fallback if Binance top-N fetch fails (seed majors only)
DEFAULT_WATCHLIST = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "DOTUSDT",
)


@dataclass
class DashboardControls:
    trading_enabled: bool = True  # always auto — signal-driven only
    margin_per_trade_usdt: float = 5.0
    leverage: int = 5
    margin_type: str = "CROSSED"  # CROSSED | ISOLATED
    symbol: str = "BTCUSDT"  # chart focus symbol
    watchlist: list[str] = field(default_factory=lambda: list(DEFAULT_WATCHLIST))
    mode: str = "public_lead"  # paper | live | public_lead (arming still required)
    interval: str = "4h"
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
    analyses: dict[str, dict[str, Any]] = field(default_factory=dict)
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
    _last_trade_ts_by_symbol: dict[str, float] = field(default_factory=dict)
    # 4h Reg arm per symbol (wait for 30m Stoch + anti-chase; no time limit)
    _armed_signals: dict[str, Any] = field(default_factory=dict)
    # Durable place ledger: symbol -> signal_id -> placed_at (hard one-place by default)
    _consumed_signals: dict[str, dict[str, float]] = field(default_factory=dict)
    _consumed_loaded: bool = False
    _last_watchlist_refresh: float = 0.0

    def ensure_consumed_loaded(self) -> None:
        """Load durable consumed ledger once (merge with any in-memory)."""
        if self._consumed_loaded:
            return
        from futures_ai_bot.analysis.consumed_signals import load_consumed_map, merge_consumed

        disk = load_consumed_map()
        self._consumed_signals = merge_consumed(self._consumed_signals, disk)
        self._consumed_loaded = True

    def persist_consumed_signals(self) -> None:
        from futures_ai_bot.analysis.consumed_signals import save_consumed_map

        try:
            save_consumed_map(self._consumed_signals)
        except OSError:
            pass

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
            "analyses": dict(self.analyses),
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
                "auto_pairs": list(self.controls.watchlist),
                "honesty": "No profitability promise. Auto signal-only on watchlist.",
            },
        }

    def _markers(self, symbol: str | None = None) -> list[dict[str, Any]]:
        """Chart markers for one pair only (avoids other-pair prices blanking the chart)."""
        sym = str(symbol or self.controls.symbol or "").upper()
        analysis = self.analyses.get(sym) or (
            self.analysis if str(self.analysis.get("symbol") or "").upper() == sym else {}
        )
        marks: list[dict[str, Any]] = []

        def _same(row: dict[str, Any]) -> bool:
            return str(row.get("symbol") or "").upper() == sym

        for t in self.open_trades:
            if not _same(t):
                continue
            if not t.get("entry_price"):
                continue
            marks.append(
                {
                    "time": t.get("opened_at"),
                    "price": t.get("entry_price"),
                    "side": t.get("side"),
                    "kind": "entry",
                    "symbol": sym,
                    "sl": t.get("sl"),
                    "tp": t.get("tp"),
                    "position_id": t.get("position_id"),
                    "reason": t.get("reason") or t.get("why"),
                    "structure": t.get("structure_type"),
                    "score": t.get("score"),
                    "label": f"ENTRY {t.get('side')} · {t.get('reason') or t.get('structure_type') or ''}",
                }
            )
        # Closed / canceled / flip exits on this pair
        for t in list(self.closed_trades)[-40:]:
            if not _same(t):
                continue
            px = t.get("exit_price") or t.get("entry_price")
            if not px:
                continue
            marks.append(
                {
                    "time": t.get("closed_at") or t.get("opened_at"),
                    "price": px,
                    "side": t.get("side"),
                    "kind": "exit",
                    "symbol": sym,
                    "exit_reason": t.get("exit_reason"),
                    "position_id": t.get("position_id"),
                    "reason": t.get("reason"),
                    "label": f"EXIT {t.get('exit_reason') or 'closed'} · {t.get('side') or ''}",
                }
            )
        # BOS/CHoCH markers removed — Regression-only signal path
        if analysis.get("decision"):
            d = analysis["decision"]
            marks.append(
                {
                    "time": analysis.get("ts") or time.time(),
                    "price": analysis.get("mark") or analysis.get("last") or self.last_price,
                    "side": d.get("side") or "BUY",
                    "kind": "signal" if d.get("ok") else "reject",
                    "symbol": sym,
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
                new_sym = str(patch["symbol"]).replace("/", "").upper()
                if new_sym != c.symbol:
                    # Drop prior-pair candles immediately so chart never keeps
                    # old OHLC under the new symbol (same 4h timestamps).
                    c.symbol = new_sym
                    self.candles = []
                    self._last_kline_fetch = 0.0
                else:
                    c.symbol = new_sym
            if "watchlist" in patch and isinstance(patch["watchlist"], (list, tuple)):
                cleaned = []
                for s in patch["watchlist"]:
                    sym = str(s or "").replace("/", "").upper()
                    if sym and sym not in cleaned:
                        cleaned.append(sym)
                if cleaned:
                    c.watchlist = cleaned
            if "mode" in patch and patch["mode"] in {"paper", "live", "public_lead"}:
                # All real trading is Public Lead (legacy "live" maps here).
                c.mode = "paper" if patch["mode"] == "paper" else "public_lead"
            if "interval" in patch and patch["interval"] in {
                "1m",
                "3m",
                "5m",
                "15m",
                "30m",
                "1h",
                "2h",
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

    async def analyze_symbol(self, sym: str) -> dict[str, Any]:
        """4h Reg arm + 30m Stoch (+ cool-down). 1h Reg is chart display-only."""
        from futures_ai_bot.analysis.decision import decide_trade
        from futures_ai_bot.analysis.regression import compute_regression_trend
        from futures_ai_bot.analysis.scoring import SoftContext
        from futures_ai_bot.analysis.signal_arm import sync_armed_signal
        from futures_ai_bot.analysis.stochastic import (
            compute_stochastic_series,
            summarize_stochastic,
        )
        from futures_ai_bot.config import load_settings

        settings = load_settings()
        tf_reg = settings.regression_timeframe or settings.htf_4h_timeframe or "4h"
        tf_reg_confirm = settings.regression_confirm_timeframe or "1h"
        tf_stoch = settings.stochastic_timeframe or "30m"
        confirm_window = float(settings.regression_confirm_window_sec)
        confirm_step = {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "30m": 1_800,
            "1h": 3_600,
            "2h": 7_200,
            "4h": 14_400,
        }.get(tf_reg_confirm, 3_600)
        rows_4h, rows_confirm, rows_stoch = await asyncio.gather(
            asyncio.to_thread(self._public.klines, sym, tf_reg, limit=120),
            asyncio.to_thread(self._public.klines, sym, tf_reg_confirm, limit=120),
            asyncio.to_thread(self._public.klines, sym, tf_stoch, limit=120),
        )
        candles_4h = parse_kline_rows(rows_4h)
        candles_confirm = parse_kline_rows(rows_confirm)
        candles_stoch = parse_kline_rows(rows_stoch)
        if len(candles_4h) < 20 or len(candles_confirm) < 20:
            return {"ts": time.time(), "symbol": sym, "status": "warming", "why": "need_more_candles"}

        reg_kwargs = dict(
            lookback=int(settings.regression_lookback),
            upper_deviation=float(settings.regression_upper_deviation),
            lower_deviation=float(settings.regression_lower_deviation),
            min_pearson_abs=float(settings.regression_min_pearson_abs),
            extend_lines=True,
        )
        regression = compute_regression_trend(candles_4h, **reg_kwargs)
        regression_confirm = compute_regression_trend(candles_confirm, **reg_kwargs)
        stoch = summarize_stochastic(
            candles_stoch,
            timeframe=tf_stoch,
            k_length=int(settings.stoch_k_length),
            k_smooth=int(settings.stoch_k_smooth),
            d_smooth=int(settings.stoch_d_smooth),
            wait_for_close=True,
        )
        # Chart overlay series = same closed-bar 30m Stoch as the signal path
        stoch_closed = candles_stoch[:-1] if len(candles_stoch) > 1 else list(candles_stoch)
        k_series, d_series = compute_stochastic_series(
            stoch_closed,
            k_length=int(settings.stoch_k_length),
            k_smooth=int(settings.stoch_k_smooth),
            d_smooth=int(settings.stoch_d_smooth),
        )
        stoch_lines: dict[str, list[dict[str, float | int]]] = {"k": [], "d": []}
        for i, c in enumerate(stoch_closed):
            t = int(c.get("open_time") or 0)
            if t > 10_000_000_000:
                t = t // 1000
            if t <= 0:
                continue
            if k_series[i] is not None:
                stoch_lines["k"].append({"time": t, "value": float(k_series[i])})  # type: ignore[arg-type]
            if d_series[i] is not None:
                stoch_lines["d"].append({"time": t, "value": float(d_series[i])})  # type: ignore[arg-type]

        vols = [c["volume"] for c in candles_4h[-21:-1] if c.get("volume")]
        avg = sum(vols) / len(vols) if vols else 0.0
        last_vol = float(candles_4h[-1].get("volume") or 0.0)
        ratio = (last_vol / avg) if avg > 0 else 0.0
        # RSI for scoring soft context from confirm-TF closes (anti-chase uses same series)
        from futures_ai_bot.analysis.cool_down import compute_rsi

        closes_c = [
            float(c.get("close") or 0.0)
            for c in candles_confirm[:-1]
            if float(c.get("close") or 0.0) > 0
        ]
        rsi_val = compute_rsi(closes_c, int(settings.anti_chase_rsi_length))
        soft = SoftContext(volume_ratio=ratio, rsi=rsi_val)

        now_ts = time.time()
        self.ensure_consumed_loaded()
        from futures_ai_bot.analysis.consumed_signals import (
            block_remaining_sec,
            hard_blocked_ids,
            hard_one_place_per_signal,
            placed_at_for,
            replace_cooldown_sec,
            soft_consumed_ids,
        )
        from futures_ai_bot.analysis.signal_arm import regression_signal_id

        hard_mode = bool(
            getattr(settings, "hard_one_place_per_signal", True) and hard_one_place_per_signal()
        )
        hard_ids = hard_blocked_ids(
            self._consumed_signals, symbol=sym, now=now_ts, hard_one_place=hard_mode
        )
        soft_ids = soft_consumed_ids(
            self._consumed_signals, symbol=sym, now=now_ts, hard_one_place=hard_mode
        )
        live_sid = regression_signal_id(regression)
        armed, _, arm_event = sync_armed_signal(
            symbol=sym,
            regression=regression,
            now=now_ts,
            window_sec=confirm_window,
            current=self._armed_signals.get(sym),
            discarded_ids=hard_ids,
        )
        if armed is None:
            self._armed_signals.pop(sym, None)
        else:
            self._armed_signals[sym] = armed

        decision = decide_trade(
            None,
            settings=settings,
            soft=soft,
            signal_age_sec=0.0,
            regression=regression,
            regression_confirm=regression_confirm,
            htf=None,
            stochastic=stoch,
            armed_side=armed.side if armed else None,
            armed_age_sec=armed.age_sec(now_ts) if armed else None,
            cool_down_candles=candles_confirm,
        )
        # Consume meta: hard one-place blocks forever; soft recheck only if flag off
        consume_meta: dict[str, Any] = {
            "cooldown_sec": replace_cooldown_sec(),
            "hard_one_place": hard_mode,
            "signal_id": live_sid,
            "hard_blocked": bool(live_sid and live_sid in hard_ids),
            "soft_recheck": bool(live_sid and live_sid in soft_ids),
        }
        placed_at = placed_at_for(self._consumed_signals, sym, live_sid)
        if placed_at is not None:
            consume_meta["placed_at"] = placed_at
            consume_meta["block_remaining_sec"] = round(
                block_remaining_sec(
                    placed_at=placed_at, now=now_ts, hard_one_place=hard_mode
                ),
                1,
            )
        if (
            not hard_mode
            and not decision.ok
            and live_sid
            and live_sid in soft_ids
            and decision.reason
            not in {"signal_already_placed", "signal_discarded", "regression_no_channel_hit"}
        ):
            # Legacy soft mode only: same arm past cooldown — waiting for strong gate
            from dataclasses import replace as dc_replace

            decision = dc_replace(
                decision,
                reason="waiting_recheck",
                rejects=tuple(
                    dict.fromkeys(
                        ["waiting_recheck", "soft_consume_recheck", *list(decision.rejects)]
                    )
                ),
            )
        elif not decision.ok and live_sid and live_sid in hard_ids:
            consume_meta["gate"] = "signal_already_placed"
        def _reg_line_times(candles: list[dict], reg: Any, *, default_step: int) -> list[int]:
            times: list[int] = []
            for c in candles[reg.start_index : reg.end_index + 1]:
                t = int(c.get("open_time") or 0)
                # Binance open_time is ms (~1.7e12); chart needs unix seconds
                if t > 10_000_000_000:
                    t = t // 1000
                times.append(t)
            # At most +1 bar past last candle — long future extensions stretch the
            # chart time axis (dense left candles, huge gaps / sparse right).
            if reg.extend_lines and times:
                step = max(1, times[-1] - times[-2]) if len(times) >= 2 else default_step
                times = [times[0], times[-1] + step]
            return times

        reg_times = _reg_line_times(candles_4h, regression, default_step=14_400)
        reg_times_confirm = _reg_line_times(
            candles_confirm, regression_confirm, default_step=confirm_step
        )
        confirm_lines = regression_confirm.chart_lines(times=reg_times_confirm)
        triple = decision.triple or {}
        mark = float(candles_4h[-1].get("close") or 0)
        counts = dict(regression.signal_counts or {})
        from futures_ai_bot.analysis.regression import zone_confirm_label, zone_confirms_side

        hit = regression.channel_hit
        ch_sig = regression.channel_signal
        hit_txt = f"4h {hit}→{ch_sig}" if hit and ch_sig else "4h no break"
        # 1h zone is display-only (not a place gate) — still expose for chart/meter info
        zone_side = armed.side if armed is not None else None
        zone_ok = (
            zone_confirms_side(regression_confirm, zone_side)  # type: ignore[arg-type]
            if zone_side in {"BUY", "SELL"}
            else False
        )
        zone_name = zone_confirm_label(zone_side) if zone_side else "zone_none"  # type: ignore[arg-type]
        hit_c_txt = (
            f"{tf_reg_confirm} display {zone_name} "
            f"px={regression_confirm.last_price:.6g} "
            f"base={regression_confirm.last_base:.6g}"
        )
        count_txt = f"Reg Buy {counts.get('buy', 0)}/Sell {counts.get('sell', 0)}"
        stoch_txt = f"{tf_stoch} Stoch {stoch.move}"
        if stoch.k is not None:
            stoch_txt += f" K={stoch.k:.1f}"
        armed_dict = armed.as_dict(now=now_ts) if armed is not None else None
        age = int(armed_dict["age_sec"]) if armed_dict else 0
        arm_txt = (
            f"armed {armed.side} for {age}s — waiting 30m Stoch + cool-down ({arm_event})"
            if armed is not None
            else f"no 4h arm ({arm_event})"
        )
        cool = decision.cool_down or {}
        cool_txt = ""
        if cool:
            m = cool.get("metrics") or {}
            bits = [str(cool.get("reason") or "")]
            if m.get("stretch") is not None:
                bits.append(f"stretch={m.get('stretch')}")
            if m.get("rsi") is not None:
                bits.append(f"rsi={m.get('rsi')}")
            if m.get("near_extreme_ok") is not None:
                bits.append(f"near_ext={m.get('near_extreme_ok')}")
            cool_txt = "cool " + ",".join(bits)
        if decision.ok:
            why_place = (
                f"{decision.side} — {arm_txt}; {hit_txt} + {stoch_txt}; "
                f"{cool_txt or 'anti-chase ok'}; score {decision.score:.1f}; "
                f"r={regression.pearson_r:.2f}; {count_txt}"
            )
            why_reject = None
        else:
            why_place = None
            why_reject = (
                f"No trade: {decision.reason}; rejects={list(decision.rejects)}; "
                f"{arm_txt}; {hit_txt}; {stoch_txt}; "
                f"{cool_txt}; {count_txt}; score={decision.score:.1f}"
            )
        payload: dict[str, Any] = {
            "ts": time.time(),
            "symbol": sym,
            "status": "ok",
            "bias": regression.bias,
            "mtf_agreed": decision.ok,
            "mtf_reason": "regression_arm_stoch",
            "armed": armed_dict,
            "arm_event": arm_event,
            "confirm_window_sec": int(confirm_window),
            "signal_timeframes": [tf_reg, tf_stoch],
            "structure_tf": None,
            "regression_tf": tf_reg,
            "regression_confirm_tf": tf_reg_confirm,
            "stochastic_tf": tf_stoch,
            "direction_tf": tf_reg,
            "confirmation_tf": tf_stoch,
            "direction_character": regression.bias,
            "confirmation_character": stoch.move,
            "htf": {},
            "tf_4h_character": regression.bias,
            "tf_confirm_character": regression_confirm.bias,
            "last_event": None,
            "events": [],
            "regression": regression.as_dict(),
            "regression_confirm": regression_confirm.as_dict(),
            # Legacy aliases used by older UI payloads
            "regression_30m": regression_confirm.as_dict(),
            "regression_by_tf": {
                "4h": regression.as_dict(),
                tf_reg_confirm: regression_confirm.as_dict(),
            },
            "regression_lines": regression.chart_lines(times=reg_times),
            "regression_lines_confirm": confirm_lines,
            "regression_lines_30m": confirm_lines,
            "reg_channel": {
                "hit": hit,
                "signal": ch_sig,
                "counts": counts,
                "slope_bias": regression.slope_bias,
                "last_base": regression.last_base,
                "last_upper": regression.last_upper,
                "last_lower": regression.last_lower,
                "timeframe": tf_reg,
                "confirm_tf": tf_reg_confirm,
                "confirm_mode": "display_only",
                "confirm_zone": zone_name,
                "confirm_zone_ok": zone_ok,
                "confirm_hit": None,
                "confirm_signal": None,
                "confirm_last_base": regression_confirm.last_base,
                "confirm_last_upper": regression_confirm.last_upper,
                "confirm_last_lower": regression_confirm.last_lower,
                "confirm_last_price": regression_confirm.last_price,
            },
            "stochastic": stoch.as_dict(),
            "stochastic_lines": stoch_lines,
            "cool_down": cool,
            "triple": triple,
            "decision": decision.as_dict(),
            "consume": consume_meta,
            "why_place": why_place,
            "why_reject": why_reject,
            "volume_ratio": round(ratio, 3),
            "mark": mark,
            "last": mark,
            "smart_exits": None,
        }
        # Preview Smart SL/TP when a side is known (cheap; place-time recomputes)
        preview_side = None
        if decision.ok and decision.side in {"BUY", "SELL"}:
            preview_side = decision.side
        elif armed is not None and getattr(armed, "side", None) in {"BUY", "SELL"}:
            preview_side = str(armed.side)
        if preview_side and mark > 0 and bool(settings.smart_sl_tp):
            from futures_ai_bot.analysis.smart_exits import compute_smart_sl_tp

            plan = compute_smart_sl_tp(
                side=preview_side,  # type: ignore[arg-type]
                entry=float(mark),
                margin_usdt=float(self.controls.margin_per_trade_usdt),
                leverage=float(self.controls.leverage),
                last_base=float(regression.last_base or 0) or None,
                last_upper=float(regression.last_upper or 0) or None,
                last_lower=float(regression.last_lower or 0) or None,
                candles=candles_confirm,
                max_sl_usd=float(settings.max_sl_usd),
                rr_tp=float(settings.rr_tp),
                atr_length=int(settings.smart_sl_atr_length),
                atr_buffer=float(settings.smart_sl_atr_buffer),
                swing_lookback=int(settings.smart_sl_swing_lookback),
                max_clamp_ratio=float(settings.smart_sl_max_clamp_ratio),
            )
            payload["smart_exits"] = plan.as_dict()
        return payload

    async def refresh_analysis(self, symbol: str | None = None) -> None:
        """Analyze chart focus symbol (and keep analyses map in sync)."""
        sym = str(symbol or self.controls.symbol).upper()
        try:
            payload = await self.analyze_symbol(sym)
            self.analyses[sym] = payload
            if sym == self.controls.symbol:
                self.analysis = payload
                if payload.get("mark"):
                    self.mark_price = float(payload["mark"])
                    self.last_price = float(payload.get("last") or payload["mark"])
            self.analysis_history.append(
                {
                    "ts": payload.get("ts"),
                    "symbol": sym,
                    "ok": (payload.get("decision") or {}).get("ok"),
                    "side": (payload.get("decision") or {}).get("side"),
                    "score": (payload.get("decision") or {}).get("score"),
                    "reason": (payload.get("decision") or {}).get("reason"),
                    "why": payload.get("why_place") or payload.get("why_reject"),
                }
            )
            self._last_analysis_fetch = time.time()
            await self.broadcast(
                {"type": "analysis", "analysis": payload, "analyses": dict(self.analyses)}
            )
        except Exception as exc:  # noqa: BLE001
            err = {"ts": time.time(), "symbol": sym, "status": "error", "why": str(exc)[:180]}
            self.analyses[sym] = err
            if sym == self.controls.symbol:
                self.analysis = err
            await self.log_activity(f"analysis_error {sym}: {exc}", level="warn")

    async def refresh_top_watchlist(self, *, force: bool = False) -> list[str]:
        """Replace watchlist with Binance USDT-M top-N by 24h quote volume."""
        from futures_ai_bot.config import load_settings
        from futures_ai_bot.universe.top100 import fetch_top100_usdtm_symbols

        now = time.time()
        # Refresh ranking at most every 6h unless forced (startup)
        if not force and self._last_watchlist_refresh and now - self._last_watchlist_refresh < 6 * 3600:
            return list(self.controls.watchlist)

        settings = load_settings()
        n = int(settings.dashboard_watchlist_size or 100)
        try:
            rows = await asyncio.to_thread(
                fetch_top100_usdtm_symbols, settings=settings, client=self._public, size=n
            )
            symbols = [str(r.get("symbol") or "").upper() for r in rows if r.get("symbol")]
            symbols = [s for s in symbols if s.endswith("USDT")]
            if len(symbols) < 5:
                raise RuntimeError(f"top_watchlist_too_small:{len(symbols)}")
            prev = list(self.controls.watchlist)
            self.controls.watchlist = symbols
            # Never auto-jump chart focus when ranking changes — respect manual pair selection
            if self.controls.symbol not in symbols:
                await self.log_activity(
                    f"chart focus {self.controls.symbol} not in new top-{len(symbols)} "
                    "(kept — no auto pair change)",
                    level="info",
                )
            self._last_watchlist_refresh = now
            if symbols != prev:
                await self.log_activity(
                    f"Watchlist → Binance top {len(symbols)} by 24h volume "
                    f"({symbols[0].replace('USDT', '')}…{symbols[-1].replace('USDT', '')})",
                    level="info",
                )
                await self.broadcast({"type": "controls", "controls": self.controls.as_dict()})
            return symbols
        except Exception as exc:  # noqa: BLE001
            if not self.controls.watchlist:
                self.controls.watchlist = list(DEFAULT_WATCHLIST)
            await self.log_activity(f"top_watchlist_refresh_failed: {exc}", level="warn")
            return list(self.controls.watchlist)

    async def refresh_watchlist_analysis(self) -> None:
        """Analyze every watchlist pair (parallel, capped concurrency)."""
        pairs = list(self.controls.watchlist) or list(DEFAULT_WATCHLIST)
        sem = asyncio.Semaphore(12)

        async def _one(sym: str) -> tuple[str, dict[str, Any]]:
            async with sem:
                try:
                    return sym, await self.analyze_symbol(sym)
                except Exception as exc:  # noqa: BLE001
                    await self.log_activity(f"analysis_error {sym}: {exc}", level="warn")
                    return sym, {
                        "ts": time.time(),
                        "symbol": sym,
                        "status": "error",
                        "why": str(exc)[:180],
                    }

        results = await asyncio.gather(*[_one(sym) for sym in pairs])
        for sym, payload in results:
            self.analyses[sym] = payload
        # Drop analyses for symbols no longer on the list
        keep = set(pairs)
        for old in list(self.analyses.keys()):
            if old not in keep:
                self.analyses.pop(old, None)
        focus = self.controls.symbol
        if focus in self.analyses:
            self.analysis = self.analyses[focus]
        self._last_analysis_fetch = time.time()
        await self.broadcast(
            {
                "type": "analysis",
                "analysis": self.analysis,
                "analyses": dict(self.analyses),
            }
        )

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
            # All symbols — needed for multi-pair flip management
            positions = await asyncio.to_thread(client.position_risk, None)
            # One-shot all open orders / algos (avoid 100× per-symbol REST loops)
            try:
                orders = list(await asyncio.to_thread(client.open_orders, None) or [])
            except Exception:
                orders = []
            try:
                algos = list(await asyncio.to_thread(client.open_algo_orders, None) or [])
            except Exception:
                algos = []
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
            # Drop stale live hub opens when exchange is already flat for that symbol
            live_open_syms = {
                str(p.get("symbol") or "").upper() for p in open_pos if float(p.get("size") or 0) > 0
            }
            kept: list[dict[str, Any]] = []
            for t in self.open_trades:
                t_sym = str(t.get("symbol") or "").upper()
                if (
                    str(t.get("mode") or "") in {"live", "public_lead"}
                    and t_sym
                    and t_sym not in live_open_syms
                ):
                    closed = dict(t)
                    closed["exit_price"] = float(
                        (self.analyses.get(t_sym) or {}).get("mark")
                        or t.get("entry_price")
                        or 0
                    )
                    closed["exit_reason"] = closed.get("exit_reason") or "canceled_or_flat"
                    closed["closed_at"] = time.time()
                    self.closed_trades.append(closed)
                    await self.broadcast({"type": "trade", "event": "closed", "trade": closed})
                    await self.log_activity(
                        f"Cleared stale LIVE open {t.get('side')} {t_sym} (exchange flat)",
                        level="trade",
                        extra=closed,
                    )
                    continue
                kept.append(t)
            self.open_trades = kept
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
            wallet = ping.get("total_wallet_balance")
            avail = ping.get("available_balance")
            lead_info: dict[str, Any] = {
                "checked": False,
                "is_lead_trader": False,
                "wallet_scope": "futures",
            }
            try:
                from futures_ai_bot.execution.lead_trading import lead_trader_status

                st = await asyncio.to_thread(
                    lambda: lead_trader_status(api_key=key, api_secret=secret)
                )
                is_lead = bool(st.get("is_lead_trader"))
                lead_info = {
                    "checked": True,
                    "is_lead_trader": is_lead,
                    # Lead portfolio API key → fapi balance IS the lead wallet.
                    "wallet_scope": "public_lead" if is_lead else "futures",
                    "note": (
                        None
                        if is_lead
                        else (
                            "Saved key is not a Copy Trading Lead portfolio key — "
                            "Lead wallet balance cannot be read. Create key under "
                            "Futures → Copy Trading → My Lead → API."
                        )
                    ),
                }
            except Exception as lead_exc:  # noqa: BLE001
                lead_info["error"] = str(lead_exc)[:160]

            mode = str(self.controls.mode or "")
            want_lead = mode in {"public_lead", "live"}
            self.account_summary = {
                "configured": True,
                "can_trade": ping.get("can_trade"),
                "can_withdraw": ping.get("can_withdraw"),
                "wallet_balance": wallet,
                "available_balance": avail,
                "withdraw_warning": bool(ping.get("can_withdraw")),
                "wallet_label": (
                    "Lead Wallet"
                    if want_lead and lead_info.get("wallet_scope") == "public_lead"
                    else ("Futures Wallet" if not want_lead else "Lead Wallet (key missing)")
                ),
                "lead": lead_info,
            }
            self._last_account_fetch = time.time()
            if ping.get("can_withdraw"):
                await self.log_activity(
                    "WARNING: API key can withdraw — disable withdrawals on Binance",
                    level="warn",
                )
            if want_lead and lead_info.get("checked") and not lead_info.get("is_lead_trader"):
                await self.log_activity(
                    "Lead Wallet not visible — save Copy Trading Lead portfolio API key "
                    "(Futures → Copy Trading → My Lead → API). Current key reads main Futures only.",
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
                if now - self._last_watchlist_refresh > 6 * 3600:
                    await self.refresh_top_watchlist()
                # Full top-100 scan ~4–7s @ concurrency 12; 15s near Binance weight headroom
                # (100×3 klines @ limit 120 ≈ weight ~600 / cycle; IP limit 2400/min → ~4/min).
                if self.controls.chart_source == "live" and now - self._last_analysis_fetch > 15:
                    await self.refresh_watchlist_analysis()
                    await self.maybe_auto_trade_watchlist()

                await self.broadcast(
                    {
                        "type": "price",
                        "symbol": self.controls.symbol,
                        "price": self.last_price,
                        "mark_price": self.mark_price,
                        "market": self.market,
                        "analysis": self.analysis,
                        "analyses": self.analyses,
                        "ts": time.time(),
                        "chart": {
                            # symbol required — clients reject / avoid merging stale pair OHLC
                            "symbol": self.controls.symbol,
                            "candles": self.candles[-180:],
                            "markers": self._markers(self.controls.symbol),
                            "interval": self.controls.interval,
                            "source": self.controls.chart_source,
                        },
                        "account": self.account_summary,
                        "exchange_positions": self.exchange_positions,
                        "open_orders": self.open_orders,
                    }
                )

                # Manage paper open trades: SL always; fixed TP only if armed on the trade
                ref = self.mark_price if self.controls.trigger_type == "MARK_PRICE" else self.last_price
                still_open: list[dict[str, Any]] = []
                for t in self.open_trades:
                    side = t.get("side")
                    sl = float(t.get("sl") or 0)
                    # tp=None / 0 / exit_mode=opposite_signal → hold until flip signal
                    raw_tp = t.get("tp")
                    use_tp = bool(t.get("use_fixed_tp")) and raw_tp not in (None, "", 0, 0.0)
                    tp = float(raw_tp or 0) if use_tp else 0.0
                    hit = None
                    t_ref = float(
                        (self.analyses.get(str(t.get("symbol") or "")) or {}).get("mark") or ref
                    )
                    if side == "BUY":
                        if sl and t_ref <= sl:
                            hit = "sl"
                        elif tp and t_ref >= tp:
                            hit = "tp"
                    else:
                        if sl and t_ref >= sl:
                            hit = "sl"
                        elif tp and t_ref <= tp:
                            hit = "tp"
                    if hit:
                        closed = dict(t)
                        closed["exit_price"] = t_ref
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
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                await self.log_activity(f"loop_error: {exc}", level="error")

    async def maybe_auto_trade_watchlist(self) -> None:
        """Auto place when 4h Regression signal matches on any watchlist pair."""
        if not self.controls.trading_enabled or self.controls.kill_switch:
            return
        if self.controls.mode not in {"paper", "live", "public_lead"}:
            return
        now = time.time()
        for sym in list(self.controls.watchlist) or list(DEFAULT_WATCHLIST):
            payload = self.analyses.get(sym) or {}
            d = payload.get("decision") or {}
            if not d.get("ok"):
                continue
            side = str(d.get("side") or "").upper()
            score = float(d.get("score") or 0)
            if side not in {"BUY", "SELL"} or score < 80:
                continue
            last_ts = float(self._last_trade_ts_by_symbol.get(sym) or 0)
            if now - last_ts < 90:
                continue
            # Same-side already open → skip; opposite → smart close then flip
            existing = self._open_side_for_symbol(sym)
            if existing == side:
                continue
            structure = (
                (payload.get("last_event") or {}).get("event_type")
                or payload.get("bias")
                or "structure"
            )
            why = payload.get("why_place") or d.get("reason")
            sig = {
                "symbol": sym,
                "side": side,
                "score": score,
                "reason": d.get("reason"),
                "why": why,
                "structure": structure,
                "tf": f"{payload.get('direction_tf')}+{payload.get('confirmation_tf')}",
                "breakdown": d.get("breakdown") or {},
                "when": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            await self.push_signal(sig)
            if existing and existing != side:
                from futures_ai_bot.config import load_settings as _load_settings

                if bool(_load_settings().exit_on_opposite_signal):
                    await self.close_symbol_position(
                        symbol=sym, reason=f"signal_flip_to_{side}", exit_side=existing
                    )
            placed_ok = False
            if self.controls.mode in {"live", "public_lead"}:
                result = await self.place_live_trade(
                    side=side,
                    score=score,
                    structure=str(structure),
                    reason=str(d.get("reason") or "regression_signal_ok"),
                    why=str(why or ""),
                    symbol=sym,
                    mark=float(payload.get("mark") or 0) or None,
                    execution_mode="public_lead",
                )
                placed_ok = bool(isinstance(result, dict) and result.get("ok"))
            else:
                result = await self.place_paper_trade(
                    side=side,
                    score=score,
                    structure=str(structure),
                    reason=str(d.get("reason") or "regression_signal_ok"),
                    why=str(why or ""),
                    symbol=sym,
                    mark=float(payload.get("mark") or 0) or None,
                )
                placed_ok = bool(isinstance(result, dict) and result.get("ok"))
            # Only cool down after a successful place — failed lead/key checks must retry.
            if placed_ok:
                self._last_trade_ts_by_symbol[sym] = now
                self._last_analysis_trade_ts = now
                # Hard one-place: consume signal_id until a new 4h arm (no soft re-entry).
                from futures_ai_bot.analysis.consumed_signals import (
                    hard_one_place_per_signal,
                    record_consumed,
                    replace_cooldown_sec,
                )

                self.ensure_consumed_loaded()
                armed = self._armed_signals.get(sym)
                sid = None
                if armed is not None:
                    sid = getattr(armed, "signal_id", None)
                if not sid:
                    sid = (payload.get("armed") or {}).get("signal_id")
                if not sid:
                    sid = (payload.get("consume") or {}).get("signal_id")
                self._armed_signals.pop(sym, None)
                self._consumed_signals = record_consumed(
                    self._consumed_signals,
                    symbol=sym,
                    signal_id=str(sid) if sid else None,
                    placed_at=now,
                )
                self.persist_consumed_signals()
                hard_mode = hard_one_place_per_signal()
                if hard_mode:
                    msg = (
                        f"signal_consumed {sym} id={sid or '?'} — "
                        "hard one-place until new 4h signal_id"
                    )
                else:
                    cool_m = int(replace_cooldown_sec() // 60)
                    msg = (
                        f"signal_consumed {sym} id={sid or '?'} — "
                        f"hard-block {cool_m}m then strong recheck"
                    )
                await self.log_activity(
                    msg,
                    level="info",
                    extra={
                        "symbol": sym,
                        "signal_id": sid,
                        "event": "signal_consumed",
                        "placed_at": now,
                        "hard_one_place": hard_mode,
                        "cooldown_sec": replace_cooldown_sec(),
                    },
                )
            else:
                # Brief backoff so we do not hammer Binance on hard rejects.
                self._last_trade_ts_by_symbol[sym] = now - 60

    def _open_side_for_symbol(self, symbol: str) -> str | None:
        sym = str(symbol).upper()
        for p in self.exchange_positions:
            if str(p.get("symbol") or "").upper() == sym:
                return str(p.get("side") or "").upper() or None
        for t in self.open_trades:
            if str(t.get("symbol") or "").upper() == sym:
                return str(t.get("side") or "").upper() or None
        return None

    async def close_symbol_position(
        self, *, symbol: str, reason: str = "signal_flip", exit_side: str | None = None
    ) -> dict[str, Any]:
        """Smart close: cancel algos + reduce-only market, and clear paper open trade."""
        sym = str(symbol).upper()
        closed_paper = []
        still = []
        for t in self.open_trades:
            if str(t.get("symbol") or "").upper() == sym:
                row = dict(t)
                row["exit_price"] = float(
                    (self.analyses.get(sym) or {}).get("mark") or t.get("entry_price") or 0
                )
                row["exit_reason"] = reason
                row["closed_at"] = time.time()
                closed_paper.append(row)
                self.closed_trades.append(row)
            else:
                still.append(t)
        self.open_trades = still
        for row in closed_paper:
            await self.broadcast({"type": "trade", "event": "closed", "trade": row})

        if self.controls.mode not in {"live", "public_lead"}:
            await self.log_activity(f"PAPER flip-close {sym} ({reason})", level="trade")
            return {"ok": True, "mode": "paper", "closed": closed_paper}

        key, secret = load_api_credentials()
        if not key or not secret:
            return {"ok": False, "reason": "missing_credentials"}
        from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient

        client = BinanceFuturesSignedClient(api_key=key, api_secret=secret)
        # Cancel open algo SL/TP first
        try:
            algos = await asyncio.to_thread(client.open_algo_orders, sym)
            for a in algos:
                aid = a.get("algoId")
                if aid is None:
                    continue
                try:
                    await asyncio.to_thread(
                        lambda aid=aid: client.cancel_algo_order(symbol=sym, algo_id=aid)
                    )
                except Exception as exc:  # noqa: BLE001
                    await self.log_activity(f"cancel_algo {sym}: {exc}", level="warn")
        except Exception as exc:  # noqa: BLE001
            await self.log_activity(f"list_algo {sym}: {exc}", level="warn")

        pos_side = exit_side
        qty = 0.0
        for p in self.exchange_positions:
            if str(p.get("symbol") or "").upper() == sym:
                pos_side = str(p.get("side") or pos_side or "").upper()
                qty = float(p.get("size") or 0)
                break
        if qty <= 0 or pos_side not in {"BUY", "SELL"}:
            # Refresh from exchange
            try:
                rows = await asyncio.to_thread(client.position_risk, sym)
                for p in rows:
                    amt = float(p.get("positionAmt") or 0)
                    if abs(amt) > 0:
                        pos_side = "BUY" if amt > 0 else "SELL"
                        qty = abs(amt)
                        break
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "reason": f"position_lookup_failed:{exc}"}
        if qty <= 0 or pos_side not in {"BUY", "SELL"}:
            return {"ok": True, "reason": "already_flat", "closed": closed_paper}

        close_side = "SELL" if pos_side == "BUY" else "BUY"
        try:
            flat = await asyncio.to_thread(
                lambda: client.place_market_order(
                    symbol=sym,
                    side=close_side,
                    quantity=qty,
                    reduce_only=True,
                )
            )
            await self.log_activity(
                f"LIVE flip-close {pos_side} {sym} qty={qty} → {reason}",
                level="trade",
                extra={"flatten": flat, "reason": reason},
            )
            await self.refresh_account_readonly()
            await self.broadcast(
                {
                    "type": "chart",
                    "chart": {
                        "symbol": self.controls.symbol,
                        "interval": self.controls.interval,
                        "source": self.controls.chart_source,
                        "candles": self.candles[-180:],
                        "markers": self._markers(self.controls.symbol),
                    },
                    "open_trades": list(self.open_trades),
                    "closed_trades": list(self.closed_trades)[-30:],
                    "exchange_positions": list(self.exchange_positions),
                    "open_orders": list(self.open_orders),
                }
            )
            return {"ok": True, "flatten": flat, "closed": closed_paper}
        except Exception as exc:  # noqa: BLE001
            await self.log_activity(f"LIVE flip-close failed {sym}: {exc}", level="error")
            return {"ok": False, "reason": str(exc)[:200]}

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
        symbol: str | None = None,
        mark: float | None = None,
        execution_mode: str | None = None,
    ) -> dict[str, Any]:
        """Arming-gated live / Public Lead entry with algo SL/TP via LiveBroker."""
        if self.controls.kill_switch:
            raise PermissionError("kill_switch_on")
        from futures_ai_bot.config import load_settings
        from futures_ai_bot.execution.lead_trading import assert_public_lead_ready
        from futures_ai_bot.execution.live import LiveBroker
        from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
        from futures_ai_bot.risk.state import AccountRiskState

        # All exchange entries go to Public Lead portfolio (never main Futures wallet).
        exec_mode = str(execution_mode or self.controls.mode or "public_lead")
        if exec_mode == "live":
            exec_mode = "public_lead"
        is_lead = True
        label = "PUBLIC LEAD"
        sym = str(symbol or self.controls.symbol).upper()
        settings = load_settings()
        if not settings.live_armed():
            await self.log_activity(f"{label} trade blocked — server not live-armed", level="warn")
            return {"ok": False, "reason": "live_not_armed"}

        key, secret = load_api_credentials()
        if not key or not secret:
            await self.log_activity(f"{label} trade blocked — API keys missing", level="error")
            return {"ok": False, "reason": "missing_credentials"}

        if is_lead:
            try:
                lead_info = await asyncio.to_thread(
                    lambda: assert_public_lead_ready(
                        api_key=key, api_secret=secret, symbol=sym, require_whitelist=True
                    )
                )
                await self.log_activity(
                    f"Public Lead ready — {sym} whitelist_ok size={lead_info.get('whitelist_size')}",
                    level="info",
                )
            except PermissionError as exc:
                await self.log_activity(f"PUBLIC LEAD blocked: {exc}", level="error")
                return {"ok": False, "reason": "public_lead_not_ready", "rejects": [str(exc)]}
            except Exception as exc:  # noqa: BLE001
                await self.log_activity(f"PUBLIC LEAD status check failed: {exc}", level="error")
                return {"ok": False, "reason": "public_lead_check_failed", "rejects": [str(exc)[:200]]}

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

        use_smart = bool(settings.smart_sl_tp)
        use_fixed_tp = bool(settings.use_fixed_take_profit) and not use_smart
        settings = replace(
            settings,
            margin_per_trade_usdt=float(self.controls.margin_per_trade_usdt),
            default_leverage=int(self.controls.leverage),
            margin_type=self.controls.margin_type,
            stop_loss_pct=float(self.controls.stop_loss_pct),
            take_profit_pct=float(self.controls.take_profit_pct),
            use_fixed_take_profit=use_fixed_tp,
            max_position_notional_usdt=max(
                float(settings.max_position_notional_usdt),
                float(self.controls.margin_per_trade_usdt) * float(self.controls.leverage),
            ),
        )
        client = BinanceFuturesSignedClient(api_key=key, api_secret=secret)
        broker = LiveBroker(settings=settings, client=client, state=state)
        use_mark = float(mark or self.mark_price or self.last_price)
        # Round qty to exchange LOT_SIZE / MIN_NOTIONAL
        qty = await asyncio.to_thread(self._rounded_qty, sym, use_mark, settings)
        if qty <= 0:
            await self.log_activity(
                f"{label} entry blocked — qty below exchange filters for {sym} "
                f"(need ~min notional; try higher margin or lower-priced symbol)",
                level="error",
            )
            return {"ok": False, "reason": "qty_below_exchange_filters"}

        smart_plan = None
        sl_override = None
        tp_override = None
        if use_smart:
            from futures_ai_bot.analysis.smart_exits import compute_smart_sl_tp

            analysis = self.analyses.get(sym) or {}
            reg = analysis.get("regression") or analysis.get("reg_channel") or {}
            # Prefer 1h confirm candles already on payload lines; recompute via public if needed
            candles_for_sl = None
            try:
                tf_confirm = str(
                    analysis.get("regression_confirm_tf")
                    or getattr(load_settings(), "regression_confirm_timeframe", "1h")
                    or "1h"
                )
                rows = await asyncio.to_thread(self._public.klines, sym, tf_confirm, limit=80)
                candles_for_sl = parse_kline_rows(rows)
            except Exception:
                candles_for_sl = None
            smart_plan = compute_smart_sl_tp(
                side=side.upper(),  # type: ignore[arg-type]
                entry=float(use_mark),
                margin_usdt=float(self.controls.margin_per_trade_usdt),
                leverage=float(self.controls.leverage),
                last_base=float(reg.get("last_base") or 0) or None,
                last_upper=float(reg.get("last_upper") or 0) or None,
                last_lower=float(reg.get("last_lower") or 0) or None,
                candles=candles_for_sl,
                max_sl_usd=float(settings.max_sl_usd),
                rr_tp=float(settings.rr_tp),
                atr_length=int(settings.smart_sl_atr_length),
                atr_buffer=float(settings.smart_sl_atr_buffer),
                swing_lookback=int(settings.smart_sl_swing_lookback),
                max_clamp_ratio=float(settings.smart_sl_max_clamp_ratio),
                quantity=float(qty),
            )
            if not smart_plan.ok or smart_plan.sl is None or smart_plan.tp is None:
                await self.log_activity(
                    f"{label} entry blocked — smart SL/TP invalid: {smart_plan.reason} "
                    f"notes={list(smart_plan.notes)}",
                    level="error",
                    extra=smart_plan.as_dict(),
                )
                return {
                    "ok": False,
                    "reason": "smart_sl_tp_invalid",
                    "rejects": [smart_plan.reason, *list(smart_plan.notes)],
                    "smart_exits": smart_plan.as_dict(),
                }
            sl_override = float(smart_plan.sl)
            tp_override = float(smart_plan.tp)

        result = await asyncio.to_thread(
            lambda: broker.open_entry(
                symbol=sym,
                side=side,
                mark_price=use_mark,
                quantity=qty,
                structure_type=structure,
                score=score,
                require_tp=True if use_smart else use_fixed_tp,
                sl_price=sl_override,
                tp_price=tp_override,
            )
        )
        if not result.get("ok"):
            await self.log_activity(
                f"{label} entry failed: {result.get('reason')} {result.get('rejects')}",
                level="error",
                extra={k: v for k, v in result.items() if k not in {"entry", "sl", "tp", "open_algo_orders"}},
            )
            return result

        qty = float(result.get("quantity") or 0)
        if use_smart and smart_plan is not None:
            sl = float(smart_plan.sl or 0)
            tp = float(smart_plan.tp or 0)
            exit_mode = "smart_sl_tp"
        else:
            sl_pct = float(self.controls.stop_loss_pct)
            tp_pct = float(self.controls.take_profit_pct)
            if side == "BUY":
                sl = use_mark * (1 - sl_pct / 100)
                tp = use_mark * (1 + tp_pct / 100) if use_fixed_tp else None
            else:
                sl = use_mark * (1 + sl_pct / 100)
                tp = use_mark * (1 - tp_pct / 100) if use_fixed_tp else None
            exit_mode = "fixed_tp" if use_fixed_tp else "opposite_signal"
        why_text = why or f"{label} {side} · {reason} · {structure}"
        lev = int(self.controls.leverage)
        requested_margin = float(self.controls.margin_per_trade_usdt)
        requested_notional = requested_margin * float(lev)
        actual_notional = float(qty) * float(use_mark)
        actual_margin = actual_notional / float(lev) if lev else actual_notional
        trade_mode = "public_lead"
        trade = {
            "position_id": f"{trade_mode}-{result.get('entry', {}).get('orderId') or uuid.uuid4().hex[:8]}",
            "symbol": sym,
            "side": side,
            "entry_price": use_mark,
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
            "use_fixed_tp": bool(tp is not None) and not use_smart,
            "use_smart_sl_tp": use_smart,
            "exit_mode": exit_mode,
            "r_multiple": (smart_plan.r_multiple if smart_plan else None),
            "risk_usd": (smart_plan.risk_usd if smart_plan else None),
            "smart_exits": (smart_plan.as_dict() if smart_plan else None),
            "score": score,
            "structure_type": structure,
            "reason": reason,
            "why": why_text,
            "opened_at": time.time(),
            "mode": trade_mode,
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
        if use_smart and smart_plan is not None:
            tp_txt = (
                f"TP={tp:.6f} ({smart_plan.tp_source} R={smart_plan.r_multiple}) "
                f"risk≈${smart_plan.risk_usd:.3f}"
                f"{' clamped' if smart_plan.clamped else ''}"
            )
        else:
            tp_txt = f"TP={tp:.4f}" if tp else "TP=hold-until-flip"
        await self.log_activity(
            f"{label} trade placed {side} {trade['symbol']} qty={qty} "
            f"size=${actual_notional:.2f} margin≈${actual_margin:.2f} @ {use_mark:.4f} "
            f"SL={sl:.6f} {tp_txt}{bump_note} WHY: {why_text}",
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
        symbol: str | None = None,
        mark: float | None = None,
    ) -> dict[str, Any]:
        if self.controls.kill_switch:
            raise PermissionError("kill_switch_on")
        sym = str(symbol or self.controls.symbol).upper()
        px = float(mark or (self.analyses.get(sym) or {}).get("mark") or self.last_price)
        lev = int(self.controls.leverage)
        margin = float(self.controls.margin_per_trade_usdt)
        notional = margin * lev
        qty = notional / px if px > 0 else 0.0
        from futures_ai_bot.config import load_settings as _load_settings

        settings = _load_settings()
        use_smart = bool(settings.smart_sl_tp)
        use_fixed_tp = bool(settings.use_fixed_take_profit) and not use_smart
        smart_plan = None
        if use_smart:
            from futures_ai_bot.analysis.smart_exits import compute_smart_sl_tp

            analysis = self.analyses.get(sym) or {}
            reg = analysis.get("regression") or analysis.get("reg_channel") or {}
            smart_plan = compute_smart_sl_tp(
                side=side.upper(),  # type: ignore[arg-type]
                entry=float(px),
                margin_usdt=float(margin),
                leverage=float(lev),
                last_base=float(reg.get("last_base") or 0) or None,
                last_upper=float(reg.get("last_upper") or 0) or None,
                last_lower=float(reg.get("last_lower") or 0) or None,
                candles=None,
                max_sl_usd=float(settings.max_sl_usd),
                rr_tp=float(settings.rr_tp),
                atr_length=int(settings.smart_sl_atr_length),
                atr_buffer=float(settings.smart_sl_atr_buffer),
                swing_lookback=int(settings.smart_sl_swing_lookback),
                max_clamp_ratio=float(settings.smart_sl_max_clamp_ratio),
                quantity=float(qty) if qty else None,
            )
            if not smart_plan.ok:
                await self.log_activity(
                    f"Paper entry blocked — smart SL/TP invalid: {smart_plan.reason}",
                    level="error",
                    extra=smart_plan.as_dict(),
                )
                return {"ok": False, "reason": "smart_sl_tp_invalid", "smart_exits": smart_plan.as_dict()}
            sl = float(smart_plan.sl or 0)
            tp = float(smart_plan.tp or 0)
            exit_mode = "smart_sl_tp"
        else:
            sl_pct = float(self.controls.stop_loss_pct)
            tp_pct = float(self.controls.take_profit_pct)
            if side == "BUY":
                sl = px * (1 - sl_pct / 100)
                tp = px * (1 + tp_pct / 100) if use_fixed_tp else None
            else:
                sl = px * (1 + sl_pct / 100)
                tp = px * (1 - tp_pct / 100) if use_fixed_tp else None
            exit_mode = "fixed_tp" if use_fixed_tp else "opposite_signal"
        why_text = why or f"{side} @ score {score} · {reason} · {structure}"
        trade = {
            "position_id": f"pos-{uuid.uuid4().hex[:8]}",
            "symbol": sym,
            "side": side,
            "entry_price": px,
            "quantity": qty,
            "margin_usdt": margin,
            "leverage": lev,
            "margin_type": self.controls.margin_type,
            "notional_usdt": notional,
            "sl": sl,
            "tp": tp,
            "use_fixed_tp": bool(tp is not None) and not use_smart,
            "use_smart_sl_tp": use_smart,
            "exit_mode": exit_mode,
            "r_multiple": (smart_plan.r_multiple if smart_plan else None),
            "risk_usd": (smart_plan.risk_usd if smart_plan else None),
            "smart_exits": (smart_plan.as_dict() if smart_plan else None),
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
        tp_txt = f"TP={tp:.4f}" if tp else "TP=hold-until-flip"
        await self.log_activity(
            f"Trade placed {side} {trade['symbol']} @ {px:.4f} SL={sl:.4f} {tp_txt} "
            f"WHY: {why_text}",
            level="trade",
            extra=trade,
        )
        return trade


HUB = BotHub()
