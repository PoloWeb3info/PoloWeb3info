"""Step 7.3 — Live Trading Page payload.

Paper-mode open-position control surface. Liquidation price is a modelled
leverage proxy (not exchange-exact). Closes use mark price — never invent fills.
"""

from __future__ import annotations

from typing import Any, Callable


LIVE_TRADING_FIELDS = (
    "symbol",
    "side",
    "entry_average_price",
    "mark_price",
    "liquidation_price",
    "current_pnl",
    "current_sl",
    "active_tp",
    "remaining_quantity",
    "leverage",
    "margin_used",
)

LIVE_TRADING_ACTIONS = (
    "manual_close",
    "partial_close",
    "modify_sl_tp",
)


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def estimate_liquidation_price(
    *,
    side: str,
    entry: float,
    leverage: float,
) -> dict[str, Any]:
    """Modelled liq proxy: long ≈ entry*(1-1/L), short ≈ entry*(1+1/L)."""
    lev = max(1.0, float(leverage or 1.0))
    dist = 1.0 / lev
    side_u = (side or "LONG").upper()
    if side_u == "SHORT":
        px = entry * (1.0 + dist)
        kind = "modelled_short_liq"
    else:
        px = entry * (1.0 - dist)
        kind = "modelled_long_liq"
    return {
        "price": round(px, 8),
        "leverage": lev,
        "kind": kind,
        "source": "leverage_proxy",
        "estimated": True,
        "note": "Modelled proxy — not exchange-exact liquidation price",
    }


def unrealized_pnl(*, side: str, entry: float, mark: float, qty: float) -> float:
    sign = 1.0 if (side or "LONG").upper() == "LONG" else -1.0
    return round((mark - entry) * qty * sign, 6)


def active_tp_summary(pos: dict[str, Any]) -> dict[str, Any]:
    mtp = pos.get("multi_tp") or {}
    targets = list(mtp.get("targets") or pos.get("tps") or [])
    active = []
    next_tp = None
    for t in targets:
        if not isinstance(t, dict):
            continue
        st = str(t.get("status") or "pending").lower()
        row = {
            "label": t.get("label") or t.get("name"),
            "price": t.get("price"),
            "close_pct": t.get("close_pct") or t.get("exit_pct"),
            "status": st,
        }
        if st in {"pending", "open", "active", "new", ""}:
            active.append(row)
            if next_tp is None:
                next_tp = row
        elif st not in {"filled", "hit", "done", "cancelled"}:
            active.append(row)
    return {
        "next": next_tp,
        "active": active,
        "all": [
            {
                "label": t.get("label") or t.get("name"),
                "price": t.get("price"),
                "close_pct": t.get("close_pct") or t.get("exit_pct"),
                "status": t.get("status"),
            }
            for t in targets
            if isinstance(t, dict)
        ],
        "count_active": len(active),
    }


def enrich_position(
    pos: dict[str, Any],
    *,
    leverage: float,
    mark_fn: Callable[[str], float | None] | None = None,
    paper_mode: bool = True,
) -> dict[str, Any]:
    symbol = str(pos.get("symbol") or "")
    side = str(pos.get("side") or "LONG").upper()
    entry = float(_f(pos.get("entry"), 0.0) or 0.0)
    qty = float(_f(pos.get("qty"), 0.0) or 0.0)
    lev = max(
        1.0,
        float(_f(pos.get("leverage"), leverage) or leverage or 5.0),
    )
    mark = _f(pos.get("mark_price"))
    if mark is None and mark_fn is not None and symbol:
        try:
            mark = mark_fn(symbol)
        except Exception:  # noqa: BLE001
            mark = None
    if mark is None:
        mark = entry
    mark = float(mark)
    stop = _f(pos.get("stop"))
    sm = pos.get("stop_mgmt") or {}
    if sm.get("effective_stop") is not None:
        stop = _f(sm.get("effective_stop"), stop)
    margin = abs(qty * entry) / lev if lev else 0.0
    if pos.get("unRealizedProfit") is not None:
        pnl = round(float(pos.get("unRealizedProfit") or 0), 6)
    else:
        pnl = unrealized_pnl(side=side, entry=entry, mark=mark, qty=qty)
    liq = estimate_liquidation_price(side=side, entry=entry, leverage=lev)
    tp = active_tp_summary(pos)
    return {
        "id": pos.get("id"),
        "symbol": symbol,
        "side": side,
        "status": pos.get("status") or "open",
        "entry_average_price": round(entry, 8),
        "mark_price": round(mark, 8),
        "liquidation_price": liq["price"],
        "liquidation": liq,
        "current_pnl": pnl,
        "realized_pnl": _f(pos.get("realized_pnl"), 0.0),
        "current_sl": stop,
        "active_tp": tp,
        "remaining_quantity": round(qty, 8),
        "initial_quantity": _f(pos.get("initial_qty"), qty),
        "leverage": lev,
        "margin_used": round(margin, 4),
        "opened_at": pos.get("opened_at"),
        "actions": {
            "manual_close": True,
            "partial_close": True,
            "modify_sl_tp": True,
        },
        "paper_mode": bool(paper_mode),
        "fills_invented": False,
    }


def build_live_trading_page(
    *,
    open_positions: list[dict[str, Any]],
    leverage: float,
    mark_fn: Callable[[str], float | None] | None,
    paper_mode: bool = True,
    live_armed: bool = False,
) -> dict[str, Any]:
    rows = [
        enrich_position(
            p, leverage=leverage, mark_fn=mark_fn, paper_mode=paper_mode
        )
        for p in open_positions
        if str(p.get("status") or "open") == "open"
    ]
    total_pnl = round(sum(float(r.get("current_pnl") or 0) for r in rows), 6)
    total_margin = round(sum(float(r.get("margin_used") or 0) for r in rows), 4)
    return {
        "ok": True,
        "phase": 7,
        "step": "7.3",
        "engine": "live_trading_page_v1",
        "product": "AI Expert Futures Trading System",
        "paper_mode": paper_mode,
        "live_armed": bool(live_armed),
        "note": (
            "Live Trading Page — exchange positions"
            if not paper_mode
            else "Paper Live Trading Page — open positions control; liq price is modelled proxy"
        ),
        "fields": list(LIVE_TRADING_FIELDS),
        "actions": list(LIVE_TRADING_ACTIONS),
        "open_positions": rows,
        "position_count": len(rows),
        "total_unrealized_pnl": total_pnl,
        "total_margin_used": total_margin,
        "rule": "mark_price_closes_only_never_invent_fills",
        "fills_invented": False,
        "hidden_from_admin": False,
    }
