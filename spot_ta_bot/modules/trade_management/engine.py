"""PRD §16 — Trade Management aggregation + audited admin actions."""

from __future__ import annotations

import csv
import io
import json
import os
import time
from typing import Any

from spot_ta_bot.modules.signals.mandatory_conditions import load_signal_snapshots
from spot_ta_bot.modules.trade_management.config import (
    ADMIN_ACTIONS,
    DISPLAY_FIELDS,
    DISPLAY_SECTIONS,
    TradeManagementConfig,
)
from spot_ta_bot.modules.trade_management.store import (
    append_audit,
    append_ledger_item,
    load_audit,
    load_ledger,
)
from spot_ta_bot.modules.trade_placement.trade_completion import load_trade_completions
from spot_ta_bot.modules.trading_control import apply_action
from spot_ta_bot.runtime_registry import get_bot
from spot_ta_bot.status_io import read_status

STATUS_PATH = os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"


def _permission_for(action_id: str) -> str:
    for a in ADMIN_ACTIONS:
        if a["id"] == action_id:
            return a["permission"]
    return "read"


class TradeManagementEngine:
    def __init__(self, cfg: TradeManagementConfig | None = None) -> None:
        self.cfg = cfg or TradeManagementConfig()

    def catalog(self) -> dict[str, Any]:
        return {
            "ok": True,
            "section": "16_trade_management_page",
            "config": self.cfg.as_dict(),
            "hard_rule": self.cfg.as_dict()["hard_rule"],
        }

    def snapshot(self) -> dict[str, Any]:
        bot = get_bot()
        st = read_status(STATUS_PATH) or {}
        ledger = load_ledger()
        price = st.get("price")
        try:
            price_f = float(price) if price is not None else None
        except (TypeError, ValueError):
            price_f = None

        open_positions = self._open_positions(bot, st, price_f)
        pending = self._pending_orders(bot, st)
        completed = self._completed_trades(st)
        cancelled = self._cancelled_orders(bot, ledger)
        rejected = list(ledger.get("rejected_orders") or [])
        # Also surface last-cycle rejection from status execution
        ex = st.get("execution") or {}
        if isinstance(ex, dict) and ex.get("executed") is False and ex.get("reason"):
            reason = str(ex.get("reason") or "")
            if any(k in reason.lower() for k in ("reject", "blocked", "refused", "risk", "fee")):
                rejected = self._merge_unique(
                    rejected,
                    [
                        {
                            "order_id": ex.get("order_id")
                            or f"reject_cycle_{st.get('cycle')}",
                            "symbol": st.get("symbol"),
                            "status": "Rejected",
                            "reason": reason,
                            "strategy_name": (st.get("signal") or {}).get("strategy_id"),
                            "entry_reason": reason,
                            "gate": ex.get("gate"),
                            "ts": time.time(),
                        }
                    ],
                )
        partials = self._partial_fills(bot, ledger)

        # Counts only from this live session window (not lifetime Binance history).
        session_rows = self._session_completed_rows(completed)
        settle = self._settle_counts(session_rows)
        settle["session_started_at"] = self._session_started_at()
        return {
            "ok": True,
            "section": "16_trade_management_page",
            "mode": st.get("effective_execution_mode") or st.get("trading_mode"),
            "symbol": st.get("symbol"),
            "current_price": price_f,
            "open_positions": open_positions,
            "pending_orders": pending,
            # Table also scoped to session so old account history does not spam.
            "completed_trades": session_rows,
            "cancelled_orders": cancelled,
            "rejected_orders": list(reversed(rejected))[:100],
            "partial_fills": list(reversed(partials))[:100],
            "counts": {
                "open_positions": len(open_positions),
                "pending_orders": len(pending),
                "completed_trades": len(session_rows),
                "cancelled_orders": len(cancelled),
                "rejected_orders": len(rejected),
                "partial_fills": len(partials),
                "tp_hits": settle["tp_hits"],
                "sl_hits": settle["sl_hits"],
                "partial_tp_hits": settle["partial_tp_hits"],
                "other_closes": settle["other_closes"],
                "total_settled": settle["total_settled"],
                "tp_pnl_usdt": settle["tp_pnl_usdt"],
                "sl_pnl_usdt": settle["sl_pnl_usdt"],
                "session_started_at": settle.get("session_started_at"),
                "lookback_sec": settle.get("lookback_sec"),
            },
            "settle_summary": settle,
            "display_fields": list(DISPLAY_FIELDS),
            "sections": list(DISPLAY_SECTIONS),
            "actions": list(ADMIN_ACTIONS),
            "permissions": self.cfg.permissions.as_dict(),
            "hard_rule": self.cfg.as_dict()["hard_rule"],
        }

    def _session_started_at(self) -> float:
        """Settle-history window start (lookback). Redeploy-safe — not process start."""
        try:
            lookback = float(os.getenv("TRADE_SETTLE_LOOKBACK_SEC") or 86400.0)
        except ValueError:
            lookback = 86400.0
        # 1h .. 7d; default 24h so admin TP/SL counts ignore lifetime Binance history
        # without wiping today's settles on container recreate.
        lookback = max(3600.0, min(lookback, 7 * 86400.0))
        return time.time() - lookback

    def _session_completed_rows(self, completed: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Session-scoped unique settles only (no lifetime Binance spam / no double count)."""
        started = self._session_started_at()
        scoped: list[dict[str, Any]] = []
        for r in completed or []:
            try:
                ts = float(r.get("closed_at") or 0)
            except (TypeError, ValueError):
                ts = 0.0
            # Require a real close time inside the session window.
            if ts <= 0 or ts < started:
                continue
            try:
                net = float(r.get("net_pnl") or 0)
            except (TypeError, ValueError):
                net = 0.0
            # Spot bot size ~$20/trade — reject contaminated historical FIFO PnL.
            if abs(net) > 40.0:
                continue
            if not self._sane_close_row(r):
                continue
            scoped.append(r)
        return self._dedupe_completed_rows(scoped)

    @staticmethod
    def _settle_counts(completed: list[dict[str, Any]]) -> dict[str, Any]:
        """Count TP/SL hits from completed trade rows (already session-deduped)."""
        tp = sl = partial = other = 0
        tp_pnl = sl_pnl = 0.0
        for r in completed or []:
            settle = str(r.get("settle") or "").lower()
            status = str(r.get("status") or "").lower()
            try:
                net = float(r.get("net_pnl") or 0)
            except (TypeError, ValueError):
                net = 0.0
            if settle == "tp" or status in {"tp hit", "tp done"}:
                tp += 1
                tp_pnl += net
            elif settle == "partial_tp" or "partial tp" in status:
                partial += 1
                tp_pnl += net
            elif settle == "sl" or status in {"sl hit", "sl done"}:
                sl += 1
                sl_pnl += net
            else:
                other += 1
        try:
            lookback = float(os.getenv("TRADE_SETTLE_LOOKBACK_SEC") or 86400.0)
        except ValueError:
            lookback = 86400.0
        return {
            "tp_hits": tp,
            "sl_hits": sl,
            "partial_tp_hits": partial,
            "other_closes": other,
            "total_settled": tp + sl + partial + other,
            "tp_pnl_usdt": round(tp_pnl, 4),
            "sl_pnl_usdt": round(sl_pnl, 4),
            "net_settled_pnl_usdt": round(tp_pnl + sl_pnl, 4),
            "lookback_sec": lookback,
        }

    @staticmethod
    def _norm_sym(symbol: str | None) -> str:
        return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()

    @classmethod
    def classify_settle_status(
        cls,
        *,
        exit_reason: str | None = None,
        entry_price: float | None = None,
        exit_price: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        net_pnl: float | None = None,
        partial: bool = False,
    ) -> dict[str, str]:
        """Human settle labels: TP Hit / SL Hit (one buy → one status)."""
        reason = str(exit_reason or "").lower()
        try:
            entry = float(entry_price or 0)
            exit_px = float(exit_price or 0)
            sl = float(stop_loss or 0)
            tp = float(take_profit or 0)
            net = float(net_pnl if net_pnl is not None else 0)
        except (TypeError, ValueError):
            entry, exit_px, sl, tp, net = 0.0, 0.0, 0.0, 0.0, 0.0

        def _near(a: float, b: float, tol: float = 0.004) -> bool:
            if a <= 0 or b <= 0:
                return False
            return abs(a - b) / max(a, b) <= tol

        # Explicit engine / fill reasons win. exit_reason is always a human label.
        if "partial" in reason and ("take" in reason or "tp" in reason):
            return {"status": "Partial TP Hit", "settle": "partial_tp", "exit_reason": "Partial TP Hit"}
        if any(
            k in reason
            for k in ("take_profit", "take-profit", "tp_hit", "tp_done", "tp hit", "profit_exit")
        ):
            return {"status": "TP Hit", "settle": "tp", "exit_reason": "TP Hit"}
        if any(
            k in reason
            for k in ("stop_loss", "stop-loss", "sl_hit", "sl_done", "sl hit", "stop_loss_limit", "loss_exit")
        ):
            return {"status": "SL Hit", "settle": "sl", "exit_reason": "SL Hit"}
        if "signal_sell" in reason:
            return {"status": "Manual Exit", "settle": "manual", "exit_reason": "Manual Exit"}

        # Match against known protective levels.
        if exit_px > 0 and tp > 0 and _near(exit_px, tp):
            label = "Partial TP Hit" if partial else "TP Hit"
            return {"status": label, "settle": "partial_tp" if partial else "tp", "exit_reason": label}
        if exit_px > 0 and sl > 0 and _near(exit_px, sl):
            return {"status": "SL Hit", "settle": "sl", "exit_reason": "SL Hit"}

        # Infer from ~bot defaults (±1% SL / +1.5% TP) when reason is generic exchange_fill.
        if entry > 0 and exit_px > 0:
            ret = (exit_px - entry) / entry
            if ret >= 0.008:  # ~ +0.8% or better → treat as TP path
                label = "Partial TP Hit" if partial else "TP Hit"
                return {"status": label, "settle": "partial_tp" if partial else "tp", "exit_reason": label}
            if ret <= -0.005:  # ~ -0.5% or worse → SL path
                return {"status": "SL Hit", "settle": "sl", "exit_reason": "SL Hit"}
            if net > 0:
                return {"status": "TP Hit", "settle": "tp", "exit_reason": "TP Hit"}
            if net < 0:
                return {"status": "SL Hit", "settle": "sl", "exit_reason": "SL Hit"}

        return {"status": "Closed", "settle": "closed", "exit_reason": "Closed"}

    @staticmethod
    def humanize_entry_reason(raw: str | None) -> str:
        r = str(raw or "").strip().lower()
        if not r or r in {"-", "none", "null"}:
            return "Live buy"
        mapping = {
            "binance_fifo": "Live buy (Binance)",
            "signal_entry": "Signal buy",
            "hydrated_live": "Live position (synced)",
            "pending_entry": "Pending entry",
            "marketable_limit": "Marketable buy",
            "post_only_limit": "Maker buy",
            "live_immediate_entry_fill:marketable_limit:filled": "Marketable buy filled",
            "live_pending_entry_fill:marketable_limit:filled": "Limit buy filled",
            "qualified_buy": "Qualified signal buy",
        }
        if r in mapping:
            return mapping[r]
        if "marketable" in r:
            return "Marketable buy"
        if "pending" in r or "limit" in r:
            return "Limit buy"
        if "signal" in r or "strateg" in r:
            return "Signal buy"
        if "hydrat" in r or "resync" in r:
            return "Live position (synced)"
        return raw if raw and " " in str(raw) else str(raw or "Live buy").replace("_", " ").title()

    def _apply_settle(self, row: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
        info = self.classify_settle_status(
            exit_reason=str(row.get("exit_reason") or ""),
            entry_price=row.get("entry_price") or row.get("average_entry_price"),
            exit_price=row.get("current_price") or row.get("exit_price"),
            stop_loss=row.get("stop_loss"),
            take_profit=row.get("take_profit"),
            net_pnl=row.get("net_pnl"),
            partial=partial
            or "partial" in str(row.get("exit_reason") or "").lower()
            or bool(row.get("partial")),
        )
        out = dict(row)
        out["status"] = info["status"]
        out["settle"] = info["settle"]
        out["exit_reason"] = info["exit_reason"]  # human: TP Hit / SL Hit
        out["settle_label"] = info["status"]
        out["entry_reason"] = self.humanize_entry_reason(out.get("entry_reason"))
        return out

    @staticmethod
    def _sane_close_row(row: dict[str, Any]) -> bool:
        """Drop cross-pair contaminated completions (e.g. APT exit priced like ETH)."""
        try:
            entry = float(row.get("entry_price") or row.get("average_entry_price") or 0)
            exit_px = float(row.get("current_price") or row.get("exit_price") or 0)
            qty = float(row.get("position_quantity") or 0)
            net = float(row.get("net_pnl") or 0)
        except (TypeError, ValueError):
            return False
        if entry <= 0 or exit_px <= 0 or qty <= 0:
            return False
        # Bot uses ~1% SL / 1.5% TP — reject wild FIFO mismatches.
        if exit_px > entry * 1.08 or exit_px < entry * 0.92:
            return False
        notional = qty * entry
        if notional < 2.0 or notional > 80.0:
            return False
        # Absurd absolute PnL for spot bot size (~$20–25/trade) → junk.
        if abs(net) > 40:
            return False
        return True

    def _row_from_position(
        self,
        *,
        symbol: str,
        entry: float,
        qty: float,
        stop: float,
        take: float,
        size: float,
        cur: float,
        meta: dict[str, Any],
        st: dict[str, Any],
    ) -> dict[str, Any]:
        gross = (cur - entry) * qty if entry and qty else 0.0
        fee_est = abs(size) * 0.001 + abs(cur * qty) * 0.001
        net = gross - fee_est
        strategy = (st.get("signal") or {}).get("strategy_id") or meta.get("strategy_id") or "default"
        entry_reason = meta.get("entry_reason")
        if not entry_reason and meta.get("hydrated_from_exchange"):
            entry_reason = "hydrated_live"
        if isinstance(entry_reason, list):
            entry_reason = "; ".join(str(x) for x in entry_reason[:6])
        armed = []
        if stop > 0:
            armed.append("SL armed")
        if take > 0:
            armed.append("TP armed")
        status = "Open · " + " / ".join(armed) if armed else "Open"
        return {
            "trade_id": f"open_{symbol}",
            "symbol": symbol,
            "status": status,
            "settle": "open",
            "settle_label": status,
            "entry_price": entry,
            "average_entry_price": entry,
            "current_price": cur,
            "position_quantity": qty,
            "stop_loss": stop,
            "take_profit": take,
            "gross_pnl": round(gross, 6),
            "net_pnl": round(net, 6),
            "total_commission": round(fee_est / 2, 6),
            "strategy_name": strategy,
            "entry_reason": self.humanize_entry_reason(entry_reason or "signal_entry"),
            "exit_reason": "— (still open)",
        }

    def _open_positions(self, bot: Any, st: dict[str, Any], price: float | None) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        marks: dict[str, float] = {}
        positions: list[Any] = []

        if bot is not None:
            pf = bot.execution.portfolio
            marks = dict(getattr(pf, "mark_prices", {}) or {})
            if price is None:
                price = getattr(pf, "mark_px", None) or None
            positions = list((getattr(pf, "positions", None) or {}).values())
            # Compat: older single-position books.
            if not positions and getattr(pf, "position", None) is not None:
                positions = [pf.position]

        if not positions:
            analytics = st.get("analytics") or {}
            multi = analytics.get("open_positions")
            if isinstance(multi, list) and multi:
                positions = multi
            else:
                op = analytics.get("open_position")
                if isinstance(op, dict) and op:
                    positions = [op]

        for pos in positions:
            if hasattr(pos, "symbol"):
                entry = float(pos.entry_px)
                qty = float(pos.qty)
                stop = float(pos.stop_px)
                take = float(pos.take_px)
                symbol = str(pos.symbol)
                size = float(pos.size_usdt or (entry * qty))
                meta = getattr(pos, "protection_meta", None) or {}
            else:
                entry = float(pos.get("entry_px") or pos.get("entry_price") or 0)
                qty = float(pos.get("qty") or pos.get("position_quantity") or 0)
                stop = float(pos.get("stop_px") or pos.get("stop_loss") or 0)
                take = float(pos.get("take_px") or pos.get("take_profit") or 0)
                symbol = str(pos.get("symbol") or "")
                size = float(pos.get("size_usdt") or (entry * qty if entry and qty else 0))
                meta = pos.get("protection_meta") or {}
            if not symbol or qty <= 0 or entry <= 0:
                continue
            key = self._norm_sym(symbol)
            cur = float(marks.get(key) or price or entry)
            # Contaminated mark (ETH stamped on alt) — fall back to entry.
            if entry > 0 and cur > 0 and (cur > entry * 5.0 or cur < entry * 0.2):
                cur = entry
            rows.append(
                self._row_from_position(
                    symbol=symbol,
                    entry=entry,
                    qty=qty,
                    stop=stop,
                    take=take,
                    size=size,
                    cur=cur,
                    meta=dict(meta) if isinstance(meta, dict) else {},
                    st=st,
                )
            )
        return rows

    def _pending_orders(self, bot: Any, st: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        orders = []
        open_syms = {self._norm_sym(r.get("symbol")) for r in self._open_positions(bot, st, st.get("price"))}
        if bot is not None:
            orders = list(bot.execution.portfolio.pending_orders or [])
        for o in orders:
            if getattr(o, "status", None) not in {"open", "partial"}:
                continue
            otype = getattr(o, "order_type", None)
            if otype not in {"entry", "stop_loss", "take_profit"}:
                continue
            # Protective legs only for currently open symbols; always keep entry pendings.
            if otype in {"stop_loss", "take_profit"} and open_syms and self._norm_sym(o.symbol) not in open_syms:
                continue
            meta = getattr(o, "meta", None) or {}
            mark = None
            if bot is not None:
                marks = getattr(bot.execution.portfolio, "mark_prices", {}) or {}
                mark = marks.get(self._norm_sym(o.symbol))
            if otype == "stop_loss":
                status = "SL Pending"
            elif otype == "take_profit":
                status = "TP Pending"
            elif o.status == "partial":
                status = "Entry Partial"
            else:
                status = "Entry Pending"
            rows.append(
                {
                    "order_id": o.order_id,
                    "symbol": o.symbol,
                    "side": o.side,
                    "order_type": otype,
                    "status": status,
                    "settle": otype,
                    "settle_label": status,
                    "entry_price": o.price,
                    "average_entry_price": o.price,
                    "current_price": mark if mark is not None else st.get("price"),
                    "position_quantity": o.qty,
                    "stop_loss": o.price if otype == "stop_loss" else None,
                    "take_profit": o.price if otype == "take_profit" else None,
                    "gross_pnl": None,
                    "net_pnl": None,
                    "total_commission": None,
                    "strategy_name": meta.get("strategy_id") or (st.get("signal") or {}).get("strategy_id"),
                    "entry_reason": meta.get("style") or ("protective_" + str(otype) if otype != "entry" else "pending_entry"),
                    "exit_reason": None,
                    "filled_qty": meta.get("filled_qty") or 0,
                    "created_at": o.created_at,
                }
            )
        return rows

    def _completed_from_binance(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """Build completed rows from Binance myTrades FIFO (live truth)."""
        try:
            from spot_ta_bot.modules.api_integration.client import SpotApiClient
            from spot_ta_bot.modules.exchange_credentials import fetch_live_spot_balances
            from spot_ta_bot.modules.performance_metrics import _fifo_match_trades
            from spot_ta_bot.security import security_state
        except Exception:  # noqa: BLE001
            return []
        if not security_state().live_orders_allowed:
            return []
        try:
            bal = fetch_live_spot_balances(force=True, quote_asset="USDT", base_asset=None) or {}
        except Exception:  # noqa: BLE001
            bal = {}
        client = SpotApiClient()
        rows: list[dict[str, Any]] = []
        # Prefer symbols we actually traded recently: open bases + recent fills in status + common alts from ledger.
        symbols: set[str] = set()
        for a in bal.get("assets") or []:
            asset = str(a.get("asset") or "").upper()
            if asset and asset not in {"USDT", "USD", "BUSD", "FDUSD", "BFUSD", "BNB", "USDC"}:
                symbols.add(f"{asset}USDT")
        # Also scan completions/fills for symbols even after flat.
        for src in (load_trade_completions(limit=100).get("completions") or []):
            sym = self._norm_sym(src.get("symbol"))
            if sym.endswith("USDT") and len(sym) > 4:
                symbols.add(sym)
        # Hard-include recent live movers from known fills path.
        for extra in ("WOOUSDT", "APTUSDT", "JUPUSDT", "AEVOUSDT", "GALAUSDT", "PEPEUSDT", "MUBARAKUSDT"):
            symbols.add(extra)
        session_start = self._session_started_at()
        for sym in sorted(symbols):
            try:
                tr = client.query_trades(sym, limit=80, force=True)
                trades = list(tr.get("trades") or []) if tr.get("ok") else []
            except Exception:  # noqa: BLE001
                continue
            if not trades:
                continue
            closed, _, _ = _fifo_match_trades(trades)
            base = sym[:-4] if sym.endswith("USDT") else sym
            display = f"{base}/USDT"
            # One sell can match multiple FIFO buy lots → collapse to one row per exit ts.
            for c in self._aggregate_fifo_lots(closed)[-40:]:
                entry = float(c.get("entry_px") or 0)
                exit_px = float(c.get("price") or 0)
                qty = float(c.get("qty") or 0)
                net = float(c.get("pnl") or 0)
                fee = float(c.get("fee") or 0)
                ts = float(c.get("ts") or 0)
                # Skip pre-session account history (old RAY/JUP closes inflate TP/SL counts).
                if ts > 0 and ts < session_start:
                    continue
                # Skip dust fragments (< ~$1 notional).
                if entry > 0 and qty * entry < 1.0:
                    continue
                if abs(net) > 40.0:
                    continue
                row = {
                    "trade_id": f"bn_{sym}_{int(float(c.get('ts') or 0) * 1000)}",
                    "symbol": display,
                    "status": "Completed",
                    "entry_price": entry,
                    "average_entry_price": entry,
                    "current_price": exit_px,
                    "position_quantity": qty,
                    "stop_loss": round(entry * 0.99, 8) if entry > 0 else None,
                    "take_profit": round(entry * 1.015, 8) if entry > 0 else None,
                    "gross_pnl": round(net + fee, 6),
                    "net_pnl": round(net, 6),
                    "total_commission": round(fee, 6),
                    "strategy_name": "live_binance",
                    "entry_reason": "binance_fifo",
                    "exit_reason": "exchange_fill",
                    "closed_at": ts,
                    "source": "binance_mytrades",
                }
                if self._sane_close_row(row):
                    rows.append(self._apply_settle(row))
        rows.sort(key=lambda r: float(r.get("closed_at") or 0), reverse=True)
        return rows[:limit]

    @staticmethod
    def _aggregate_fifo_lots(closed: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Merge FIFO fragments from the same sell timestamp into one round-trip."""
        groups: dict[int, dict[str, Any]] = {}
        order: list[int] = []
        for c in closed:
            ts = float(c.get("ts") or 0)
            # Bucket by 2-second window so one exchange sell = one row.
            key = int(ts // 2)
            qty = float(c.get("qty") or 0)
            entry = float(c.get("entry_px") or 0)
            exit_px = float(c.get("price") or 0)
            pnl = float(c.get("pnl") or 0)
            fee = float(c.get("fee") or 0)
            if key not in groups:
                groups[key] = {
                    "qty": 0.0,
                    "entry_notional": 0.0,
                    "price": exit_px,
                    "pnl": 0.0,
                    "fee": 0.0,
                    "ts": ts,
                }
                order.append(key)
            g = groups[key]
            g["qty"] += qty
            g["entry_notional"] += entry * qty
            g["pnl"] += pnl
            g["fee"] += fee
            g["price"] = exit_px or g["price"]
            g["ts"] = max(float(g["ts"]), ts)
        out: list[dict[str, Any]] = []
        for key in order:
            g = groups[key]
            qty = float(g["qty"])
            entry = (float(g["entry_notional"]) / qty) if qty > 0 else 0.0
            out.append(
                {
                    "qty": qty,
                    "entry_px": entry,
                    "price": float(g["price"]),
                    "pnl": float(g["pnl"]),
                    "fee": float(g["fee"]),
                    "ts": float(g["ts"]),
                }
            )
        return out

    def _dedupe_completed_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """One buy = one history row. Prefer fuller qty / bot completion."""
        ranked = sorted(
            rows,
            key=lambda r: (
                # Prefer bot completion over Binance copy of the same buy.
                2 if str(r.get("source") or "") == "trade_completions" else (
                    1 if str(r.get("source") or "") == "binance_mytrades" else 0
                ),
                float(r.get("position_quantity") or 0),
                float(r.get("closed_at") or 0),
            ),
            reverse=True,
        )
        kept: list[dict[str, Any]] = []
        for row in ranked:
            sym = self._norm_sym(row.get("symbol"))
            ts = float(row.get("closed_at") or 0)
            qty = float(row.get("position_quantity") or 0)
            entry = float(row.get("entry_price") or row.get("average_entry_price") or 0)
            exit_px = float(row.get("current_price") or row.get("exit_price") or 0)
            # Drop dust.
            if entry > 0 and qty * entry < 1.0:
                continue
            dup = False
            for prev in kept:
                if self._norm_sym(prev.get("symbol")) != sym:
                    continue
                pts = float(prev.get("closed_at") or 0)
                pqty = float(prev.get("position_quantity") or 0)
                pentry = float(prev.get("entry_price") or prev.get("average_entry_price") or 0)
                pexit = float(prev.get("current_price") or prev.get("exit_price") or 0)
                dt = abs(ts - pts)
                size_ratio = (
                    (min(qty, pqty) / max(qty, pqty))
                    if qty > 0 and pqty > 0
                    else 0.0
                )
                same_entry = (
                    entry > 0
                    and pentry > 0
                    and abs(entry - pentry) / max(entry, pentry) <= 0.002
                )
                exit_close = (
                    exit_px > 0
                    and pexit > 0
                    and abs(exit_px - pexit) / max(exit_px, pexit) <= 0.005
                )
                # Same buy fingerprint (symbol + entry) within 45 min → one history.
                if same_entry and dt <= 2700.0:
                    dup = True
                    break
                # Tight window: completion + Binance copy of the same fill.
                if dt <= 180.0 and (size_ratio >= 0.15 or exit_close or qty <= 0 or pqty <= 0):
                    dup = True
                    break
                # Wider window: size + exit match (same order, slightly different clocks).
                if dt <= 900.0 and size_ratio >= 0.55 and (exit_close or same_entry):
                    dup = True
                    break
            if not dup:
                kept.append(row)
        kept.sort(key=lambda r: float(r.get("closed_at") or 0), reverse=True)
        return kept

    def _completed_trades(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        data = load_trade_completions(limit=self.cfg.max_history)
        rows: list[dict[str, Any]] = []
        for c in reversed(list(data.get("completions") or [])):
            if not c.get("completed"):
                continue
            snap = c.get("strategy_snapshot") or {}
            symbol = c.get("symbol") or snap.get("symbol")
            # Prefer exit fill symbol when snapshot was polluted by cycle symbol.
            exits = c.get("actual_exit_fills") or []
            if exits and isinstance(exits[0], dict) and exits[0].get("symbol"):
                symbol = exits[0].get("symbol") or symbol
            exit_reason = c.get("exit_reason")
            if exits and isinstance(exits[0], dict) and exits[0].get("reason"):
                exit_reason = exits[0].get("reason") or exit_reason
            row = {
                "trade_id": c.get("completion_id") or c.get("trade_id") or f"done_{c.get('closed_at')}",
                "symbol": symbol or st.get("symbol"),
                "status": "Completed",
                "entry_price": c.get("entry_average_price"),
                "average_entry_price": c.get("entry_average_price"),
                "current_price": c.get("exit_average_price"),
                "position_quantity": c.get("exit_quantity"),
                "stop_loss": snap.get("stop_loss") or snap.get("stop_px"),
                "take_profit": snap.get("take_profit") or snap.get("take_px"),
                "gross_pnl": c.get("gross_pnl_usdt"),
                "net_pnl": c.get("realized_net_pnl_usdt"),
                "total_commission": c.get("commissions_usdt"),
                "strategy_name": snap.get("strategy_id") or snap.get("strategy_name") or "default",
                "entry_reason": (
                    snap.get("entry_reason")
                    or (
                        (snap.get("reasons") or [None])[0]
                        if isinstance(snap.get("reasons"), list)
                        else None
                    )
                ),
                "exit_reason": exit_reason,
                "closed_at": c.get("closed_at"),
                "signal_id": snap.get("signal_id") or c.get("signal_id"),
                "source": "trade_completions",
            }
            if self._sane_close_row(row):
                rows.append(self._apply_settle(row))

        # Always merge Binance FIFO closes so admin shows real last trades.
        live_rows = self._completed_from_binance(limit=80)
        rows = self._merge_unique(rows, live_rows)

        # Also surface sell fills from analytics (symbol-scoped sanity).
        fills = (st.get("analytics") or {}).get("recent_fills") or []
        for f in fills:
            if str(f.get("side") or "").lower() != "sell":
                continue
            row = {
                "trade_id": f"fill_{f.get('symbol')}_{f.get('ts')}",
                "symbol": f.get("symbol") or st.get("symbol"),
                "status": "Completed",
                "entry_price": f.get("entry_px"),
                "average_entry_price": f.get("entry_px"),
                "current_price": f.get("price"),
                "position_quantity": f.get("qty"),
                "stop_loss": f.get("stop_px"),
                "take_profit": f.get("take_px"),
                "gross_pnl": f.get("pnl"),
                "net_pnl": f.get("pnl"),
                "total_commission": f.get("fee") or f.get("commission"),
                "strategy_name": "default",
                "entry_reason": None,
                "exit_reason": f.get("reason"),
                "closed_at": f.get("ts"),
                "source": "analytics_fill",
                "partial": bool(f.get("partial")),
            }
            # Only keep if entry known and sane, or skip incomplete.
            if row.get("entry_price") and self._sane_close_row(row):
                rows.append(self._apply_settle(row))
            elif not row.get("entry_price") and float(row.get("current_price") or 0) > 0:
                # Keep sell-only analytics with modest pnl.
                try:
                    if abs(float(row.get("net_pnl") or 0)) <= 500:
                        rows.append(self._apply_settle(row))
                except (TypeError, ValueError):
                    pass

        rows.sort(key=lambda r: float(r.get("closed_at") or 0), reverse=True)
        # Collapse completion + Binance FIFO + analytics duplicates of the same settle.
        return self._dedupe_completed_rows(self._merge_unique(rows, []))[:100]

    def _cancelled_orders(self, bot: Any, ledger: dict[str, Any]) -> list[dict[str, Any]]:
        rows = list(ledger.get("cancelled_orders") or [])
        if bot is not None:
            for o in bot.execution.portfolio.pending_orders or []:
                if getattr(o, "status", None) in {"canceled", "cancelled"}:
                    rows.append(
                        {
                            "order_id": o.order_id,
                            "symbol": o.symbol,
                            "status": "Cancelled",
                            "entry_price": o.price,
                            "position_quantity": o.qty,
                            "order_type": o.order_type,
                            "entry_reason": "cancelled",
                            "exit_reason": "cancelled",
                        }
                    )
        return self._merge_unique(rows, [])[-100:]

    def _partial_fills(self, bot: Any, ledger: dict[str, Any]) -> list[dict[str, Any]]:
        # Prefer live open partials only — ledger history was flooding the admin tab.
        rows: list[dict[str, Any]] = []
        if bot is not None:
            for o in bot.execution.portfolio.pending_orders or []:
                if getattr(o, "status", None) == "partial" and getattr(o, "order_type", None) == "entry":
                    rows.append(
                        {
                            "order_id": o.order_id,
                            "symbol": o.symbol,
                            "status": "Partial",
                            "entry_price": o.price,
                            "average_entry_price": o.price,
                            "position_quantity": o.qty,
                            "filled_qty": (o.meta or {}).get("filled_qty"),
                            "entry_reason": (o.meta or {}).get("style") or "partial_entry",
                        }
                    )
            for f in bot.execution.portfolio.fills or []:
                if f.get("partial") and str(f.get("order_status") or "").upper() == "PARTIALLY_FILLED":
                    rows.append(
                        {
                            "order_id": f.get("order_id"),
                            "symbol": f.get("symbol"),
                            "status": "Partial",
                            "entry_price": f.get("price"),
                            "average_entry_price": f.get("price"),
                            "position_quantity": f.get("qty"),
                            "total_commission": f.get("fee") or f.get("commission"),
                            "entry_reason": f.get("reason"),
                            "gross_pnl": f.get("pnl"),
                            "net_pnl": f.get("pnl"),
                        }
                    )
        if not rows:
            rows = list(ledger.get("partial_fills") or [])[-20:]
        return self._merge_unique(rows, [])[-50:]

    @staticmethod
    def _merge_unique(base: list[dict[str, Any]], extra: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for row in list(base) + list(extra):
            key = str(row.get("order_id") or row.get("trade_id") or row.get("id") or id(row))
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
        return out

    def trade_details(self, trade_id: str) -> dict[str, Any]:
        snap = self.snapshot()
        buckets = (
            "open_positions",
            "pending_orders",
            "completed_trades",
            "cancelled_orders",
            "rejected_orders",
            "partial_fills",
        )
        for b in buckets:
            for row in snap.get(b) or []:
                tid = str(row.get("trade_id") or row.get("order_id") or "")
                if tid == trade_id:
                    return {"ok": True, "bucket": b, "trade": row, "display_fields": list(DISPLAY_FIELDS)}
        return {"ok": False, "reason": "trade_not_found", "trade_id": trade_id}

    def view_chart(self, *, symbol: str | None = None) -> dict[str, Any]:
        st = read_status(STATUS_PATH) or {}
        sym = symbol or st.get("symbol") or "BTC/USDT"
        return {
            "ok": True,
            "action": "view_chart",
            "symbol": sym,
            "chart_path": f"/api/admin/chart-analysis/?symbol={sym}&interval=15m&limit=300",
            "panel_module": "chart_analysis",
            "note": "Open Chart Analysis module with this symbol.",
        }

    def view_signal_snapshot(self, *, signal_id: str | None = None, trade_id: str | None = None) -> dict[str, Any]:
        sid = signal_id
        if not sid and trade_id:
            details = self.trade_details(trade_id)
            sid = (details.get("trade") or {}).get("signal_id")
        data = load_signal_snapshots(limit=200)
        snaps = list(data.get("snapshots") or [])
        if sid:
            match = next((s for s in reversed(snaps) if s.get("signal_id") == sid), None)
        else:
            match = snaps[-1] if snaps else None
        if not match:
            return {"ok": False, "reason": "snapshot_not_found", "signal_id": sid}
        return {
            "ok": True,
            "action": "view_signal_snapshot",
            "signal_id": match.get("signal_id"),
            "snapshot": match,
        }

    def export_history(self, *, fmt: str = "json") -> dict[str, Any]:
        snap = self.snapshot()
        rows = list(snap.get("completed_trades") or [])
        fmt = (fmt or "json").lower()
        if fmt == "csv":
            buf = io.StringIO()
            fields = [
                "trade_id",
                "symbol",
                "status",
                *DISPLAY_FIELDS,
            ]
            writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                writer.writerow({k: r.get(k) for k in fields})
            return {
                "ok": True,
                "format": "csv",
                "count": len(rows),
                "content": buf.getvalue(),
                "filename": f"trade_history_{int(time.time())}.csv",
            }
        return {
            "ok": True,
            "format": "json",
            "count": len(rows),
            "content": json.dumps(rows, indent=2),
            "filename": f"trade_history_{int(time.time())}.json",
            "trades": rows,
        }

    def run_action(
        self,
        *,
        action: str,
        actor: str,
        note: str,
        order_id: str | None = None,
        trade_id: str | None = None,
        signal_id: str | None = None,
        symbol: str | None = None,
        export_format: str = "json",
    ) -> dict[str, Any]:
        action = (action or "").strip().lower()
        known = {a["id"] for a in ADMIN_ACTIONS}
        if action not in known:
            return {"ok": False, "reason": f"unknown_action:{action}", "actions": list(ADMIN_ACTIONS)}

        perm = _permission_for(action)
        if not self.cfg.permissions.allows(perm):
            audit = append_audit(
                {
                    "actor": actor or "admin",
                    "action": action,
                    "allowed": False,
                    "reason": f"permission_denied:{perm}",
                    "note": note,
                }
            )
            return {
                "ok": False,
                "reason": f"permission_denied:{perm}",
                "audit": audit,
                "hard_rule": self.cfg.as_dict()["hard_rule"],
            }

        mutating = action in {
            "cancel_pending_entry",
            "pause_new_entries",
            "request_simulated_exit",
        }
        if mutating and self.cfg.require_audit_note_for_mutations and not (note or "").strip():
            return {"ok": False, "reason": "note_required_for_audit"}

        result: dict[str, Any]
        if action == "view_trade_details":
            if not trade_id and not order_id:
                return {"ok": False, "reason": "trade_id_required"}
            result = self.trade_details(trade_id or order_id or "")
        elif action == "view_chart":
            result = self.view_chart(symbol=symbol)
        elif action == "view_signal_snapshot":
            result = self.view_signal_snapshot(signal_id=signal_id, trade_id=trade_id)
        elif action == "export_trade_history":
            result = self.export_history(fmt=export_format)
        elif action == "cancel_pending_entry":
            result = self._cancel_pending(order_id=order_id)
        elif action == "pause_new_entries":
            result = apply_action("pause_trading", reason=note or "trade_management_pause")
        elif action == "request_simulated_exit":
            result = apply_action("close_simulated_positions", reason=note or "trade_management_sim_exit")
        else:
            result = {"ok": False, "reason": "unhandled_action"}

        audit = append_audit(
            {
                "actor": actor or "admin",
                "action": action,
                "allowed": bool(result.get("ok")),
                "note": note or ("read_only" if not mutating else ""),
                "order_id": order_id,
                "trade_id": trade_id,
                "signal_id": signal_id,
                "result_reason": result.get("reason") or result.get("error"),
            }
        )
        return {**result, "audit": audit, "action": action}

    def _cancel_pending(self, *, order_id: str | None) -> dict[str, Any]:
        bot = get_bot()
        if bot is None:
            return {"ok": False, "reason": "bot_not_attached"}
        if order_id:
            canceled: list[str] = []
            for o in bot.execution.portfolio.pending_orders:
                if o.order_id == order_id and o.status == "open" and o.order_type == "entry":
                    o.status = "canceled"
                    canceled.append(o.order_id)
                    append_ledger_item(
                        "cancelled_orders",
                        {
                            "order_id": o.order_id,
                            "symbol": o.symbol,
                            "status": "Cancelled",
                            "entry_price": o.price,
                            "position_quantity": o.qty,
                            "order_type": o.order_type,
                            "entry_reason": "admin_cancel_pending_entry",
                            "exit_reason": "cancelled",
                        },
                        max_items=self.cfg.max_history,
                    )
            if not canceled:
                return {"ok": False, "reason": "pending_entry_not_found", "order_id": order_id}
            return {"ok": True, "canceled_ids": canceled, "canceled_count": len(canceled)}
        out = bot.execution.cancel_pending_orders(kinds=("entry",))
        for oid in out.get("canceled_ids") or []:
            append_ledger_item(
                "cancelled_orders",
                {
                    "order_id": oid,
                    "status": "Cancelled",
                    "entry_reason": "admin_cancel_pending_entry",
                    "exit_reason": "cancelled",
                },
                max_items=self.cfg.max_history,
            )
        return {"ok": True, **out}

    def record_rejection(self, item: dict[str, Any]) -> None:
        append_ledger_item("rejected_orders", item, max_items=self.cfg.max_history)

    def record_partial(self, item: dict[str, Any]) -> None:
        append_ledger_item("partial_fills", item, max_items=self.cfg.max_history)

    def audit_log(self, *, limit: int = 100) -> dict[str, Any]:
        return load_audit(limit=limit)
