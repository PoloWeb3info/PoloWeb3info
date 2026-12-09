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


def _vbr_max_risk_pct(settings: Any, controls: DashboardControls | None = None) -> float | None:
    """$ risk cap → % of entry: e.g. $0.55 / ($6×5) ≈ 1.83%."""
    max_usd = float(getattr(settings, "vbr_max_risk_usdt", 0.55) or 0)
    if max_usd <= 0:
        return None
    margin = float(
        (controls.margin_per_trade_usdt if controls else None)
        or getattr(settings, "margin_per_trade_usdt", 5.0)
        or 6.0
    )
    lev = float(
        (controls.leverage if controls else None) or getattr(settings, "default_leverage", 5) or 5
    )
    notional = max(1e-9, margin * lev)
    return max_usd / notional


def _clamp_sl_tp_to_usdt_risk(
    *,
    side: str,
    entry: float,
    sl: float,
    tp: float,
    qty: float,
    max_risk_usdt: float,
    rr_tp: float,
) -> tuple[float, float, float]:
    """Pull SL/TP so qty×|entry−sl| ≤ max_risk_usdt. Returns sl, tp, risk_usd."""
    if entry <= 0 or qty <= 0 or max_risk_usdt <= 0:
        return sl, tp, abs(entry - sl) * qty if entry and qty else 0.0
    risk_usd = abs(entry - sl) * qty
    if risk_usd <= max_risk_usdt + 1e-9:
        return sl, tp, risk_usd
    max_px = max_risk_usdt / qty
    if str(side).upper() == "BUY":
        sl = entry - max_px
        tp = entry + float(rr_tp) * max_px
    else:
        sl = entry + max_px
        tp = entry - float(rr_tp) * max_px
    return sl, tp, max_risk_usdt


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
    interval: str = "1h"
    stop_loss_pct: float = 0.7
    take_profit_pct: float = 1.2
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
    # Serialize chart focus (symbol/interval) + kline commit so rapid pair clicks
    # cannot stamp another pair's OHLC under the selected symbol.
    _chart_focus_lock: asyncio.Lock | None = None
    _tick_task: asyncio.Task | None = None
    _public: BinanceFuturesPublicClient = field(default_factory=BinanceFuturesPublicClient)
    _last_kline_fetch: float = 0.0
    _chart_candles_symbol: str = ""
    _chart_candles_interval: str = ""
    _last_account_fetch: float = 0.0
    _last_analysis_fetch: float = 0.0
    _last_analysis_trade_ts: float = 0.0
    _last_trade_ts_by_symbol: dict[str, float] = field(default_factory=dict)
    _place_band_miss_log_ts: dict[str, float] = field(default_factory=dict)
    # One Signal-feed push per VBR signal_id (1m confirm)
    _pushed_signal_ids: set[str] = field(default_factory=set)
    # Serialize instant place from concurrent watchlist scan
    _instant_place_lock: asyncio.Lock | None = None
    # Legacy Reg arm slot (unused on VBR path; cleared in analyze_symbol)
    _armed_signals: dict[str, Any] = field(default_factory=dict)
    # Durable place ledger: symbol -> signal_id -> placed_at (hard one-place by default)
    _consumed_signals: dict[str, dict[str, float]] = field(default_factory=dict)
    _consumed_loaded: bool = False
    _last_watchlist_refresh: float = 0.0
    _last_trail_manage: float = 0.0
    _trail_last_amend: dict[str, float] = field(default_factory=dict)
    # Binance public REST pacing (top-100 scan must not 418 the droplet IP)
    _binance_ban_until: float = 0.0
    _public_call_lock: asyncio.Lock | None = None
    _last_public_call_ts: float = 0.0
    _kline_cache: dict[str, tuple[float, list[Any]]] = field(default_factory=dict)
    _kline_cache_ttl_sec: float = 8.0  # fallback; prefer _kline_ttl_for(interval)
    _watchlist_scan_offset: int = 0
    _watchlist_scan_busy: bool = False
    _last_scan_ms: float = 0.0
    _last_scan_pairs: int = 0

    def _get_public_lock(self) -> asyncio.Lock:
        if self._public_call_lock is None:
            self._public_call_lock = asyncio.Lock()
        return self._public_call_lock

    @staticmethod
    def _kline_ttl_for(interval: str) -> float:
        """Longer TTL on slow TFs — top-100 scan must not refetch 1h every batch."""
        iv = str(interval or "").strip().lower()
        if iv in {"1m", "3m"}:
            return 2.5
        if iv in {"5m"}:
            return 8.0
        if iv in {"15m"}:
            return 20.0
        if iv in {"30m"}:
            return 35.0
        if iv in {"1h", "2h", "4h"}:
            return 45.0
        return 8.0

    def _get_chart_focus_lock(self) -> asyncio.Lock:
        if self._chart_focus_lock is None:
            self._chart_focus_lock = asyncio.Lock()
        return self._chart_focus_lock

    def chart_snapshot(self, symbol: str | None = None) -> dict[str, Any]:
        """Chart payload only when candle buffer matches the requested focus pair."""
        sym = str(symbol or self.controls.symbol or "").upper()
        interval = str(self.controls.interval or "1h")
        candles = list(self.candles[-180:])
        if (
            str(self._chart_candles_symbol or "").upper() != sym
            or str(self._chart_candles_interval or "") != interval
        ):
            candles = []
        return {
            "symbol": sym,
            "interval": interval,
            "source": self.controls.chart_source,
            "candles": candles,
            "markers": self._markers(sym),
        }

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
        from futures_ai_bot.config import load_settings

        max_pos = int(getattr(load_settings(), "max_simultaneous_positions", 5) or 5)
        return {
            "type": "state",
            "ts": time.time(),
            "controls": self.controls.as_dict(),
            "last_price": self.last_price,
            "mark_price": self.mark_price,
            "market": dict(self.market),
            "account": dict(self.account_summary),
            "analysis": self.slim_analysis_payload(self.analysis, full=True),
            "analyses": self.analyses_for_clients(),
            "analysis_history": list(self.analysis_history)[-20:],
            "api_keys": api_key_status().as_dict(),
            "signals": list(self.signals)[-30:],
            "activities": list(self.activities)[-50:],
            "open_trades": list(self.open_trades),
            "closed_trades": list(self.closed_trades)[-100:],
            "open_orders": list(self.open_orders)[-50:],
            "exchange_positions": list(self.exchange_positions),
            "chart": self.chart_snapshot(self.controls.symbol),
            "position_overlay": self.position_overlay(self.controls.symbol),
            "session_stats": self.session_trade_stats(),
            "scan": {
                "ms": round(float(self._last_scan_ms or 0), 0),
                "pairs": int(self._last_scan_pairs or 0),
            },
            "safety": {
                "kill_switch": self.controls.kill_switch,
                "live_default_off": True,
                "withdrawals_must_stay_off": True,
                "auto_pairs": list(self.controls.watchlist),
                "max_positions": max_pos,
                "honesty": (
                    "No profitability promise. Auto signal-only on watchlist. "
                    "Fees scale with notional (margin×leverage); max 5 concurrent."
                ),
            },
        }

    @staticmethod
    def _break_time_from_signal_id(signal_id: Any) -> float | None:
        """Parse ``BUY:vbr_break:<break>`` or ``…:vbr_break:<break>:1m:<confirm>``."""
        sid = str(signal_id or "").strip()
        if ":vbr_break:" not in sid:
            return None
        try:
            # SIDE:vbr_break:BREAK[:1m:CONFIRM]
            parts = sid.split(":")
            idx = parts.index("vbr_break")
            return float(parts[idx + 1])
        except (ValueError, IndexError):
            return None

    def _entry_marker_time(self, trade: dict[str, Any], analysis: dict[str, Any]) -> float | None:
        """Pin ENTRY arrow to the break candle — never a late restart/sync clock."""
        for key in ("signal_time", "break_time", "confirm_time"):
            raw = trade.get(key)
            if raw is not None:
                try:
                    t = float(raw)
                    if t > 0:
                        return t
                except (TypeError, ValueError):
                    pass
        sid = trade.get("signal_id") or (trade.get("consume") or {}).get("signal_id")
        parsed = self._break_time_from_signal_id(sid)
        if parsed:
            return parsed
        vbr = (analysis or {}).get("vbr") or {}
        for key in ("confirm_time", "break_time"):
            raw = vbr.get(key)
            if raw is not None:
                try:
                    t = float(raw)
                    if t > 0:
                        return t
                except (TypeError, ValueError):
                    pass
        # Consumed ledger: newest sid for this symbol
        self.ensure_consumed_loaded()
        sym = str(trade.get("symbol") or "").upper()
        bucket = (self._consumed_signals or {}).get(sym) or {}
        if bucket:
            best_sid, best_ts = max(bucket.items(), key=lambda kv: float(kv[1] or 0))
            parsed = self._break_time_from_signal_id(best_sid)
            if parsed:
                return parsed
            if best_ts and float(best_ts) > 0:
                return float(best_ts)
        try:
            opened = float(trade.get("opened_at") or 0)
        except (TypeError, ValueError):
            opened = 0.0
        return opened if opened > 0 else None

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
                    "time": self._entry_marker_time(t, analysis),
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
        # VBR markers only (CHoCH removed)
        for vm in list(analysis.get("chart_markers") or []):
            kind = str(vm.get("kind") or "vbr")
            if kind == "choch":
                continue
            side = (
                vm.get("side")
                or (analysis.get("vbr") or {}).get("side")
                or "BUY"
            )
            price = (
                vm.get("price")
                or vm.get("level")
                or analysis.get("mark")
                or analysis.get("last")
                or self.last_price
            )
            marks.append(
                {
                    "time": vm.get("time"),
                    "price": price,
                    "side": side,
                    "kind": kind,
                    "symbol": sym,
                    "label": vm.get("text") or "VBR",
                    "shape": vm.get("shape"),
                    "color": vm.get("color"),
                    "position": vm.get("position"),
                    "text": vm.get("text") or "",
                    "structure_label": vm.get("structure_label"),
                }
            )
        if analysis.get("decision"):
            d = analysis["decision"]
            # Do not paint a fresh SIGNAL arrow on the latest candle — that looks like
            # a new entry without retest. Pin to VBR ENTRY/retest time, or skip if ENTRY exists.
            has_entry_marker = any(
                str(vm.get("text") or "").upper() == "ENTRY"
                for vm in list(analysis.get("chart_markers") or [])
            )
            if d.get("ok") and has_entry_marker:
                pass  # ENTRY marker already shows the place candle
            else:
                vbr = analysis.get("vbr") or {}
                sig_t = (
                    vbr.get("confirm_time")
                    or vbr.get("retest_time")
                    or vbr.get("break_time")
                    or analysis.get("ts")
                )
                marks.append(
                    {
                        "time": sig_t,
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

    def session_trade_stats(self) -> dict[str, Any]:
        """VIP session averages from closed book + open unrealized."""
        closed = list(self.closed_trades)[-100:]
        wins: list[float] = []
        losses: list[float] = []
        for t in closed:
            entry = float(t.get("entry_price") or 0)
            exit_px = float(t.get("exit_price") or 0)
            qty = float(t.get("quantity") or 0)
            side = str(t.get("side") or "").upper()
            if entry <= 0 or exit_px <= 0 or qty <= 0:
                continue
            # Drop phantom book rows (e.g. focus-pair mark used as alt exit)
            ratio = exit_px / entry
            if ratio > 2.0 or ratio < 0.5:
                continue
            if side == "BUY":
                pnl = (exit_px - entry) * qty
            else:
                pnl = (entry - exit_px) * qty
            if pnl >= 0:
                wins.append(pnl)
            else:
                losses.append(pnl)
        open_upnl = 0.0
        for p in self.exchange_positions:
            open_upnl += float(p.get("unrealized_pnl") or 0)
        for t in self.open_trades:
            if any(
                str(p.get("symbol") or "").upper() == str(t.get("symbol") or "").upper()
                for p in self.exchange_positions
            ):
                continue
            entry = float(t.get("entry_price") or 0)
            qty = float(t.get("quantity") or 0)
            side = str(t.get("side") or "").upper()
            mark = float(
                (self.analyses.get(str(t.get("symbol") or "").upper()) or {}).get("mark")
                or self.mark_price
                or 0
            )
            if entry > 0 and qty > 0 and mark > 0:
                open_upnl += (mark - entry) * qty if side == "BUY" else (entry - mark) * qty
        n = len(wins) + len(losses)
        return {
            "closed_count": n,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(100.0 * len(wins) / n, 1) if n else None,
            "avg_win_usdt": round(sum(wins) / len(wins), 4) if wins else None,
            "avg_loss_usdt": round(sum(losses) / len(losses), 4) if losses else None,
            "realized_sum_usdt": round(sum(wins) + sum(losses), 4),
            "open_count": len(self.exchange_positions) or len(self.open_trades),
            "open_upnl_usdt": round(open_upnl, 4),
            "honesty": "Fee-net exchange income may differ slightly from this book estimate.",
        }

    def position_overlay(self, symbol: str | None = None) -> dict[str, Any] | None:
        """VIP chart HUD payload for the focus pair (entry/SL/TP/PnL/status)."""
        sym = str(symbol or self.controls.symbol or "").upper()
        trade = next(
            (t for t in self.open_trades if str(t.get("symbol") or "").upper() == sym),
            None,
        )
        ex = next(
            (p for p in self.exchange_positions if str(p.get("symbol") or "").upper() == sym),
            None,
        )
        if not trade and not ex:
            return None
        side = str((trade or {}).get("side") or (ex or {}).get("side") or "").upper()
        entry = float((trade or {}).get("entry_price") or (ex or {}).get("entry_price") or 0)
        qty = float((trade or {}).get("quantity") or (ex or {}).get("size") or 0)
        mark = float(
            (ex or {}).get("mark_price")
            or (self.analyses.get(sym) or {}).get("mark")
            or self.mark_price
            or 0
        )
        sl = float((trade or {}).get("sl") or 0) or None
        tp = (trade or {}).get("tp")
        tp_f = float(tp) if tp not in (None, "", 0, 0.0) else None
        # Prefer live algo triggers when present
        for o in self.open_orders:
            if str(o.get("symbol") or "").upper() != sym:
                continue
            ot = str(o.get("orderType") or o.get("type") or "").upper()
            trig = float(o.get("triggerPrice") or o.get("stopPrice") or 0)
            if trig <= 0:
                continue
            if ot in {"STOP_MARKET", "STOP"}:
                sl = trig
            if ot in {"TAKE_PROFIT_MARKET", "TAKE_PROFIT"}:
                tp_f = trig
        upnl = float((ex or {}).get("unrealized_pnl") or 0)
        if ex is None and entry > 0 and qty > 0 and mark > 0:
            upnl = (mark - entry) * qty if side == "BUY" else (entry - mark) * qty
        pnl_pct = None
        if entry > 0 and mark > 0:
            pnl_pct = ((mark - entry) / entry * 100.0) if side == "BUY" else ((entry - mark) / entry * 100.0)
        init_sl = float((trade or {}).get("initial_sl") or sl or 0) or None
        risk = None
        r_now = None
        if init_sl and entry > 0:
            risk = (entry - init_sl) if side == "BUY" else (init_sl - entry)
            if risk and risk > 0 and mark > 0:
                r_now = ((mark - entry) / risk) if side == "BUY" else ((entry - mark) / risk)
        status = str((trade or {}).get("trail_status") or "OPEN")
        return {
            "symbol": sym,
            "side": side,
            "entry": entry,
            "mark": mark,
            "quantity": qty,
            "sl": sl,
            "tp": tp_f,
            "upnl_usdt": round(upnl, 4),
            "pnl_pct": round(pnl_pct, 3) if pnl_pct is not None else None,
            "r_multiple": round(r_now, 3) if r_now is not None else None,
            "status": status,
            "exit_mode": (trade or {}).get("exit_mode") or "vbr_structure_exits",
            "opened_at": (trade or {}).get("opened_at"),
            "initial_sl": init_sl,
            "strong": bool((trade or {}).get("trail_strong")),
        }

    @staticmethod
    def _slim_vbr(vbr: dict[str, Any] | None) -> dict[str, Any]:
        """Keep pipeline/chart essentials; drop bulky candle-derived arrays."""
        src = dict(vbr or {})
        keep = {
            "ok",
            "state",
            "side",
            "reason",
            "rejects",
            "notes",
            "score",
            "level",
            "zone_low",
            "zone_high",
            "break_time",
            "break_volume_ratio",
            "confirm_time",
            "confirm_tf",
            "signal_id",
            "sl",
            "tp",
            "r_multiple",
            "atr",
            "htf_ok",
            "structure_tf",
            "resistance_level",
            "support_level",
            "chart_lines",
            "markers",
        }
        out = {k: src[k] for k in keep if k in src}
        # Cap markers (pair strip / miss tabs don't need dozens of history marks)
        marks = list(out.get("markers") or [])
        if len(marks) > 12:
            out["markers"] = marks[-12:]
        return out

    def slim_analysis_payload(
        self, payload: dict[str, Any] | None, *, full: bool = False
    ) -> dict[str, Any]:
        """WS/API strip view — whitelist fields so top-100 stays under ~100KB."""
        src = dict(payload or {})
        keys = (
            "ts",
            "symbol",
            "status",
            "why",
            "strategy",
            "bias",
            "mark",
            "last",
            "decision",
            "vbr",
            "mtf_trend",
            "high_reversal",
            "human_entry",
            "signal_invert",
            "chart_analysis",
            "trend_bias_15m",
            "trend_bias_30m",
            "signal_ready",
            "place_ready",
            "why_place",
            "why_reject",
            "confirmation_character",
            "direction_character",
            "consume",
            "structure_tf",
            "confirm_tf",
            "entry_confirm_tf",
            "htf_tf",
            "smart_exits",
        )
        out = {k: src[k] for k in keys if k in src}
        if isinstance(out.get("vbr"), dict):
            out["vbr"] = self._slim_vbr(out["vbr"])
        # Strip nested bulk from gates
        for gate_key in ("high_reversal", "human_entry", "mtf_trend"):
            g = out.get(gate_key)
            if not isinstance(g, dict):
                continue
            g = dict(g)
            met = dict(g.get("metrics") or {})
            slim_met: dict[str, Any] = {}
            for mk in ("dist_pct", "pull_atr", "extension_pct", "range_pos_pct", "rsi"):
                if mk in met:
                    slim_met[mk] = met[mk]
            if isinstance(met.get("rsi"), dict) and "rsi" in met["rsi"]:
                slim_met["rsi"] = met["rsi"]["rsi"]
            if isinstance(met.get("range"), dict) and "range_pos_pct" in met["range"]:
                slim_met["range_pos_pct"] = met["range"]["range_pos_pct"]
            if isinstance(met.get("extension"), dict) and "extension_pct" in met["extension"]:
                slim_met["extension_pct"] = met["extension"]["extension_pct"]
            if "metrics" in g:
                g["metrics"] = slim_met
            # Drop bulky detail blobs on strip view
            g.pop("tf_a_detail", None)
            g.pop("tf_b_detail", None)
            out[gate_key] = g
        if full:
            tl = dict(src.get("trend_lines") or {})
            out["trend_lines"] = {
                "ema_a": (tl.get("ema_a") or [])[-3:],
                "ema_b": (tl.get("ema_b") or [])[-3:],
            }
        else:
            out["trend_lines"] = {"ema_a": [], "ema_b": []}
        return out

    def analyses_for_clients(self) -> dict[str, dict[str, Any]]:
        focus = str(self.controls.symbol or "").upper()
        out: dict[str, dict[str, Any]] = {}
        for sym, payload in (self.analyses or {}).items():
            if not isinstance(payload, dict):
                continue
            out[sym] = self.slim_analysis_payload(
                payload, full=(str(sym).upper() == focus)
            )
        return out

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
                    self._chart_candles_symbol = ""
                    self._chart_candles_interval = ""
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
                self.candles = []
                self._chart_candles_symbol = ""
                self._chart_candles_interval = ""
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

    async def refresh_market(self, symbol: str | None = None) -> None:
        sym = str(symbol or self.controls.symbol or "").upper()
        try:
            ticker = await asyncio.to_thread(self._public.ticker_24hr, sym)
            prem = await asyncio.to_thread(self._public.premium_index, sym)
            # Focus may have moved while REST was in flight — do not overwrite
            if str(self.controls.symbol or "").upper() != sym:
                return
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

    async def refresh_klines(
        self, symbol: str | None = None, interval: str | None = None
    ) -> bool:
        """Fetch klines for focus pair. Returns False if superseded or failed."""
        if self.controls.chart_source != "live":
            return False
        sym = str(symbol or self.controls.symbol or "").upper()
        iv = str(interval or self.controls.interval or "1h")
        try:
            rows = await self._paced_public_klines(sym, iv, limit=99)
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
            # Another pair click may have won while we waited on Binance
            if str(self.controls.symbol or "").upper() != sym:
                return False
            if str(self.controls.interval or "") != iv:
                return False
            if candles:
                self.candles = candles
                self._chart_candles_symbol = sym
                self._chart_candles_interval = iv
                self.last_price = float(candles[-1]["close"])
                self._last_kline_fetch = time.time()
                return True
            return False
        except Exception as exc:  # noqa: BLE001
            await self.log_activity(f"kline_refresh_error: {exc}", level="warn")
            return False

    async def apply_chart_focus(self, patch: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        """Atomically set chart focus and return matching live candles for that pair."""
        async with self._get_chart_focus_lock():
            ctrl = await self.update_controls(patch)
            want_sym = str(ctrl.symbol or "").upper()
            want_iv = str(ctrl.interval or "1h")
            ok = await self.refresh_klines(want_sym, want_iv)
            if str(self.controls.symbol or "").upper() == want_sym:
                await self.refresh_market(want_sym)
                try:
                    await self.refresh_analysis(want_sym)
                except Exception as exc:  # noqa: BLE001
                    await self.log_activity(f"chart_focus_analysis_error: {exc}", level="warn")
            snap = self.chart_snapshot(want_sym)
            if not ok and not snap.get("candles"):
                # One retry if focus still ours (transient empty / race)
                if str(self.controls.symbol or "").upper() == want_sym:
                    await self.refresh_klines(want_sym, want_iv)
                    snap = self.chart_snapshot(want_sym)
            await self.broadcast({"type": "chart", "chart": snap, "symbol": want_sym})
            return ctrl, snap

    async def _analyze_smart_symbol(self, sym: str) -> dict[str, Any]:
        """Lean smart pullback: 15m structure → EMA/swing zone → 1m = place."""
        from futures_ai_bot.analysis.consumed_signals import (
            block_remaining_sec,
            hard_blocked_ids,
            hard_one_place_per_signal,
            placed_at_for,
            replace_cooldown_sec,
            soft_consumed_ids,
        )
        from futures_ai_bot.analysis.decision import TradeDecision
        from futures_ai_bot.analysis.smart_pullback import evaluate_smart_pullback
        from futures_ai_bot.config import load_settings

        settings = load_settings()
        sym_u = str(sym or "").upper()
        trend_tf = str(getattr(settings, "smart_trend_tf", "15m") or "15m")
        rows_tr, rows_1m = await asyncio.gather(
            self._paced_public_klines(sym_u, trend_tf, limit=99),
            self._paced_public_klines(sym_u, "1m", limit=99),
        )
        candles_tr = parse_kline_rows(rows_tr)
        candles_1m = parse_kline_rows(rows_1m)
        setup = evaluate_smart_pullback(
            candles_trend=candles_tr,
            candles_1m=candles_1m,
            trend_tf=trend_tf,
            ema_len=int(getattr(settings, "smart_ema_len", 21) or 21),
            zone_pct=float(getattr(settings, "smart_zone_pct", 0.55) or 0.55),
            min_pull_atr=float(getattr(settings, "smart_min_pull_atr", 0.30) or 0.30),
            signal_max_age_sec=float(
                getattr(settings, "smart_signal_max_age_sec", 90) or 90
            ),
            rsi_hot=float(getattr(settings, "smart_rsi_hot", 72) or 72),
            rsi_cold=float(getattr(settings, "smart_rsi_cold", 28) or 28),
        )
        mark = float(setup.mark or 0) or (
            float((candles_1m[-1] or {}).get("close") or 0) if candles_1m else 0.0
        )
        sl = tp = None
        if setup.ok and setup.side in {"BUY", "SELL"} and mark > 0:
            sl_pct = max(0.1, float(self.controls.stop_loss_pct)) / 100.0
            tp_pct = max(0.1, float(self.controls.take_profit_pct)) / 100.0
            if setup.side == "BUY":
                sl = round(mark * (1.0 - sl_pct), 8)
                tp = round(mark * (1.0 + tp_pct), 8)
            else:
                sl = round(mark * (1.0 + sl_pct), 8)
                tp = round(mark * (1.0 - tp_pct), 8)

        decision = TradeDecision(
            ok=bool(setup.ok),
            side=setup.side if setup.side in {"BUY", "SELL"} else None,
            score=float(setup.score or 0),
            tier="take" if setup.ok else "watch",
            reason=str(setup.reason),
            rejects=tuple(setup.rejects),
            soft_notes=tuple(setup.notes),
            mtf_reason="smart_pullback",
            breakdown={
                "smart": float(setup.score or 0),
                "dist_pct": setup.dist_pct,
                "pull_atr": setup.pull_atr,
                "rsi": setup.rsi,
            },
        )

        now_ts = time.time()
        self.ensure_consumed_loaded()
        hard_mode = bool(
            getattr(settings, "hard_one_place_per_signal", True) and hard_one_place_per_signal()
        )
        live_sid = setup.signal_id
        hard_ids = hard_blocked_ids(
            self._consumed_signals, symbol=sym_u, now=now_ts, hard_one_place=hard_mode
        )
        soft_ids = soft_consumed_ids(
            self._consumed_signals, symbol=sym_u, now=now_ts, hard_one_place=hard_mode
        )
        consume_meta: dict[str, Any] = {
            "cooldown_sec": replace_cooldown_sec(),
            "hard_one_place": hard_mode,
            "signal_id": live_sid,
            "hard_blocked": bool(live_sid and live_sid in hard_ids),
            "soft_recheck": bool(live_sid and live_sid in soft_ids),
        }
        placed_at = placed_at_for(self._consumed_signals, sym_u, live_sid)
        if placed_at is not None:
            consume_meta["placed_at"] = placed_at
            consume_meta["block_remaining_sec"] = round(
                block_remaining_sec(
                    placed_at=placed_at, now=now_ts, hard_one_place=hard_mode
                ),
                1,
            )
        if decision.ok and live_sid and live_sid in hard_ids:
            from dataclasses import replace as dc_replace

            decision = dc_replace(
                decision,
                ok=False,
                reason="signal_already_placed",
                tier="reject",
                rejects=tuple(
                    dict.fromkeys(
                        ["signal_already_placed", "one_place_per_signal", *list(decision.rejects)]
                    )
                ),
            )
            consume_meta["gate"] = "signal_already_placed"

        level = {
            "price": setup.level_px,
            "kind": setup.level_kind or "level",
            "time": int(setup.confirm_time or now_ts),
            "structure_label": (setup.level_kind or "LVL").upper(),
        }
        vbr_compat = {
            "ok": decision.ok,
            "state": "ENTRY_SIGNAL" if decision.ok else "WATCH",
            "side": decision.side,
            "reason": decision.reason,
            "rejects": list(decision.rejects),
            "notes": list(decision.soft_notes),
            "score": decision.score,
            "level": level if setup.level_px else None,
            "confirm_time": setup.confirm_time,
            "confirm_tf": "1m",
            "signal_id": live_sid,
            "sl": sl,
            "tp": tp,
            "markers": list(setup.markers),
            "chart_lines": {
                "level": (
                    [{"time": int(now_ts) - 3600, "value": setup.level_px}, {"time": int(now_ts), "value": setup.level_px}]
                    if setup.level_px
                    else []
                )
            },
        }
        chart_analysis = {
            "mode": "smart_pullback",
            "scan": "deep",
            "entry_style": "smart_pullback",
            "bias_15m": setup.bias,
            "bias_30m": "—",
            "structure_15m": setup.structure,
            "structure_30m": "—",
            "human_ok": True if decision.ok else (False if setup.side else None),
            "human_reason": decision.reason,
            "human_zone_pct": float(getattr(settings, "smart_zone_pct", 0.55) or 0.55),
            "rsi": setup.rsi,
            "lines": {
                "zone_hi": round(float(setup.level_px) * 1.0055, 10) if setup.level_px else None,
                "zone_lo": round(float(setup.level_px) * 0.9945, 10) if setup.level_px else None,
                "level": setup.level_px,
                "guard_15m": setup.ema,
            },
        }
        why_place = None
        why_reject = None
        if decision.ok:
            why_place = (
                f"{decision.side} SMART {setup.structure or setup.bias} — "
                f"{(setup.level_kind or 'lvl').upper()}@{setup.level_px}; "
                f"1m@{setup.confirm_time}; SL={sl}; TP={tp}; score {decision.score:.1f}"
            )
        else:
            why_reject = (
                f"No trade: {decision.reason}; bias={setup.bias}; "
                f"dist={setup.dist_pct}; pull={setup.pull_atr}; "
                f"rejects={list(decision.rejects)}"
            )

        payload: dict[str, Any] = {
            "ts": now_ts,
            "symbol": sym_u,
            "status": "ok",
            "strategy": "smart",
            "bias": setup.bias or "neutral",
            "mtf_agreed": decision.ok,
            "mtf_reason": "smart_pullback",
            "decision": decision.as_dict(),
            "vbr": vbr_compat,
            "smart": setup.as_dict(),
            "mtf_trend": {
                "enabled": True,
                "active": True,
                "mode": "structure",
                "tf_a": trend_tf,
                "bias_a": setup.bias,
                "reason": "smart_single_tf_trend",
                "scan": "deep",
            },
            "human_entry": {
                "enabled": True,
                "ok": setup.ok or None,
                "reason": setup.reason,
                "metrics": {
                    "dist_pct": setup.dist_pct,
                    "pull_atr": setup.pull_atr,
                },
            },
            "high_reversal": {
                "enabled": True,
                "ok": None if setup.rsi is None else (setup.reason not in {"smart_rsi_hot", "smart_rsi_cold"}),
                "reason": "smart_rsi_inline",
                "metrics": {"rsi": setup.rsi},
            },
            "signal_invert": {"enabled": False, "inverted": False},
            "chart_analysis": chart_analysis,
            "trend_bias_15m": setup.bias,
            "trend_bias_30m": "—",
            "trend_lines": {"ema_a": [], "ema_b": []},
            "consume": consume_meta,
            "signal_ready": bool(decision.ok),
            "place_ready": bool(decision.ok),
            "why_place": why_place,
            "why_reject": why_reject,
            "mark": mark,
            "last": mark,
            "smart_exits": (
                {
                    "ok": True,
                    "sl": sl,
                    "tp": tp,
                    "reason": "fixed_pct_exits",
                    "tp_source": "fixed_pct",
                }
                if sl is not None and tp is not None
                else None
            ),
            "chart_markers": list(setup.markers),
            "chart_hint_interval": trend_tf,
        }
        # Signal feed only when truly place-ready (no pre-gate fake signals)
        if decision.ok and decision.side in {"BUY", "SELL"} and live_sid:
            sid_key = f"{sym_u}:{live_sid}"
            if sid_key not in self._pushed_signal_ids:
                self._pushed_signal_ids.add(sid_key)
                await self.push_signal(
                    {
                        "symbol": sym_u,
                        "side": decision.side,
                        "score": decision.score,
                        "reason": decision.reason,
                        "why": why_place,
                        "structure": setup.structure or setup.bias,
                        "tf": f"{trend_tf}+1m",
                        "breakdown": decision.breakdown,
                        "signal_id": live_sid,
                        "signal_ready": True,
                        "place_ready": True,
                        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )
        return payload

    async def analyze_symbol(self, sym: str) -> dict[str, Any]:
        """Route: smart pullback (default) or legacy VBR stack."""
        from futures_ai_bot.config import load_settings

        settings = load_settings()
        if str(getattr(settings, "signal_strategy", "smart") or "smart").lower() == "smart":
            return await self._analyze_smart_symbol(sym)

        from futures_ai_bot.analysis.breakout_retest import compute_breakout_retest
        from futures_ai_bot.analysis.consumed_signals import (
            block_remaining_sec,
            hard_blocked_ids,
            hard_one_place_per_signal,
            placed_at_for,
            replace_cooldown_sec,
            soft_consumed_ids,
        )
        from futures_ai_bot.analysis.decision import decide_from_vbr

        tf_struct = settings.vbr_structure_timeframe or "1h"
        tf_confirm = settings.vbr_confirm_timeframe or "1h"
        tf_htf = settings.vbr_htf_timeframe or "1h"
        sym_u = str(sym or "").upper()
        is_focus = sym_u == str(self.controls.symbol or "").upper()
        prev_analysis = dict(self.analyses.get(sym_u) or {})

        # Same TF (all 1h) → one REST call, reuse candles (avoids 3× rate burn).
        # Distinct TFs fetch in parallel.
        uniq_tfs = list(dict.fromkeys([tf_struct, tf_confirm, tf_htf]))
        tf_rows = await asyncio.gather(
            *[self._paced_public_klines(sym_u, tf, limit=99) for tf in uniq_tfs]
        )
        rows_by_tf = {tf: rows for tf, rows in zip(uniq_tfs, tf_rows)}
        candles_s = parse_kline_rows(rows_by_tf[tf_struct])
        candles_c = parse_kline_rows(rows_by_tf[tf_confirm])
        candles_h = parse_kline_rows(rows_by_tf[tf_htf])
        if len(candles_s) < 30:
            return {"ts": time.time(), "symbol": sym_u, "status": "warming", "why": "need_more_candles"}

        # CHoCH totally removed — place is VBR HH/LL + vol only
        require_hh_ll = bool(getattr(settings, "vbr_require_hh_ll", True))
        choch_overlay: dict[str, Any] = {
            "chart_only": True,
            "place_path": False,
            "disabled": True,
            "markers": [],
            "levels": [],
            "events": [],
            "active": None,
        }

        human_on = bool(getattr(settings, "vbr_human_entry", True))
        human_zone_pct = float(getattr(settings, "vbr_human_zone_pct", 0.8) or 0.8)
        vbr = compute_breakout_retest(
            candles_s,
            candles_c,
            candles_h,
            structure_tf=tf_struct,
            confirm_tf=tf_confirm,
            htf_tf=tf_htf,
            pivot_n=int(settings.vbr_pivot_n),
            level_lookback=int(settings.vbr_level_lookback),
            vol_mult=float(settings.vbr_volume_mult),
            zone_atr_k=float(settings.vbr_zone_atr_k),
            max_wait_bars=int(settings.vbr_max_wait_bars),
            late_pump_atr=float(settings.vbr_late_pump_atr),
            min_break_atr=float(settings.vbr_min_break_atr),
            min_swing_atr=float(getattr(settings, "vbr_min_swing_atr", 1.0)),
            level_mode=str(getattr(settings, "vbr_level_mode", "extreme") or "extreme"),
            allow_break_entry=(
                False
                if human_on
                else bool(getattr(settings, "vbr_allow_break_entry", True))
            ),
            allow_retest_entry=bool(getattr(settings, "vbr_allow_retest_entry", True)),
            break_entry_max_age_bars=int(getattr(settings, "vbr_break_entry_max_age_bars", 2)),
            break_sl_atr=float(getattr(settings, "vbr_break_sl_atr", 0.15)),
            entry_zone_atr=float(getattr(settings, "vbr_entry_zone_atr", 0.45)),
            max_chase_pct=max(
                0.0005,
                float(getattr(settings, "vbr_max_chase_pct", 0.05) or 0.05) / 100.0,
            ),
            max_risk_atr=float(getattr(settings, "vbr_max_risk_atr", 0.75)),
            max_risk_pct=_vbr_max_risk_pct(settings, self.controls),
            rr_tp=float(settings.rr_tp),
            atr_length=int(settings.smart_sl_atr_length),
            require_htf=bool(settings.vbr_require_htf),
            require_hh_ll=bool(getattr(settings, "vbr_require_hh_ll", True)),
            # Soft fail so pullback into HH/LL zone doesn't kill the setup
            fail_through_pct=human_zone_pct if human_on else 0.0,
        )
        # Break + retouch both confirm on 1m strong candle → place instantly
        require_1m = bool(getattr(settings, "vbr_require_1m_entry", True))
        entry_tf = str(getattr(settings, "vbr_entry_confirm_tf", "1m") or "1m")
        retouch_tf = str(getattr(settings, "vbr_retouch_confirm_tf", "1m") or "1m")
        require_place_band = bool(getattr(settings, "vbr_require_place_band", False))
        place_pct = (
            max(0.0005, float(getattr(settings, "vbr_max_chase_pct", 0.05) or 0.05) / 100.0)
            if require_place_band
            else 0.0
        )
        # Human pullback needs a wider place window than one 60s candle
        sig_age = float(getattr(settings, "signal_max_age_sec", 60) or 60)
        if human_on:
            sig_age = max(sig_age, 120.0)
            if int(getattr(settings, "signal_max_age_sec", 60) or 60) < 120:
                from dataclasses import replace as _dc_age

                settings = _dc_age(settings, signal_max_age_sec=120)
        armed_entry = bool(
            require_1m
            and vbr.side in {"BUY", "SELL"}
            and (
                vbr.ok
                or vbr.break_time is not None
                or vbr.state in {"BREAK_WATCH", "RETEST_TOUCH", "ENTRY_SIGNAL"}
                or str(vbr.reason or "")
                in {"signal_1m_expired", "waiting_1m_strong", "waiting_pullback_to_level"}
            )
        )
        candles_1m: list[Any] = []
        if armed_entry:
            if retouch_tf != entry_tf:
                rows_1m, rows_rt = await asyncio.gather(
                    self._paced_public_klines(sym_u, entry_tf, limit=99),
                    self._paced_public_klines(sym_u, retouch_tf, limit=99),
                )
                candles_1m = parse_kline_rows(rows_1m)
                candles_retouch = parse_kline_rows(rows_rt)
            else:
                rows_1m = await self._paced_public_klines(sym_u, entry_tf, limit=99)
                candles_1m = parse_kline_rows(rows_1m)
                candles_retouch = candles_1m
            from futures_ai_bot.analysis.vbr_1m_entry import apply_1m_entry_gate

            mark_1m = float((candles_1m[-1] or {}).get("close") or 0) if candles_1m else 0.0
            vbr = apply_1m_entry_gate(
                vbr,
                candles_1m,
                candles_retouch=candles_retouch,
                enabled=True,
                min_body_frac=float(getattr(settings, "vbr_1m_body_frac", 0.55)),
                retouch_body_frac=float(getattr(settings, "vbr_retouch_body_frac", 0.45)),
                lookback_retouch=6 if human_on else 3,
                break_tf=entry_tf,
                retouch_tf=retouch_tf,
                retouch_touch_pct=max(
                    0.0015,
                    float(getattr(settings, "vbr_retouch_touch_pct", 0.4) or 0.4) / 100.0,
                ),
                max_place_pct=place_pct,
                signal_max_age_sec=sig_age,
                human_mode=human_on,
                human_zone_pct=human_zone_pct,
                mark=mark_1m or None,
            )
        # Idle watchlist pairs: 1h VBR only (skip 15m/30m/5m). Focus + armed stay deep.
        # Rotate ~20% idle through deep each ~45s so 15m/30m bias stays warm.
        idle_reasons = {
            "vbr_waiting_break",
            "vbr_waiting_hh_ll",
            "vbr_retest_failed",
            "vbr_setup_invalidated",
            "vbr_retest_timeout",
        }
        has_trend_cache = bool(
            prev_analysis.get("mtf_trend") or prev_analysis.get("trend_bias_15m")
        )
        rotate_deep = (abs(hash(sym_u)) + int(time.time() // 45)) % 5 == 0
        need_deep = bool(
            is_focus
            or armed_entry
            or vbr.ok
            or str(vbr.reason or "") not in idle_reasons
            or not has_trend_cache
            or rotate_deep
        )
        # Fixed % exits (user: SL 0.7% / TP 1.2%) as soon as 1m signal is ok
        mark_px_pre = float((candles_s[-1] or {}).get("close") or 0)
        level_px_pre = float((vbr.level or {}).get("price") or 0)
        in_place_pre = True
        if require_place_band and level_px_pre > 0 and mark_px_pre > 0 and place_pct > 0:
            in_place_pre = (
                level_px_pre * (1.0 - place_pct)
                <= mark_px_pre
                <= level_px_pre * (1.0 + place_pct)
            )
        if (
            not bool(getattr(settings, "vbr_structure_exits", False))
            and vbr.ok
            and vbr.side in {"BUY", "SELL"}
            and in_place_pre
        ):
            from dataclasses import replace as dc_replace

            sl_pct = max(0.1, float(self.controls.stop_loss_pct)) / 100.0
            tp_pct = max(0.1, float(self.controls.take_profit_pct)) / 100.0
            if mark_px_pre > 0:
                if vbr.side == "BUY":
                    sl_px = mark_px_pre * (1.0 - sl_pct)
                    tp_px = mark_px_pre * (1.0 + tp_pct)
                else:
                    sl_px = mark_px_pre * (1.0 + sl_pct)
                    tp_px = mark_px_pre * (1.0 - tp_pct)
                vbr = dc_replace(
                    vbr,
                    sl=round(sl_px, 8),
                    tp=round(tp_px, 8),
                    r_multiple=round(tp_pct / sl_pct, 3),
                    risk_pct=round(sl_pct * 100.0, 3),
                    notes=tuple(vbr.notes)
                    + (f"fixed_sl={sl_pct * 100:.2f}%", f"fixed_tp={tp_pct * 100:.2f}%"),
                )
        # Force CHoCH off even if env still set
        if bool(getattr(settings, "vbr_require_choch", False)):
            from dataclasses import replace as _dc_rep

            settings = _dc_rep(settings, vbr_require_choch=False)
        decision = decide_from_vbr(
            vbr, settings=settings, choch_overlay=None, now_ts=time.time()
        )

        now_ts = time.time()
        mark = float(candles_s[-1].get("close") or 0)
        level_px_gate = float((vbr.level or {}).get("price") or 0)

        # Chart + place: 15m ∧ 30m sticky structure trend (EMA overlay only)
        require_mtf_trend = bool(getattr(settings, "vbr_require_mtf_trend", True))
        trend_tf_a = str(getattr(settings, "vbr_trend_tf_a", "15m") or "15m")
        trend_tf_b = str(getattr(settings, "vbr_trend_tf_b", "30m") or "30m")
        trend_mode = str(getattr(settings, "vbr_trend_mode", "structure") or "structure")
        trend_ema_len = int(getattr(settings, "vbr_trend_ema_len", 50))
        trend_slope_bars = int(getattr(settings, "vbr_trend_slope_bars", 5))
        trend_pivot_n = int(getattr(settings, "vbr_trend_pivot_n", 3))
        trend_min_break_pct = float(getattr(settings, "vbr_trend_min_break_pct", 0.15))
        from futures_ai_bot.analysis.mtf_trend import (
            ema_series_points,
            mtf_trend_allows,
            tf_trend,
        )

        candles_trend_a: list[Any] = []
        candles_trend_b: list[Any] = []
        trend_lines: dict[str, Any] = {"ema_a": [], "ema_b": []}
        if need_deep:
            rows_trend_a, rows_trend_b = await asyncio.gather(
                self._paced_public_klines(sym_u, trend_tf_a, limit=99),
                self._paced_public_klines(sym_u, trend_tf_b, limit=99),
            )
            candles_trend_a = parse_kline_rows(rows_trend_a)
            candles_trend_b = parse_kline_rows(rows_trend_b)
            tf_trend_a = tf_trend(
                candles_trend_a,
                timeframe=trend_tf_a,
                mode=trend_mode,
                ema_len=trend_ema_len,
                slope_bars=trend_slope_bars,
                pivot_n=trend_pivot_n,
                min_break_pct=trend_min_break_pct,
            )
            tf_trend_b = tf_trend(
                candles_trend_b,
                timeframe=trend_tf_b,
                mode=trend_mode,
                ema_len=trend_ema_len,
                slope_bars=trend_slope_bars,
                pivot_n=trend_pivot_n,
                min_break_pct=trend_min_break_pct,
            )
            trend_lines = {
                "ema_a": ema_series_points(candles_trend_a, ema_len=trend_ema_len),
                "ema_b": ema_series_points(candles_trend_b, ema_len=trend_ema_len),
            }
            mtf_trend_meta = {
                "enabled": require_mtf_trend,
                "active": True,
                "mode": trend_mode,
                "tf_a": trend_tf_a,
                "tf_b": trend_tf_b,
                "ema_len": trend_ema_len,
                "pivot_n": trend_pivot_n,
                "min_break_pct": trend_min_break_pct,
                "bias_a": tf_trend_a.bias,
                "bias_b": tf_trend_b.bias,
                "tf_a_detail": tf_trend_a.as_dict(),
                "tf_b_detail": tf_trend_b.as_dict(),
                "reason": "sticky_structure_trend",
            }
        else:
            # Reuse last deep trend so pair strip stays populated without 2× REST
            prev_mtf = dict(prev_analysis.get("mtf_trend") or {})
            prev_ca = dict(prev_analysis.get("chart_analysis") or {})

            class _TrendStub:
                __slots__ = ("bias", "structure", "guard")

                def __init__(self, bias: str, structure: str, guard: Any) -> None:
                    self.bias = bias
                    self.structure = structure
                    self.guard = guard

                def as_dict(self) -> dict[str, Any]:
                    return {
                        "bias": self.bias,
                        "structure": self.structure,
                        "guard": self.guard,
                    }

            bias_a = (
                prev_ca.get("bias_15m")
                or prev_analysis.get("trend_bias_15m")
                or prev_mtf.get("bias_a")
                or "—"
            )
            bias_b = (
                prev_ca.get("bias_30m")
                or prev_analysis.get("trend_bias_30m")
                or prev_mtf.get("bias_b")
                or "—"
            )
            tf_trend_a = _TrendStub(
                str(bias_a),
                str(prev_ca.get("structure_15m") or "—"),
                prev_ca.get("guard_15m"),
            )
            tf_trend_b = _TrendStub(
                str(bias_b),
                str(prev_ca.get("structure_30m") or "—"),
                prev_ca.get("guard_30m"),
            )
            mtf_trend_meta = {
                "enabled": require_mtf_trend,
                "active": False,
                "mode": trend_mode,
                "tf_a": trend_tf_a,
                "tf_b": trend_tf_b,
                "ema_len": trend_ema_len,
                "pivot_n": trend_pivot_n,
                "min_break_pct": trend_min_break_pct,
                "bias_a": tf_trend_a.bias,
                "bias_b": tf_trend_b.bias,
                "tf_a_detail": tf_trend_a.as_dict(),
                "tf_b_detail": tf_trend_b.as_dict(),
                "reason": "idle_cached_trend",
                "scan": "light",
            }
        # 1m VBR confirm = Signal + place (MTF still a place gate when enabled).
        signal_ready = bool(decision.ok and decision.side in {"BUY", "SELL"})
        signal_side = decision.side
        signal_score = float(decision.score or 0.0)
        signal_reason = str(decision.reason or "")
        signal_breakdown = dict(decision.breakdown or {})

        if require_mtf_trend and decision.ok and decision.side in {"BUY", "SELL"}:
            gate = mtf_trend_allows(
                decision.side,  # type: ignore[arg-type]
                candles_a=candles_trend_a,
                candles_b=candles_trend_b,
                tf_a=trend_tf_a,
                tf_b=trend_tf_b,
                ema_len=trend_ema_len,
                slope_bars=trend_slope_bars,
                mode=trend_mode,
                pivot_n=trend_pivot_n,
                min_break_pct=trend_min_break_pct,
            )
            mtf_trend_meta.update(
                {
                    "tf_a_name": trend_tf_a,
                    "tf_b_name": trend_tf_b,
                    **gate.as_dict(),
                }
            )
            if not gate.ok:
                from dataclasses import replace as dc_replace

                decision = dc_replace(
                    decision,
                    ok=False,
                    reason=str(gate.reason),
                    tier="watch",
                    rejects=tuple(
                        dict.fromkeys([*list(gate.rejects), *list(decision.rejects)])
                    ),
                    soft_notes=tuple(
                        dict.fromkeys(
                            [
                                *list(decision.soft_notes),
                                *list(gate.notes),
                                "signal_1m_ok",
                                "mtf_trend_block",
                            ]
                        )
                    ),
                )

        # Human pullback + high-reversal (shared 5m) — place like a patient trader
        extension_meta: dict[str, Any] = {"enabled": True, "ok": None, "reason": "idle"}
        human_meta: dict[str, Any] = {
            "enabled": bool(getattr(settings, "vbr_human_entry", True)),
            "ok": None,
            "reason": "idle",
        }
        max_ext_pct = float(getattr(settings, "vbr_max_extension_pct", 0.25) or 0.25)
        side_hr = (
            decision.side
            if decision.side in {"BUY", "SELL"}
            else (vbr.side if vbr.side in {"BUY", "SELL"} else None)
        )
        candles_5m: list[Any] = []
        if (
            need_deep
            and side_hr in {"BUY", "SELL"}
            and level_px_gate > 0
            and mark > 0
        ):
            rows_5m = await self._paced_public_klines(sym_u, "5m", limit=80)
            candles_5m = parse_kline_rows(rows_5m)

            if bool(getattr(settings, "vbr_human_entry", True)):
                from futures_ai_bot.analysis.human_entry import evaluate_human_pullback

                human_gate = evaluate_human_pullback(
                    side=side_hr,  # type: ignore[arg-type]
                    mark=mark,
                    level_px=level_px_gate,
                    candles=candles_5m,
                    atr_length=int(settings.anti_chase_atr_length),
                    lookback=int(getattr(settings, "vbr_human_lookback", 24) or 24),
                    min_pullback_atr=float(
                        getattr(settings, "vbr_human_pullback_atr", 0.35) or 0.35
                    ),
                    max_level_dist_pct=float(
                        getattr(settings, "vbr_human_zone_pct", 0.8) or 0.8
                    ),
                )
                human_meta = {"enabled": True, "side": side_hr, **human_gate.as_dict()}
                if decision.ok and not human_gate.ok:
                    from dataclasses import replace as dc_replace

                    decision = dc_replace(
                        decision,
                        ok=False,
                        reason=str(human_gate.reason),
                        tier="watch",
                        rejects=tuple(
                            dict.fromkeys(
                                [*list(human_gate.rejects), *list(decision.rejects)]
                            )
                        ),
                        soft_notes=tuple(
                            dict.fromkeys(
                                [
                                    *list(decision.soft_notes),
                                    *list(human_gate.notes),
                                    "signal_1m_ok",
                                    "human_pullback_wait",
                                ]
                            )
                        ),
                    )

            from futures_ai_bot.analysis.vbr_extension import vbr_high_reversal_gate

            ext_gate = vbr_high_reversal_gate(
                side=side_hr,  # type: ignore[arg-type]
                mark=mark,
                level_px=level_px_gate,
                candles_5m=candles_5m,
                max_extension_pct=max_ext_pct,
                range_lookback=int(getattr(settings, "vbr_range_lookback", 20) or 20),
                range_top_pct=float(
                    getattr(settings, "vbr_range_extreme_pct", 15.0) or 15.0
                ),
                rsi_hot=float(getattr(settings, "vbr_rsi_hot", 70.0) or 70.0),
                rsi_cold=float(getattr(settings, "vbr_rsi_cold", 30.0) or 30.0),
                require_anti_chase=bool(
                    getattr(settings, "vbr_require_anti_chase", True)
                ),
                anti_chase_kwargs={
                    "atr_length": int(settings.anti_chase_atr_length),
                    "atr_stretch": float(settings.anti_chase_atr_stretch),
                    "adverse_atr_stretch": float(settings.anti_chase_adverse_atr_stretch),
                    "consecutive_bars": int(settings.anti_chase_consecutive_bars),
                    "volume_climax_mult": float(settings.anti_chase_volume_climax_mult),
                    "rsi_length": int(settings.anti_chase_rsi_length),
                    "rsi_hot": float(getattr(settings, "vbr_rsi_hot", 70.0) or 70.0),
                    "rsi_cold": float(getattr(settings, "vbr_rsi_cold", 30.0) or 30.0),
                    "rsi_cool_buy_max": float(settings.anti_chase_rsi_cool_buy_max),
                    "rsi_cool_sell_min": float(settings.anti_chase_rsi_cool_sell_min),
                    "pullback_atr": float(settings.anti_chase_pullback_atr),
                    "near_base_atr": float(settings.anti_chase_near_base_atr),
                    "near_extreme_atr": float(settings.anti_chase_near_extreme_atr),
                    "lookback": int(settings.anti_chase_lookback),
                },
            )
            extension_meta = {
                "enabled": True,
                "side": side_hr,
                **ext_gate.as_dict(),
            }
            # Only hard-block when a live place decision was otherwise ready
            if decision.ok and not ext_gate.ok:
                from dataclasses import replace as dc_replace

                decision = dc_replace(
                    decision,
                    ok=False,
                    reason=str(ext_gate.reason),
                    tier="watch",
                    rejects=tuple(
                        dict.fromkeys(
                            [*list(ext_gate.rejects), *list(decision.rejects)]
                        )
                    ),
                    soft_notes=tuple(
                        dict.fromkeys(
                            [
                                *list(decision.soft_notes),
                                *list(ext_gate.notes),
                                "signal_1m_ok",
                                "high_reversal_block",
                            ]
                        )
                    ),
                    cool_down=(ext_gate.metrics or {}).get("cool_down") or {},
                )

        # Chart-facing analysis pack (sticky trend + human pullback + high-reversal)
        ext_cap_buy = (
            round(level_px_gate * (1.0 + max_ext_pct / 100.0), 10)
            if level_px_gate > 0
            else None
        )
        ext_cap_sell = (
            round(level_px_gate * (1.0 - max_ext_pct / 100.0), 10)
            if level_px_gate > 0
            else None
        )
        human_zone = float(getattr(settings, "vbr_human_zone_pct", 0.8) or 0.8)
        chart_analysis: dict[str, Any] = {
            "mode": trend_mode,
            "scan": "deep" if need_deep else "light",
            "entry_style": "human_pullback"
            if bool(getattr(settings, "vbr_human_entry", True))
            else "instant_1m",
            "bias_15m": tf_trend_a.bias,
            "bias_30m": tf_trend_b.bias,
            "structure_15m": tf_trend_a.structure,
            "structure_30m": tf_trend_b.structure,
            "guard_15m": tf_trend_a.guard,
            "guard_30m": tf_trend_b.guard,
            "human_ok": human_meta.get("ok"),
            "human_reason": human_meta.get("reason"),
            "high_reversal_ok": extension_meta.get("ok"),
            "high_reversal_reason": extension_meta.get("reason"),
            "rsi": ((extension_meta.get("metrics") or {}).get("rsi") or {}).get("rsi"),
            "range_pos_pct": ((extension_meta.get("metrics") or {}).get("range") or {}).get(
                "range_pos_pct"
            ),
            "extension_pct": ((extension_meta.get("metrics") or {}).get("extension") or {}).get(
                "extension_pct"
            ),
            "max_extension_pct": max_ext_pct,
            "human_zone_pct": human_zone,
            "lines": {
                "ext_cap_buy": ext_cap_buy,
                "ext_cap_sell": ext_cap_sell,
                "zone_hi": round(level_px_gate * (1.0 + human_zone / 100.0), 10)
                if level_px_gate > 0
                else None,
                "zone_lo": round(level_px_gate * (1.0 - human_zone / 100.0), 10)
                if level_px_gate > 0
                else None,
                "guard_15m": tf_trend_a.guard,
                "guard_30m": tf_trend_b.guard,
                "level": level_px_gate if level_px_gate > 0 else None,
            },
        }

        # Optional legacy ±% place band (OFF by default — instant place on 1m)
        if (
            require_place_band
            and place_pct > 0
            and decision.ok
            and level_px_gate > 0
            and mark > 0
        ):
            lo_gate = level_px_gate * (1.0 - place_pct)
            hi_gate = level_px_gate * (1.0 + place_pct)
            if mark < lo_gate or mark > hi_gate:
                from dataclasses import replace as dc_replace

                dist_pct = abs(mark - level_px_gate) / level_px_gate * 100.0
                decision = dc_replace(
                    decision,
                    ok=False,
                    reason="waiting_place_zone",
                    tier="watch",
                    rejects=tuple(
                        dict.fromkeys(
                            [
                                "waiting_place_zone",
                                "need_vbr_level_price",
                                "place_when_in_0.05pct_band",
                                *list(decision.rejects),
                            ]
                        )
                    ),
                    soft_notes=tuple(
                        dict.fromkeys(
                            [
                                *list(decision.soft_notes),
                                "signal_1m_ok",
                                "waiting_place_zone",
                                f"place_dist_pct={dist_pct:.3f}",
                            ]
                        )
                    ),
                )

        self.ensure_consumed_loaded()
        hard_mode = bool(
            getattr(settings, "hard_one_place_per_signal", True) and hard_one_place_per_signal()
        )
        hard_ids = hard_blocked_ids(
            self._consumed_signals, symbol=sym, now=now_ts, hard_one_place=hard_mode
        )
        soft_ids = soft_consumed_ids(
            self._consumed_signals, symbol=sym, now=now_ts, hard_one_place=hard_mode
        )
        live_sid = vbr.signal_id
        # Clear legacy Reg arms — VBR does not use them
        self._armed_signals.pop(sym, None)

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

        if decision.ok and live_sid and live_sid in hard_ids:
            from dataclasses import replace as dc_replace

            decision = dc_replace(
                decision,
                ok=False,
                reason="signal_already_placed",
                tier="reject",
                rejects=tuple(
                    dict.fromkeys(
                        ["signal_already_placed", "one_place_per_signal", *list(decision.rejects)]
                    )
                ),
            )
            consume_meta["gate"] = "signal_already_placed"

        # Invert place/signal side only (analysis gates already ran on raw side).
        # BUY setup → SELL trade; SELL setup → BUY trade. SL%/TP% unchanged.
        invert_meta: dict[str, Any] = {
            "enabled": bool(getattr(settings, "invert_signal_side", True)),
            "inverted": False,
        }
        if bool(getattr(settings, "invert_signal_side", True)) and decision.side in {
            "BUY",
            "SELL",
        }:
            from dataclasses import replace as dc_replace

            from futures_ai_bot.analysis.signal_invert import invert_place_side

            raw_side = decision.side
            inv = invert_place_side(
                raw_side=raw_side,
                mark=mark,
                stop_loss_pct=float(self.controls.stop_loss_pct),
                take_profit_pct=float(self.controls.take_profit_pct),
                signal_id=live_sid,
            )
            invert_meta = {**inv, "enabled": True}
            if inv.get("ok"):
                decision = dc_replace(
                    decision,
                    side=inv["side"],  # type: ignore[arg-type]
                    soft_notes=tuple(
                        dict.fromkeys(
                            [
                                *list(decision.soft_notes),
                                *list(inv.get("notes") or ()),
                                "signal_side_inverted",
                            ]
                        )
                    ),
                )
                signal_side = inv["side"]
                # Keep consume on raw live_sid; show place id as flipped
                consume_meta["raw_side"] = raw_side
                consume_meta["place_side"] = inv["side"]
                consume_meta["place_signal_id"] = inv.get("signal_id")
                if inv.get("sl") is not None and inv.get("tp") is not None:
                    vbr = dc_replace(
                        vbr,
                        side=inv["side"],  # type: ignore[arg-type]
                        sl=inv["sl"],
                        tp=inv["tp"],
                        notes=tuple(vbr.notes)
                        + tuple(inv.get("notes") or ())
                        + (
                            f"fixed_sl={float(self.controls.stop_loss_pct):g}%",
                            f"fixed_tp={float(self.controls.take_profit_pct):g}%",
                        ),
                    )

        if str(decision.reason or "") == "waiting_place_zone":
            consume_meta["gate"] = "wait_place_in_band"
            consume_meta["hard_blocked"] = False
            consume_meta["signal_armed"] = True
        if signal_ready:
            consume_meta["signal_ready"] = True
            consume_meta["place_ready"] = bool(decision.ok)
        state = vbr.state
        level = vbr.level or {}
        struct_lab = str(level.get("structure_label") or "").upper()
        level_txt = (
            (
                f"{struct_lab or level.get('kind', 'level')}"
                f"@{float(level.get('price') or 0):.6g}"
            )
            if level
            else "no level"
        )
        vol_txt = (
            f"vol×{vbr.break_volume_ratio:.2f}"
            if vbr.break_volume_ratio is not None
            else "vol—"
        )
        ctf = str(vbr.confirm_tf or "")
        entry_1m_txt = (
            f"{ctf}@{int(vbr.confirm_time)}"
            if vbr.confirm_time and ctf
            else (
                f"{entry_tf} wait" if require_1m else "entry-tf off"
            )
        )
        inv_note = ""
        if invert_meta.get("inverted") and invert_meta.get("raw_side"):
            inv_note = f" inverted←{invert_meta.get('raw_side')}"
            chart_analysis["inverted"] = True
            chart_analysis["raw_side"] = invert_meta.get("raw_side")
            chart_analysis["place_side"] = invert_meta.get("side")
        if decision.ok:
            why_place = (
                f"{decision.side}{inv_note} VBR {state} — {level_txt}; break+{vol_txt}; "
                f"HH/LL; {entry_1m_txt}; SL={vbr.sl}; TP={vbr.tp}; score {decision.score:.1f}"
            )
            why_reject = None
        else:
            why_place = None
            why_reject = (
                f"No trade: {decision.reason}; state={state}; {level_txt}; "
                f"{vol_txt}; {entry_1m_txt}; rejects={list(decision.rejects)}; "
                f"score={decision.score:.1f}"
            )

        # Always rebuild both-side HH↑ / LL↓ chart lines for UI (every VBR state).
        from futures_ai_bot.analysis.breakout_retest import (
            _dual_hh_ll_chart_lines,
            atr_wilder,
            find_resistance_level,
            find_support_level,
        )

        hh_lvl = vbr.resistance_level
        ll_lvl = vbr.support_level
        try:
            atr_ui = atr_wilder(candles_s, int(settings.smart_sl_atr_length))
            if hh_lvl is None:
                hh_lvl = find_resistance_level(
                    candles_s,
                    pivot_n=int(settings.vbr_pivot_n),
                    lookback=int(settings.vbr_level_lookback),
                    atr=atr_ui,
                    min_swing_atr=float(getattr(settings, "vbr_min_swing_atr", 1.0)),
                    mode=str(getattr(settings, "vbr_level_mode", "extreme") or "extreme"),
                    require_hh_ll=require_hh_ll,
                )
            if ll_lvl is None:
                ll_lvl = find_support_level(
                    candles_s,
                    pivot_n=int(settings.vbr_pivot_n),
                    lookback=int(settings.vbr_level_lookback),
                    atr=atr_ui,
                    min_swing_atr=float(getattr(settings, "vbr_min_swing_atr", 1.0)),
                    mode=str(getattr(settings, "vbr_level_mode", "extreme") or "extreme"),
                    require_hh_ll=require_hh_ll,
                )
            dual_lines = _dual_hh_ll_chart_lines(
                resistance=hh_lvl,
                support=ll_lvl,
                candles=candles_s,
                active=vbr.level if (vbr.break_time is not None) else None,
                atr=atr_ui,
                zone_atr_k=float(settings.vbr_zone_atr_k),
            )
        except Exception:  # noqa: BLE001
            dual_lines = dict(vbr.chart_lines or {})
            hh_lvl = hh_lvl or (vbr.resistance_level if vbr.resistance_level else None)
            ll_lvl = ll_lvl or (vbr.support_level if vbr.support_level else None)

        # Force HH/LL onto the snapshot so payload/API always expose both sides
        try:
            from dataclasses import replace as dc_replace

            vbr = dc_replace(
                vbr,
                resistance_level=hh_lvl,
                support_level=ll_lvl,
                chart_lines=dual_lines,
            )
        except Exception:  # noqa: BLE001
            pass

        lines = dual_lines or vbr.chart_lines or {}
        regression_lines = {
            "base": lines.get("level") or [],
            "up": lines.get("hh") or lines.get("zone_high") or [],
            "down": lines.get("ll") or lines.get("zone_low") or [],
        }
        empty_lines = {"base": [], "up": [], "down": []}

        smart_exits = None
        if vbr.sl is not None and vbr.tp is not None and mark > 0:
            smart_exits = {
                "ok": True,
                "sl": vbr.sl,
                "tp": vbr.tp,
                "r_multiple": vbr.r_multiple,
                "risk_pct": vbr.risk_pct,
                "reason": (
                    "fixed_pct_exits"
                    if not bool(getattr(settings, "vbr_structure_exits", False))
                    else "vbr_structure_exits"
                ),
                "tp_source": (
                    "fixed_pct"
                    if not bool(getattr(settings, "vbr_structure_exits", False))
                    else "vbr_rr"
                ),
            }

        payload: dict[str, Any] = {
            "ts": time.time(),
            "symbol": sym,
            "status": "ok",
            "strategy": "vbr",
            "bias": (
                "bullish"
                if decision.side == "BUY" or (decision.side is None and vbr.side == "BUY")
                else "bearish"
                if decision.side == "SELL" or (decision.side is None and vbr.side == "SELL")
                else "neutral"
            ),
            "mtf_agreed": decision.ok,
            "mtf_reason": "vbr_breakout_retest",
            "armed": None,
            "arm_event": state.lower(),
            "confirm_window_sec": 0,
            "signal_timeframes": [tf_struct, tf_confirm, tf_htf],
            "structure_tf": tf_struct,
            "confirm_tf": tf_confirm,
            "entry_confirm_tf": entry_tf if require_1m else None,
            "retouch_confirm_tf": retouch_tf if require_1m else None,
            "vbr_require_1m_entry": require_1m,
            "htf_tf": tf_htf,
            "regression_tf": None,
            "regression_confirm_tf": None,
            "regression_chart_only": False,
            "stochastic_tf": None,
            "direction_tf": tf_struct,
            "confirmation_tf": tf_confirm,
            "direction_character": state,
            "confirmation_character": vbr.reason,
            "htf": {"ok": vbr.htf_ok, "timeframe": tf_htf},
            "mtf_trend": mtf_trend_meta,
            "high_reversal": extension_meta,
            "human_entry": human_meta,
            "signal_invert": invert_meta,
            "chart_analysis": chart_analysis,
            "trend_lines": trend_lines,
            "tf_4h_character": None,
            "tf_reg_character": None,
            "tf_confirm_character": None,
            "trend_bias_15m": tf_trend_a.bias,
            "trend_bias_30m": tf_trend_b.bias,
            "last_event": {
                "event_type": state,
                "side": vbr.side,
                "level": level,
                "break_time": vbr.break_time,
                "retest_time": vbr.retest_time,
            },
            "events": [],
            "choch_overlay": choch_overlay,
            "choch_chart_only": True,
            "choch_disabled": True,
            "vbr_require_choch": False,
            "vbr": vbr.as_dict(),
            "vbr_levels": {
                "hh": (vbr.resistance_level or {}),
                "ll": (vbr.support_level or {}),
                "both_sides": True,
            },
            "regression": {},
            "regression_confirm": {},
            "regression_30m": {},
            "regression_by_tf": {},
            "regression_lines": regression_lines,
            "regression_lines_confirm": empty_lines,
            "regression_lines_30m": empty_lines,
            "reg_channel": {
                "hit": "vbr_break" if vbr.break_time else None,
                "signal": vbr.side,
                "counts": {},
                "slope_bias": None,
                "last_base": level.get("price"),
                "last_upper": vbr.zone_high,
                "last_lower": vbr.zone_low,
                "timeframe": tf_struct,
                "confirm_tf": tf_confirm,
                "confirm_mode": "vbr_retest",
                "confirm_zone": state,
                "confirm_zone_ok": decision.ok,
            },
            "stochastic": {},
            "stochastic_lines": {"k": [], "d": []},
            "cool_down": (
                ((extension_meta.get("metrics") or {}) if isinstance(extension_meta, dict) else {}).get(
                    "cool_down"
                )
                or {}
            ),
            "triple": decision.triple,
            "decision": decision.as_dict(),
            "consume": consume_meta,
            "signal_ready": bool(signal_ready),
            "place_ready": bool(decision.ok),
            "why_place": why_place,
            "why_reject": why_reject,
            "volume_ratio": vbr.break_volume_ratio,
            "mark": mark,
            "last": mark,
            "smart_exits": smart_exits,
            "chart_markers": list(vbr.markers or []),
            "chart_hint_interval": tf_struct,
        }
        # Signal feed = 1m confirm (not place-ready). Dedup by signal_id.
        if signal_ready and signal_side in {"BUY", "SELL"} and live_sid:
            sid_key = f"{sym}:{live_sid}"
            if sid_key not in self._pushed_signal_ids:
                self._pushed_signal_ids.add(sid_key)
                place_note = (
                    "place_ready"
                    if decision.ok
                    else str(decision.reason or "signal_1m_pending_gates")
                )
                await self.push_signal(
                    {
                        "symbol": sym,
                        "side": signal_side,
                        "score": signal_score,
                        "reason": signal_reason or decision.reason,
                        "why": (
                            why_place
                            or (
                                f"{signal_side} VBR 1m signal — {level_txt}; "
                                f"{vol_txt}; {entry_1m_txt}; {place_note}"
                            )
                        ),
                        "structure": state,
                        "tf": f"{tf_struct}+{entry_tf if require_1m else tf_confirm}",
                        "breakdown": signal_breakdown,
                        "signal_id": live_sid,
                        "signal_ready": True,
                        "place_ready": bool(decision.ok),
                        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )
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
                {
                    "type": "analysis",
                    "analysis": self.slim_analysis_payload(payload, full=True),
                    "analyses": self.analyses_for_clients(),
                }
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

    async def _paced_public_klines(self, sym: str, interval: str, *, limit: int = 99) -> list[Any]:
        """Pace public kline GETs with TF-aware TTL cache; honor IP ban cool-down.

        Slot spacing (~25ms) is reserved under the lock; HTTP runs outside so a
        concurrent burst can cover top-100 idle (1h-only) in a few seconds.
        limit default 99 → Binance weight 1 (120 was weight 2).
        """
        sym_u = str(sym or "").upper()
        # Cap limit at 99 for weight-1 GETs unless caller needs more
        lim = int(limit)
        if lim > 99:
            lim = 99
        key = f"{sym_u}:{interval}:{lim}"
        now = time.time()
        cached = self._kline_cache.get(key)
        ttl = self._kline_ttl_for(interval)
        if cached and (now - float(cached[0])) < float(ttl):
            return cached[1]
        if now < float(self._binance_ban_until or 0):
            wait = max(0.0, float(self._binance_ban_until) - now)
            raise RuntimeError(f"binance_ip_ban_wait:{wait:.0f}s")
        # Reserve a rate-limit slot, then fetch concurrently with other waiters
        async with self._get_public_lock():
            now = time.time()
            gap = now - float(self._last_public_call_ts or 0)
            min_gap = 0.025
            if gap < min_gap:
                await asyncio.sleep(min_gap - gap)
            self._last_public_call_ts = time.time()
        try:
            rows = await asyncio.to_thread(self._public.klines, sym_u, interval, limit=lim)
            if time.time() >= float(self._binance_ban_until or 0):
                self._binance_ban_until = 0.0
            self._kline_cache[key] = (time.time(), rows)
            # Bound cache size (100 pairs × a few TFs + focus)
            if len(self._kline_cache) > 500:
                oldest = sorted(self._kline_cache.items(), key=lambda kv: kv[1][0])[:100]
                for k, _ in oldest:
                    self._kline_cache.pop(k, None)
            return rows
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "http_418" in msg or "Way too many requests" in msg or "-1003" in msg:
                until = self._parse_binance_ban_until(msg)
                self._binance_ban_until = max(float(self._binance_ban_until or 0), until)
            raise

    @staticmethod
    def _parse_binance_ban_until(msg: str) -> float:
        """Extract ban-until ms from Binance -1003 body; fallback +10m."""
        import re

        m = re.search(r"banned until\s+(\d+)", msg or "", flags=re.I)
        if m:
            try:
                return max(time.time() + 5.0, float(m.group(1)) / 1000.0)
            except ValueError:
                pass
        return time.time() + 600.0

    async def refresh_watchlist_analysis(self) -> None:
        """Analyze full watchlist fast: idle=1h-only, armed/focus=deep TFs."""
        if self._watchlist_scan_busy:
            return
        now = time.time()
        if now < float(self._binance_ban_until or 0):
            wait = float(self._binance_ban_until) - now
            if int(wait) % 30 < 2:
                await self.log_activity(
                    f"Binance IP cool-down — skip scan {wait:.0f}s (was rate-limited)",
                    level="warn",
                )
            self._last_analysis_fetch = now
            return

        pairs = list(self.controls.watchlist) or list(DEFAULT_WATCHLIST)
        if not pairs:
            return
        self._watchlist_scan_busy = True
        t0 = time.time()
        try:
            # Full watchlist each pass (light idle path keeps REST cheap)
            batch = min(100, len(pairs))
            off = int(self._watchlist_scan_offset or 0) % len(pairs)
            chunk = [pairs[(off + i) % len(pairs)] for i in range(batch)]
            self._watchlist_scan_offset = (off + batch) % len(pairs)
            focus = str(self.controls.symbol or "").upper()
            if focus and focus not in chunk:
                chunk = [focus, *chunk[:-1]] if chunk else [focus]
            # Re-scan armed BREAK/ENTRY pairs every batch — catch 1m confirm in-window
            hot: list[str] = []
            for s, a in (self.analyses or {}).items():
                if not isinstance(a, dict):
                    continue
                st = str((a.get("vbr") or {}).get("state") or "")
                if st in {"BREAK_WATCH", "RETEST_TOUCH", "ENTRY_SIGNAL"} and s not in chunk:
                    hot.append(s)
            if hot:
                # Keep batch size; prioritize hot at front
                chunk = [*hot[:20], *[c for c in chunk if c not in hot]][:batch]

            sem = asyncio.Semaphore(10)

            async def _one(sym: str) -> tuple[str, dict[str, Any]]:
                async with sem:
                    if time.time() < float(self._binance_ban_until or 0):
                        return sym, {
                            "ts": time.time(),
                            "symbol": sym,
                            "status": "error",
                            "why": "binance_ip_ban_wait",
                        }
                    try:
                        payload = await self.analyze_symbol(sym)
                        self.analyses[sym] = payload
                        # Instant place on 1m confirm — don't wait for full batch
                        if (payload.get("decision") or {}).get("ok") or payload.get(
                            "place_ready"
                        ):
                            await self._place_signal_now(sym, payload)
                        return sym, payload
                    except Exception as exc:  # noqa: BLE001
                        msg = str(exc)[:220]
                        if "http_418" in msg or "binance_ip_ban_wait" in msg or "-1003" in msg:
                            until = self._parse_binance_ban_until(msg)
                            if "banned until" in msg.lower():
                                self._binance_ban_until = max(
                                    float(self._binance_ban_until or 0), until
                                )
                            elif "binance_ip_ban_wait" not in msg:
                                self._binance_ban_until = max(
                                    float(self._binance_ban_until or 0), until
                                )
                        return sym, {
                            "ts": time.time(),
                            "symbol": sym,
                            "status": "error",
                            "why": msg[:180],
                        }

            results = list(await asyncio.gather(*[_one(sym) for sym in chunk]))
            live_hits = 0
            light_n = 0
            for sym, payload in results:
                self.analyses[sym] = payload
                if (payload.get("decision") or {}).get("ok"):
                    live_hits += 1
                if (payload.get("mtf_trend") or {}).get("scan") == "light":
                    light_n += 1
            keep = set(pairs)
            for old in list(self.analyses.keys()):
                if old not in keep:
                    self.analyses.pop(old, None)
            if focus and focus in self.analyses:
                self.analysis = self.analyses[focus]
            elapsed_ms = (time.time() - t0) * 1000.0
            self._last_scan_ms = elapsed_ms
            self._last_scan_pairs = len(chunk)
            await self.broadcast(
                {
                    "type": "analysis",
                    "analysis": self.slim_analysis_payload(self.analysis, full=True),
                    "analyses": self.analyses_for_clients(),
                    "scan": {
                        "pairs": len(chunk),
                        "ms": round(elapsed_ms, 0),
                        "light": light_n,
                        "deep": max(0, len(chunk) - light_n),
                    },
                }
            )
            if elapsed_ms > 12000:
                await self.log_activity(
                    f"watchlist_scan {len(chunk)} pairs in {elapsed_ms:.0f}ms "
                    f"(light={light_n} deep={len(chunk) - light_n})",
                    level="warn",
                )
            # Catch any place-ready that missed the in-flight instant path
            if live_hits:
                await self.maybe_auto_trade_watchlist()
        finally:
            self._watchlist_scan_busy = False
            self._last_analysis_fetch = time.time()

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
            # Rebuild missing hub opens from exchange (survives process restart for trail/HUD)
            known = {str(t.get("symbol") or "").upper() for t in self.open_trades}
            algo_by_sym: dict[str, dict[str, float]] = {}
            for a in algos:
                s = str(a.get("symbol") or "").upper()
                if not s:
                    continue
                ot = str(a.get("orderType") or "").upper()
                trig = float(a.get("triggerPrice") or 0)
                if trig <= 0:
                    continue
                bucket = algo_by_sym.setdefault(s, {})
                if ot in {"STOP_MARKET", "STOP"}:
                    bucket["sl"] = trig
                if ot in {"TAKE_PROFIT_MARKET", "TAKE_PROFIT"}:
                    bucket["tp"] = trig
            self.ensure_consumed_loaded()
            for p in open_pos:
                s = str(p.get("symbol") or "").upper()
                if not s or s in known:
                    continue
                sl = float((algo_by_sym.get(s) or {}).get("sl") or 0) or None
                tp = float((algo_by_sym.get(s) or {}).get("tp") or 0) or None
                entry = float(p.get("entry_price") or 0)
                # Recover break/place time so chart ENTRY isn't pinned to "now"
                bucket = (self._consumed_signals or {}).get(s) or {}
                sid = None
                placed_at = None
                if bucket:
                    sid, placed_at = max(bucket.items(), key=lambda kv: float(kv[1] or 0))
                break_t = self._break_time_from_signal_id(sid)
                analysis = self.analyses.get(s) or {}
                vbr = analysis.get("vbr") or {}
                if break_t is None and vbr.get("break_time") is not None:
                    try:
                        break_t = float(vbr.get("break_time"))
                    except (TypeError, ValueError):
                        break_t = None
                opened_at = float(break_t or placed_at or time.time())
                self.open_trades.append(
                    {
                        "position_id": f"sync-{s}-{uuid.uuid4().hex[:6]}",
                        "symbol": s,
                        "side": p.get("side"),
                        "entry_price": entry,
                        "quantity": float(p.get("size") or 0),
                        "sl": sl,
                        "tp": tp,
                        "initial_sl": sl,
                        "trail_status": "OPEN",
                        "trail_strong": False,
                        "exit_mode": "synced_exchange",
                        "opened_at": opened_at,
                        "signal_time": break_t or placed_at,
                        "break_time": break_t,
                        "signal_id": sid,
                        "mode": "public_lead",
                        "reason": "exchange_sync",
                        "why": "Synced from exchange after restart",
                    }
                )
                known.add(s)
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
                    "orderType": a.get("orderType") or a.get("type"),
                    "price": a.get("triggerPrice"),
                    "triggerPrice": a.get("triggerPrice"),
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
                # Top-100 full pass (idle=light 1h; armed/focus=deep); ~1.2s between
                if (
                    self.controls.chart_source == "live"
                    and not self._watchlist_scan_busy
                    and now - self._last_analysis_fetch > 1.2
                ):
                    await self.refresh_watchlist_analysis()
                    await self.maybe_auto_trade_watchlist()
                if now - self._last_trail_manage > 20:
                    await self.maybe_manage_open_trails()
                    self._last_trail_manage = now

                await self.broadcast(
                    {
                        "type": "price",
                        "symbol": self.controls.symbol,
                        "price": self.last_price,
                        "mark_price": self.mark_price,
                        "market": self.market,
                        "analysis": self.slim_analysis_payload(self.analysis, full=True),
                        # Do NOT attach full analyses on 1Hz price ticks (~1MB) — kills UI
                        "scan": {
                            "ms": round(float(self._last_scan_ms or 0), 0),
                            "pairs": int(self._last_scan_pairs or 0),
                        },
                        "ts": time.time(),
                        "chart": self.chart_snapshot(self.controls.symbol),
                        "position_overlay": self.position_overlay(self.controls.symbol),
                        "session_stats": self.session_trade_stats(),
                        "open_trades": list(self.open_trades),
                        "account": self.account_summary,
                        "exchange_positions": self.exchange_positions,
                        "open_orders": self.open_orders,
                    }
                )

                # Paper SL/TP only — live/Lead exits are exchange algos (never use focus mark)
                still_open: list[dict[str, Any]] = []
                for t in self.open_trades:
                    mode = str(t.get("mode") or "").lower()
                    if mode in {"live", "public_lead"}:
                        still_open.append(t)
                        continue
                    side = t.get("side")
                    sl = float(t.get("sl") or 0)
                    # tp=None / 0 / exit_mode=opposite_signal → hold until flip signal
                    raw_tp = t.get("tp")
                    use_tp = bool(t.get("use_fixed_tp")) and raw_tp not in (None, "", 0, 0.0)
                    tp = float(raw_tp or 0) if use_tp else 0.0
                    hit = None
                    sym = str(t.get("symbol") or "").upper()
                    mark_sym = (self.analyses.get(sym) or {}).get("mark")
                    if mark_sym is None:
                        for p in self.exchange_positions:
                            if str(p.get("symbol") or "").upper() == sym:
                                mark_sym = p.get("mark_price")
                                break
                    if mark_sym is None:
                        # No same-symbol mark yet — skip (do not fall back to chart pair)
                        still_open.append(t)
                        continue
                    t_ref = float(mark_sym)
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

    async def maybe_manage_open_trails(self) -> None:
        """VIP dynamic exits: BE@1R then ATR/Chandelier trail when strong (amend algos)."""
        from futures_ai_bot.analysis.trail_exits import plan_trail_exit
        from futures_ai_bot.config import load_settings

        settings = load_settings()
        if not bool(getattr(settings, "trail_exits_enabled", True)):
            return
        if self.controls.kill_switch:
            return
        now = time.time()
        cool = float(settings.trail_amend_cooldown_sec)
        for trade in list(self.open_trades):
            sym = str(trade.get("symbol") or "").upper()
            side = str(trade.get("side") or "").upper()
            if side not in {"BUY", "SELL"} or not sym:
                continue
            last_am = float(self._trail_last_amend.get(sym) or 0)
            if now - last_am < cool:
                continue
            entry = float(trade.get("entry_price") or 0)
            sl = float(trade.get("sl") or 0)
            tp_raw = trade.get("tp")
            tp = float(tp_raw) if tp_raw not in (None, "", 0, 0.0) else None
            init_sl = float(trade.get("initial_sl") or sl or 0)
            if entry <= 0 or sl <= 0:
                continue
            mark = float(
                (self.analyses.get(sym) or {}).get("mark")
                or next(
                    (
                        float(p.get("mark_price") or 0)
                        for p in self.exchange_positions
                        if str(p.get("symbol") or "").upper() == sym
                    ),
                    0,
                )
                or self.mark_price
            )
            if mark <= 0:
                continue
            try:
                rows = await asyncio.to_thread(
                    self._public.klines, sym, settings.vbr_structure_timeframe or "1h", limit=80
                )
                candles = parse_kline_rows(rows)
            except Exception:
                candles = None
            plan = plan_trail_exit(
                side=side,  # type: ignore[arg-type]
                entry=entry,
                mark=mark,
                sl=sl,
                tp=tp,
                initial_sl=init_sl,
                candles=candles,
                opened_at=float(trade.get("opened_at") or 0) or None,
                be_at_r=float(settings.trail_be_at_r),
                be_buffer_r=float(settings.trail_be_buffer_r),
                stretch_atr=float(settings.trail_stretch_atr),
                atr_mult=float(settings.trail_atr_mult),
                atr_length=int(settings.smart_sl_atr_length),
                min_sl_move_pct=float(settings.trail_min_sl_move_pct),
                extend_tp=bool(settings.trail_extend_tp),
                rr_tp=float(settings.rr_tp),
            )
            trade["trail_status"] = plan.status
            trade["trail_strong"] = plan.strong
            trade["trail_r"] = plan.r_multiple_now
            if not plan.amend_sl and not plan.amend_tp:
                continue
            if self.controls.mode not in {"live", "public_lead"}:
                # Paper: just update local lines
                if plan.amend_sl and plan.new_sl is not None:
                    trade["sl"] = plan.new_sl
                if plan.amend_tp and plan.new_tp is not None:
                    trade["tp"] = plan.new_tp
                self._trail_last_amend[sym] = now
                await self.log_activity(
                    f"TRAIL paper {sym} {plan.status}: SL→{plan.new_sl} TP→{plan.new_tp} ({plan.reason})",
                    level="trade",
                    extra=plan.as_dict(),
                )
                continue
            # Live / Lead: cancel+replace algo triggers
            ok = await self._amend_live_exits(
                symbol=sym,
                side=side,
                new_sl=plan.new_sl if plan.amend_sl else sl,
                new_tp=plan.new_tp if plan.amend_tp else tp,
                amend_sl=plan.amend_sl,
                amend_tp=plan.amend_tp,
            )
            if ok:
                if plan.amend_sl and plan.new_sl is not None:
                    trade["sl"] = plan.new_sl
                if plan.amend_tp and plan.new_tp is not None:
                    trade["tp"] = plan.new_tp
                trade["exit_mode"] = f"trail:{plan.reason}"
                self._trail_last_amend[sym] = now
                await self.log_activity(
                    f"TRAIL live {sym} {plan.status}: SL→{trade.get('sl')} TP→{trade.get('tp')} "
                    f"R={plan.r_multiple_now} ({plan.reason})",
                    level="trade",
                    extra=plan.as_dict(),
                )

    async def _amend_live_exits(
        self,
        *,
        symbol: str,
        side: str,
        new_sl: float | None,
        new_tp: float | None,
        amend_sl: bool,
        amend_tp: bool,
    ) -> bool:
        from futures_ai_bot.market_data.binance_futures_public import BinanceFuturesPublicClient
        from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
        from futures_ai_bot.market_data.filters import round_to_step, symbol_filters

        key, secret = load_api_credentials()
        if not key or not secret:
            return False
        client = BinanceFuturesSignedClient(api_key=key, api_secret=secret)
        sym = symbol.upper()
        close_side = "SELL" if side.upper() == "BUY" else "BUY"
        try:
            info = BinanceFuturesPublicClient().exchange_info()
            tick = float(symbol_filters(info, sym)["tick_size"])
        except Exception:
            tick = 0.0001
        try:
            algos = await asyncio.to_thread(client.open_algo_orders, sym)
        except Exception as exc:  # noqa: BLE001
            await self.log_activity(f"trail list_algo {sym}: {exc}", level="warn")
            return False
        cancel_ids: list[Any] = []
        for a in algos:
            ot = str(a.get("orderType") or "").upper()
            aid = a.get("algoId")
            if aid is None:
                continue
            if amend_sl and ot in {"STOP_MARKET", "STOP"}:
                cancel_ids.append(aid)
            if amend_tp and ot in {"TAKE_PROFIT_MARKET", "TAKE_PROFIT"}:
                cancel_ids.append(aid)
        for aid in cancel_ids:
            try:
                await asyncio.to_thread(
                    lambda aid=aid: client.cancel_algo_order(symbol=sym, algo_id=aid)
                )
            except Exception as exc:  # noqa: BLE001
                await self.log_activity(f"trail cancel {sym} {aid}: {exc}", level="warn")
                return False
        try:
            if amend_sl and new_sl is not None:
                sl_px = round_to_step(float(new_sl), tick, mode="round")
                await asyncio.to_thread(
                    lambda: client.place_algo_conditional(
                        symbol=sym,
                        side=close_side,
                        order_type="STOP_MARKET",
                        trigger_price=float(sl_px),
                        quantity=None,
                        close_position=True,
                        client_algo_id=f"fab-tr-{uuid.uuid4().hex[:10]}-sl",
                    )
                )
            if amend_tp and new_tp is not None:
                tp_px = round_to_step(float(new_tp), tick, mode="round")
                await asyncio.to_thread(
                    lambda: client.place_algo_conditional(
                        symbol=sym,
                        side=close_side,
                        order_type="TAKE_PROFIT_MARKET",
                        trigger_price=float(tp_px),
                        quantity=None,
                        close_position=True,
                        client_algo_id=f"fab-tr-{uuid.uuid4().hex[:10]}-tp",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            await self.log_activity(f"trail place {sym}: {exc}", level="error")
            return False
        try:
            await self.refresh_account_readonly()
        except Exception:
            pass
        return True

    def _get_instant_place_lock(self) -> asyncio.Lock:
        if self._instant_place_lock is None:
            self._instant_place_lock = asyncio.Lock()
        return self._instant_place_lock

    async def _place_signal_now(
        self,
        sym: str,
        payload: dict[str, Any],
        *,
        now_ts: float | None = None,
    ) -> dict[str, Any] | None:
        """Place as soon as 1m confirm is place-ready (serialized, low latency)."""
        if not self.controls.trading_enabled or self.controls.kill_switch:
            return None
        if self.controls.mode not in {"paper", "live", "public_lead"}:
            return None
        d = payload.get("decision") or {}
        if not d.get("ok") and not payload.get("place_ready"):
            return None
        side = str(d.get("side") or "").upper()
        score = float(d.get("score") or 0)
        if side not in {"BUY", "SELL"} or score < 80:
            return None
        now = float(now_ts if now_ts is not None else time.time())
        # Hard: only place inside the same 1m candle window
        confirm_t = (payload.get("vbr") or {}).get("confirm_time")
        max_age = 60.0
        try:
            from futures_ai_bot.config import load_settings as _ls

            _s = _ls()
            if str(getattr(_s, "signal_strategy", "") or "").lower() == "smart":
                max_age = float(getattr(_s, "smart_signal_max_age_sec", 90) or 90)
            else:
                max_age = float(getattr(_s, "signal_max_age_sec", 60) or 60)
        except Exception:
            max_age = 60.0
        if confirm_t is None:
            return None
        age = now - float(confirm_t)
        if age > max_age:
            return None
        # Success cooldown only (fail clears stamp for immediate retry)
        last_ok = float(self._last_trade_ts_by_symbol.get(sym) or 0)
        if last_ok > 0 and (now - last_ok) < 90:
            return None

        async with self._get_instant_place_lock():
            now = time.time()
            last_ok = float(self._last_trade_ts_by_symbol.get(sym) or 0)
            if last_ok > 0 and (now - last_ok) < 90:
                return None
            existing = self._open_side_for_symbol(sym)
            if existing == side:
                return None
            structure = (
                (payload.get("last_event") or {}).get("event_type")
                or payload.get("bias")
                or "structure"
            )
            why = payload.get("why_place") or d.get("reason")
            t0 = time.perf_counter()
            if existing and existing != side:
                from futures_ai_bot.config import load_settings as _load_settings

                if bool(_load_settings().exit_on_opposite_signal):
                    await self.close_symbol_position(
                        symbol=sym, reason=f"signal_flip_to_{side}", exit_side=existing
                    )
            placed_ok = False
            result: dict[str, Any]
            if self.controls.mode in {"live", "public_lead"}:
                result = await self.place_live_trade(
                    side=side,
                    score=score,
                    structure=str(structure),
                    reason=str(d.get("reason") or "vbr_1m_instant"),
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
                    reason=str(d.get("reason") or "vbr_1m_instant"),
                    why=str(why or ""),
                    symbol=sym,
                    mark=float(payload.get("mark") or 0) or None,
                )
                placed_ok = bool(isinstance(result, dict) and result.get("ok"))
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if placed_ok:
                self._last_trade_ts_by_symbol[sym] = time.time()
                self._last_analysis_trade_ts = self._last_trade_ts_by_symbol[sym]
                from futures_ai_bot.analysis.consumed_signals import record_consumed

                self.ensure_consumed_loaded()
                sid = (payload.get("consume") or {}).get("signal_id")
                if not sid:
                    sid = (payload.get("vbr") or {}).get("signal_id")
                self._armed_signals.pop(sym, None)
                self._consumed_signals = record_consumed(
                    self._consumed_signals,
                    symbol=sym,
                    signal_id=str(sid) if sid else None,
                    placed_at=self._last_trade_ts_by_symbol[sym],
                )
                self.persist_consumed_signals()
                await self.log_activity(
                    f"instant_place {sym} {side} in {elapsed_ms:.0f}ms id={sid or '?'} "
                    "— 1m confirm → place (no ±0.05% wait)",
                    level="trade",
                    extra={
                        "symbol": sym,
                        "signal_id": sid,
                        "event": "instant_place",
                        "elapsed_ms": round(elapsed_ms, 1),
                        "hard_one_place": True,
                    },
                )
            else:
                # Clear so next scan can retry immediately
                self._last_trade_ts_by_symbol.pop(sym, None)
                await self.log_activity(
                    f"instant_place_fail {sym} {elapsed_ms:.0f}ms "
                    f"{(result or {}).get('reason')}",
                    level="warn",
                    extra={"symbol": sym, "elapsed_ms": round(elapsed_ms, 1), "result": result},
                )
            return result if isinstance(result, dict) else None

    async def maybe_auto_trade_watchlist(self) -> None:
        """Auto place when 1m VBR confirm is place-ready on any watchlist pair."""
        if not self.controls.trading_enabled or self.controls.kill_switch:
            return
        if self.controls.mode not in {"paper", "live", "public_lead"}:
            return
        now = time.time()
        for sym in list(self.controls.watchlist) or list(DEFAULT_WATCHLIST):
            payload = self.analyses.get(sym) or {}
            d = payload.get("decision") or {}
            if not d.get("ok") and not payload.get("place_ready"):
                continue
            await self._place_signal_now(sym, payload, now_ts=now)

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
                    "closed_trades": list(self.closed_trades)[-100:],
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
        # Optional legacy ±% place band (OFF by default)
        analysis_pre = self.analyses.get(sym) or {}
        vbr_pre = analysis_pre.get("vbr") or {}
        level_pre = float((vbr_pre.get("level") or {}).get("price") or 0)
        require_band = bool(getattr(load_settings(), "vbr_require_place_band", False))
        chase_pre = (
            max(0.0005, float(getattr(load_settings(), "vbr_max_chase_pct", 0.05) or 0.05) / 100.0)
            if require_band
            else 0.0
        )
        if require_band and chase_pre > 0 and level_pre > 0 and use_mark > 0:
            lo_pre = level_pre * (1.0 - chase_pre)
            hi_pre = level_pre * (1.0 + chase_pre)
            if use_mark < lo_pre or use_mark > hi_pre:
                dist_pct = abs(use_mark - level_pre) / level_pre * 100.0
                miss_key = f"place_band_miss:{sym}"
                if not hasattr(self, "_place_band_miss_log_ts") or self._place_band_miss_log_ts is None:
                    self._place_band_miss_log_ts = {}
                last_miss = float(self._place_band_miss_log_ts.get(miss_key) or 0)
                now_miss = time.time()
                if now_miss - last_miss >= 300:
                    self._place_band_miss_log_ts[miss_key] = now_miss
                    await self.log_activity(
                        f"{label} wait place zone — mark {use_mark:.6g} vs VBR "
                        f"{level_pre:.6g} ±{chase_pre * 100:.3f}% (dist {dist_pct:.3f}%)",
                        level="info",
                        extra={
                            "symbol": sym,
                            "mark": use_mark,
                            "vbr_level": level_pre,
                            "place_band_pct": chase_pre * 100.0,
                            "event": "vbr_level_price_miss",
                        },
                    )
                return {
                    "ok": False,
                    "reason": "vbr_level_price_miss",
                    "rejects": ["need_vbr_level_price", "waiting_place_zone"],
                    "vbr_level": level_pre,
                    "mark": use_mark,
                    "place_band_pct": chase_pre * 100.0,
                }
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
        analysis = self.analyses.get(sym) or {}
        vbr = analysis.get("vbr") or {}
        use_vbr_exits = bool(
            getattr(load_settings(), "vbr_structure_exits", False)
            and vbr.get("sl") is not None
            and vbr.get("tp") is not None
        )
        if use_vbr_exits:
            sl_override = float(vbr["sl"])
            tp_override = float(vbr["tp"])
            max_risk_usd = float(getattr(load_settings(), "vbr_max_risk_usdt", 0.55) or 0.55)
            sl_override, tp_override, risk_usd = _clamp_sl_tp_to_usdt_risk(
                side=str(side),
                entry=float(use_mark),
                sl=sl_override,
                tp=tp_override,
                qty=float(qty),
                max_risk_usdt=max_risk_usd,
                rr_tp=float(getattr(settings, "rr_tp", 1.5) or 1.5),
            )
            smart_plan = type("VbrExit", (), {})()  # lightweight namespace
            smart_plan.ok = True
            smart_plan.sl = sl_override
            smart_plan.tp = tp_override
            smart_plan.r_multiple = vbr.get("r_multiple")
            smart_plan.risk_usd = risk_usd
            smart_plan.reason = "vbr_structure_exits"
            smart_plan.notes = tuple(vbr.get("notes") or ()) + (f"risk_usd~{risk_usd:.2f}",)
            smart_plan.as_dict = lambda: {
                "ok": True,
                "sl": sl_override,
                "tp": tp_override,
                "r_multiple": vbr.get("r_multiple"),
                "risk_pct": (abs(float(use_mark) - float(sl_override)) / float(use_mark) * 100.0)
                if use_mark
                else vbr.get("risk_pct"),
                "risk_usd": risk_usd,
                "reason": "vbr_structure_exits",
            }
            use_smart = True  # force algo SL/TP prices path
            use_fixed_tp = False
        elif use_smart:
            from futures_ai_bot.analysis.smart_exits import compute_smart_sl_tp

            reg = analysis.get("regression") or analysis.get("reg_channel") or {}
            candles_for_sl = None
            try:
                tf_place = str(
                    analysis.get("structure_tf")
                    or analysis.get("regression_tf")
                    or "1h"
                )
                rows = await asyncio.to_thread(self._public.klines, sym, tf_place, limit=80)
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
                require_tp=True if (use_smart or use_vbr_exits) else use_fixed_tp,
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
        if use_vbr_exits and smart_plan is not None:
            # Prefer post-fill triggers from broker (true 1.5R from avg fill)
            sl = float(result.get("sl_trigger") or smart_plan.sl or 0)
            tp = float(result.get("tp_trigger") or smart_plan.tp or 0)
            if result.get("fill_price"):
                use_mark = float(result["fill_price"])
            exit_mode = "vbr_structure_exits"
        elif use_smart and smart_plan is not None:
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
            "initial_sl": sl,
            "trail_status": "OPEN",
            "trail_strong": False,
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
        payload = self.analyses.get(sym) or {}
        sid = (payload.get("consume") or {}).get("signal_id") or (payload.get("vbr") or {}).get(
            "signal_id"
        )
        break_t = self._break_time_from_signal_id(sid) or (payload.get("vbr") or {}).get(
            "break_time"
        )
        if sid:
            trade["signal_id"] = sid
        if break_t:
            trade["break_time"] = float(break_t)
            trade["signal_time"] = float(break_t)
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
        analysis = self.analyses.get(sym) or {}
        vbr = analysis.get("vbr") or {}
        level_px = float((vbr.get("level") or {}).get("price") or 0)
        require_band = bool(getattr(settings, "vbr_require_place_band", False))
        chase_pct = (
            max(0.0005, float(getattr(settings, "vbr_max_chase_pct", 0.05) or 0.05) / 100.0)
            if require_band
            else 0.0
        )
        if require_band and chase_pct > 0 and level_px > 0 and px > 0:
            lo = level_px * (1.0 - chase_pct)
            hi = level_px * (1.0 + chase_pct)
            if px < lo or px > hi:
                dist_pct = abs(px - level_px) / level_px * 100.0
                await self.log_activity(
                    f"Paper entry blocked — mark {px:.6g} outside VBR level "
                    f"{level_px:.6g} ±{chase_pct * 100:.3f}% (dist {dist_pct:.3f}%)",
                    level="warn",
                    extra={
                        "symbol": sym,
                        "mark": px,
                        "vbr_level": level_px,
                        "place_band_pct": chase_pct * 100.0,
                        "event": "vbr_level_price_miss",
                    },
                )
                return {
                    "ok": False,
                    "reason": "vbr_level_price_miss",
                    "rejects": ["need_vbr_level_price", "no_chase_past_hh_ll"],
                    "vbr_level": level_px,
                    "mark": px,
                    "place_band_pct": chase_pct * 100.0,
                }
        use_vbr_exits = bool(
            settings.vbr_structure_exits and vbr.get("sl") is not None and vbr.get("tp") is not None
        )
        use_smart = bool(settings.smart_sl_tp) and not use_vbr_exits
        use_fixed_tp = bool(settings.use_fixed_take_profit) and not use_smart and not use_vbr_exits
        smart_plan = None
        if use_vbr_exits:
            from futures_ai_bot.execution.live import _tp_from_fill_and_sl

            sl = float(vbr["sl"])
            rr = float(settings.rr_tp or vbr.get("r_multiple") or 1.5)
            rebuilt = _tp_from_fill_and_sl(side=side, fill=float(px), sl=sl, rr=rr)
            tp = float(rebuilt if rebuilt is not None else vbr["tp"])
            exit_mode = "vbr_structure_exits"
            smart_plan = type("VbrExit", (), {})()
            smart_plan.r_multiple = rr
            smart_plan.risk_usd = abs(float(px) - sl) * float(qty) if qty else None
            smart_plan.as_dict = lambda: {
                "ok": True,
                "sl": sl,
                "tp": tp,
                "r_multiple": rr,
                "risk_pct": round(abs(float(px) - sl) / float(px) * 100, 3) if px else None,
                "reason": "vbr_structure_exits",
            }
        elif use_smart:
            from futures_ai_bot.analysis.smart_exits import compute_smart_sl_tp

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
            "initial_sl": sl,
            "trail_status": "OPEN",
            "trail_strong": False,
            "use_fixed_tp": bool(tp is not None) and not use_smart and not use_vbr_exits,
            "use_smart_sl_tp": bool(use_smart or use_vbr_exits),
            "exit_mode": exit_mode,
            "r_multiple": (smart_plan.r_multiple if smart_plan else None),
            "risk_usd": (getattr(smart_plan, "risk_usd", None) if smart_plan else None),
            "smart_exits": (smart_plan.as_dict() if smart_plan else None),
            "score": score,
            "structure_type": structure,
            "reason": reason,
            "why": why_text,
            "opened_at": time.time(),
            "mode": self.controls.mode,
            "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        payload = self.analyses.get(sym) or {}
        sid = (payload.get("consume") or {}).get("signal_id") or (payload.get("vbr") or {}).get(
            "signal_id"
        )
        break_t = self._break_time_from_signal_id(sid) or (payload.get("vbr") or {}).get(
            "break_time"
        )
        if sid:
            trade["signal_id"] = sid
        if break_t:
            trade["break_time"] = float(break_t)
            trade["signal_time"] = float(break_t)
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
