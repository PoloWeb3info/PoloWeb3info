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

        return {
            "ok": True,
            "section": "16_trade_management_page",
            "mode": st.get("effective_execution_mode") or st.get("trading_mode"),
            "symbol": st.get("symbol"),
            "current_price": price_f,
            "open_positions": open_positions,
            "pending_orders": pending,
            "completed_trades": completed,
            "cancelled_orders": cancelled,
            "rejected_orders": list(reversed(rejected))[:100],
            "partial_fills": list(reversed(partials))[:100],
            "counts": {
                "open_positions": len(open_positions),
                "pending_orders": len(pending),
                "completed_trades": len(completed),
                "cancelled_orders": len(cancelled),
                "rejected_orders": len(rejected),
                "partial_fills": len(partials),
            },
            "display_fields": list(DISPLAY_FIELDS),
            "sections": list(DISPLAY_SECTIONS),
            "actions": list(ADMIN_ACTIONS),
            "permissions": self.cfg.permissions.as_dict(),
            "hard_rule": self.cfg.as_dict()["hard_rule"],
        }

    def _open_positions(self, bot: Any, st: dict[str, Any], price: float | None) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        pos = None
        if bot is not None:
            pos = bot.execution.portfolio.position
            if price is None:
                price = bot.execution.portfolio.mark_px or None
        if pos is None:
            op = (st.get("analytics") or {}).get("open_position")
            if isinstance(op, dict) and op:
                pos = op
        if not pos:
            return rows
        if hasattr(pos, "symbol"):
            entry = float(pos.entry_px)
            qty = float(pos.qty)
            stop = float(pos.stop_px)
            take = float(pos.take_px)
            symbol = pos.symbol
            size = float(pos.size_usdt)
            meta = getattr(pos, "protection_meta", None) or {}
        else:
            entry = float(pos.get("entry_px") or pos.get("entry_price") or 0)
            qty = float(pos.get("qty") or pos.get("position_quantity") or 0)
            stop = float(pos.get("stop_px") or pos.get("stop_loss") or 0)
            take = float(pos.get("take_px") or pos.get("take_profit") or 0)
            symbol = pos.get("symbol")
            size = float(pos.get("size_usdt") or (entry * qty if entry and qty else 0))
            meta = pos.get("protection_meta") or {}

        cur = float(price or entry)
        gross = (cur - entry) * qty if entry and qty else 0.0
        # Estimate fee drag for display (sim fee rate 0.1% each side not yet paid on exit)
        fee_est = abs(size) * 0.001 + abs(cur * qty) * 0.001
        net = gross - fee_est
        strategy = (st.get("signal") or {}).get("strategy_id") or meta.get("strategy_id") or "default"
        entry_reason = meta.get("entry_reason") or (st.get("signal") or {}).get("reasons")
        if isinstance(entry_reason, list):
            entry_reason = "; ".join(str(x) for x in entry_reason[:6])
        rows.append(
            {
                "trade_id": f"open_{symbol}",
                "symbol": symbol,
                "status": "Open",
                "entry_price": entry,
                "average_entry_price": entry,
                "current_price": cur,
                "position_quantity": qty,
                "stop_loss": stop,
                "take_profit": take,
                "gross_pnl": round(gross, 6),
                "net_pnl": round(net, 6),
                "total_commission": round(fee_est / 2, 6),  # entry commission already paid approx
                "strategy_name": strategy,
                "entry_reason": entry_reason or "signal_entry",
                "exit_reason": None,
            }
        )
        return rows

    def _pending_orders(self, bot: Any, st: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        orders = []
        if bot is not None:
            orders = list(bot.execution.portfolio.pending_orders or [])
        for o in orders:
            if getattr(o, "status", None) not in {"open", "partial"}:
                continue
            if getattr(o, "order_type", None) not in {"entry", "stop_loss", "take_profit"}:
                continue
            meta = getattr(o, "meta", None) or {}
            rows.append(
                {
                    "order_id": o.order_id,
                    "symbol": o.symbol,
                    "side": o.side,
                    "order_type": o.order_type,
                    "status": "Pending" if o.status == "open" else "Partial",
                    "entry_price": o.price,
                    "average_entry_price": o.price,
                    "current_price": st.get("price"),
                    "position_quantity": o.qty,
                    "stop_loss": None,
                    "take_profit": None,
                    "gross_pnl": None,
                    "net_pnl": None,
                    "total_commission": None,
                    "strategy_name": meta.get("strategy_id") or (st.get("signal") or {}).get("strategy_id"),
                    "entry_reason": meta.get("style") or "pending_entry",
                    "exit_reason": None,
                    "filled_qty": meta.get("filled_qty") or 0,
                    "created_at": o.created_at,
                }
            )
        return rows

    def _completed_trades(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        data = load_trade_completions(limit=self.cfg.max_history)
        rows: list[dict[str, Any]] = []
        for c in reversed(list(data.get("completions") or [])):
            if not c.get("completed"):
                continue
            snap = c.get("strategy_snapshot") or {}
            rows.append(
                {
                    "trade_id": c.get("completion_id") or c.get("trade_id") or f"done_{c.get('closed_at')}",
                    "symbol": c.get("symbol") or snap.get("symbol") or st.get("symbol"),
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
                    "exit_reason": c.get("exit_reason"),
                    "closed_at": c.get("closed_at"),
                    "signal_id": snap.get("signal_id") or c.get("signal_id"),
                }
            )
        # Fallback: sell fills from analytics if no completions yet
        if not rows:
            fills = (st.get("analytics") or {}).get("recent_fills") or []
            for f in fills:
                if f.get("side") != "sell":
                    continue
                rows.append(
                    {
                        "trade_id": f"fill_{f.get('ts')}",
                        "symbol": f.get("symbol") or st.get("symbol"),
                        "status": "Completed",
                        "entry_price": None,
                        "average_entry_price": None,
                        "current_price": f.get("price"),
                        "position_quantity": f.get("qty"),
                        "stop_loss": None,
                        "take_profit": None,
                        "gross_pnl": f.get("pnl"),
                        "net_pnl": f.get("pnl"),
                        "total_commission": f.get("fee") or f.get("commission"),
                        "strategy_name": "default",
                        "entry_reason": None,
                        "exit_reason": f.get("reason"),
                    }
                )
        return rows[:100]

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
        rows = list(ledger.get("partial_fills") or [])
        if bot is not None:
            for f in bot.execution.portfolio.fills or []:
                if f.get("partial") or f.get("order_status") == "PARTIAL":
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
            for o in bot.execution.portfolio.pending_orders or []:
                if getattr(o, "status", None) == "partial":
                    rows.append(
                        {
                            "order_id": o.order_id,
                            "symbol": o.symbol,
                            "status": "Partial",
                            "entry_price": o.price,
                            "position_quantity": o.qty,
                            "filled_qty": (o.meta or {}).get("filled_qty"),
                        }
                    )
        return self._merge_unique(rows, [])[-100:]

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
            "chart_path": f"/api/admin/chart-analysis/?symbol={sym}&interval=5m&limit=300",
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
