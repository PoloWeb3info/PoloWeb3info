"""Futures-first execution status for operators."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/futures-execution", tags=["Admin: Futures Execution"])


@router.get("/")
async def futures_execution(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    market_type = str(st.get("market_type") or "futures").lower()
    futures_mode = market_type in {"futures", "usdtm", "perp", "perpetual", "fapi"}
    fut_gate: dict = {}
    fut_wallet: dict = {}
    if futures_mode:
        try:
            from spot_ta_bot.modules.futures.engine import futures_live_gate, futures_wallet_status

            fut_gate = futures_live_gate()
            fut_wallet = futures_wallet_status()
        except Exception as exc:  # noqa: BLE001
            fut_gate = {"allowed": False, "reason": f"futures_gate_error:{exc}"}

    signal = st.get("signal") or {}
    execution = st.get("execution") or {}
    tp = st.get("trade_placement") or {}
    return {
        "ok": True,
        "module": "futures_execution",
        "section": "futures_live_execution",
        "futures_mode": futures_mode,
        "market_type": market_type,
        "symbol": st.get("symbol") or st.get("primary_symbol"),
        "signal": {
            "action": signal.get("action"),
            "score": signal.get("score"),
            "executable_buy_candidate": signal.get("executable_buy_candidate"),
        },
        "futures_live_gate": fut_gate or None,
        "futures_wallet": {
            "futures_usdt_available": fut_wallet.get("futures_usdt_available"),
            "approx_max_notional_usdt": fut_wallet.get("approx_max_notional_usdt"),
            "futures_live_enabled": fut_wallet.get("futures_live_enabled"),
        }
        if fut_wallet
        else None,
        "last_execution_attempt": {
            "engine": execution.get("engine"),
            "gate": execution.get("gate"),
            "ok": execution.get("ok"),
            "executed": execution.get("executed"),
            "dry_run": execution.get("dry_run"),
            "reason": execution.get("reason"),
            "symbol": execution.get("symbol") or (execution.get("plan") or {}).get("symbol"),
        },
        "trade_placement": {
            "current_step": tp.get("current_step"),
            "blocked_reason": tp.get("blocked_reason"),
            "order_placed": tp.get("order_placed"),
            "fill_confirmed": tp.get("fill_confirmed"),
            "trade_completed": tp.get("trade_completed"),
        },
        "note": "Use this page as single source of truth for why a futures buy was or was not placed.",
    }
