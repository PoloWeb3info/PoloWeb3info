"""Phase 7 — Admin Control Center metrics.

Dashboard is the bot's Control Center. No important Analysis Engine
decision is hidden from the admin on the first page summary + detail.
"""

from __future__ import annotations

import time
from typing import Any, Callable


CONTROL_CENTER_FIELDS = (
    "total_account_balance",
    "available_balance",
    "used_margin",
    "unrealized_pnl",
    "realized_pnl",
    "daily_profit_loss",
    "weekly_profit_loss",
    "monthly_profit_loss",
    "active_positions",
    "open_orders",
    "ai_scanner_status",
    "websocket_status",
    "exchange_api_status",
    "current_risk_status",
)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _period_pnl(ledger: list[dict[str, Any]], *, since_ts: float) -> float:
    total = 0.0
    for row in ledger:
        if _f(row.get("ts")) < since_ts:
            continue
        total += _f(row.get("pnl") or row.get("realized_pnl_delta") or row.get("amount"))
    return round(total, 4)


def build_control_center(
    *,
    capital: float,
    available_margin: float,
    leverage: float,
    open_positions: list[dict[str, Any]],
    open_orders: list[dict[str, Any]],
    pnl_ledger: list[dict[str, Any]],
    mark_fn: Callable[[str], float | None] | None,
    last_scan: dict[str, Any] | None,
    recovery: dict[str, Any] | None,
    risk_ok: bool,
    risk_per_trade_pct: float,
    max_daily_loss_pct: float,
    paper_mode: bool,
    exchange_api_ok: bool | None = None,
    exchange_api_error: str | None = None,
    websocket_reliability: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Assemble first-page Control Center payload — all fields always present."""
    now_ts = now if now is not None else time.time()
    lev = max(1.0, _f(leverage, 5.0))
    used = 0.0
    unrealized = 0.0
    for p in open_positions:
        qty = _f(p.get("qty"))
        entry = _f(p.get("entry"))
        used += abs(qty * entry) / lev
        mark = None
        if mark_fn is not None:
            try:
                mark = mark_fn(str(p.get("symbol") or ""))
            except Exception:  # noqa: BLE001
                mark = None
        if mark is None:
            mark = entry
        sign = 1.0 if str(p.get("side") or "").upper() == "LONG" else -1.0
        unrealized += (float(mark) - entry) * qty * sign

    available = max(0.0, _f(available_margin))
    # Prefer broker available; also derive from capital - used if needed
    if available <= 0 and capital:
        available = max(0.0, _f(capital) - used)

    total_balance = round(_f(capital) + unrealized, 4)
    day_ago = now_ts - 86400
    week_ago = now_ts - 7 * 86400
    # Approximate calendar month as 30d for paper ledger
    month_ago = now_ts - 30 * 86400

    ledger = list(pnl_ledger or [])
    daily = _period_pnl(ledger, since_ts=day_ago)
    weekly = _period_pnl(ledger, since_ts=week_ago)
    monthly = _period_pnl(ledger, since_ts=month_ago)
    # Ledger is source of truth — do not also add position.realized_pnl (already recorded)
    realized_total = round(
        sum(_f(r.get("pnl") or r.get("realized_pnl_delta") or r.get("amount")) for r in ledger),
        4,
    )

    scan = last_scan or {}
    scan_age = None
    if scan.get("ts"):
        scan_age = max(0.0, now_ts - _f(scan.get("ts")))
    scanner_status = {
        "status": "idle" if not scan else ("ok" if scan.get("ok", True) else "error"),
        "last_scan_age_sec": round(scan_age, 1) if scan_age is not None else None,
        "watchlist_n": len(scan.get("watchlist") or scan.get("selected") or []),
        "trade_candidates_n": len(scan.get("trade_candidates") or []),
        "universe_n": scan.get("universe_n") or scan.get("scanned") or scan.get("universe_size"),
        "rule": "market_wide_ten_filters_then_top_5_10",
    }
    # Infer from common scan shapes
    if isinstance(scan.get("watchlist"), list):
        scanner_status["watchlist_n"] = len(scan["watchlist"])
    if isinstance(scan.get("trade_candidates"), list):
        scanner_status["trade_candidates_n"] = len(scan["trade_candidates"])

    rec = recovery or {}
    ws_rel = websocket_reliability or {}
    ws_connected = ws_rel.get("connected")
    if ws_connected is None:
        ws_connected = rec.get("ws_connected")
    if ws_connected is None:
        ws_connected = True
    ws_trading = ws_rel.get("trading_allowed")
    if ws_trading is None:
        ws_trading = bool(ws_connected) and not bool(rec.get("new_trades_blocked"))
    websocket_status = {
        "status": "connected" if ws_connected else "disconnected",
        "heartbeat_ok": ws_rel.get("heartbeat_ok"),
        "reconnect_count": ws_rel.get("reconnect_count"),
        "gap_count": ws_rel.get("gap_count"),
        "duplicate_filtered": ws_rel.get("duplicate_filtered"),
        "reconciling": ws_rel.get("reconciling"),
        "trading_allowed": bool(ws_trading),
        "new_trades_blocked": bool(rec.get("new_trades_blocked")) or not bool(ws_trading),
        "recovery_ready": bool(rec.get("ready", True)),
        "block_reason": ws_rel.get("block_reason") or rec.get("block_reason"),
        "step": "8.3",
        "rule": "no_new_trades_on_stale_ws_price_or_position_data",
    }

    if exchange_api_ok is None:
        api_status = {"status": "paper_simulated" if paper_mode else "unknown"}
    else:
        api_status = {
            "status": "ok" if exchange_api_ok else "error",
            "error": exchange_api_error,
        }
    if paper_mode and api_status.get("status") == "ok":
        api_status["mode"] = "paper"

    risk_status = {
        "status": "normal" if risk_ok else "halted_daily_loss",
        "risk_per_trade_pct": risk_per_trade_pct,
        "max_daily_loss_pct": max_daily_loss_pct,
        "new_trades_allowed": not bool(rec.get("new_trades_blocked")),
    }

    return {
        "ok": True,
        "phase": 7,
        "step": "7.1",
        "engine": "admin_control_center_v1",
        "product": "AI Expert Futures Trading System",
        "note": "Control Center — Analysis Engine decisions are not hidden from admin",
        "fields": list(CONTROL_CENTER_FIELDS),
        "total_account_balance": total_balance,
        "available_balance": round(available, 4),
        "used_margin": round(used, 4),
        "unrealized_pnl": round(unrealized, 4),
        "realized_pnl": realized_total,
        "daily_profit_loss": daily,
        "weekly_profit_loss": weekly,
        "monthly_profit_loss": monthly,
        "active_positions": len(open_positions),
        "open_orders": len(open_orders),
        "ai_scanner_status": scanner_status,
        "websocket_status": websocket_status,
        "exchange_api_status": api_status,
        "current_risk_status": risk_status,
        "positions_preview": [
            {
                "id": p.get("id"),
                "symbol": p.get("symbol"),
                "side": p.get("side"),
                "qty": p.get("qty"),
                "entry": p.get("entry"),
                "stop": p.get("stop"),
                "realized_pnl": p.get("realized_pnl"),
            }
            for p in open_positions[:20]
        ],
        "orders_preview": open_orders[:20],
        "hidden_from_admin": False,
        "rule": "first_page_exposes_all_control_kpis",
    }
