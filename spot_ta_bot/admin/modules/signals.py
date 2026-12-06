from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/signals", tags=["Admin: Signal Management"])


@router.get("/")
async def signals(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    reg = (st.get("analysis") or {}).get("regression") or {}
    channel_signals = reg.get("channel_signals") or {}
    return {
        "module": "signals",
        "ok": True,
        "section": "5.4_regression_channel_trading_signals",
        "signal": st.get("signal"),
        "symbol": st.get("symbol"),
        "price": st.get("price"),
        "required_confirmations": (st.get("signal") or {}).get("required_confirmations"),
        "regression_channel_signals": channel_signals,
        "spot_only": True,
        "never_opens_short": True,
        "signal_catalog": [
            {"code": "lower_channel_reclaim", "kind": "buy", "note": "Potential BUY"},
            {"code": "upper_channel_rejection", "kind": "exit", "note": "EXIT only — no short"},
            {"code": "regression_breakout_up", "kind": "breakout", "note": "Breakout candidate"},
            {"code": "regression_breakout_down", "kind": "breakout", "note": "EXIT candidate — no short"},
            {"code": "regression_retest_support", "kind": "continuation", "note": "Continuation"},
            {"code": "regression_retest_resistance", "kind": "continuation", "note": "EXIT candidate — no short"},
            {"code": "regression_trend_reversal_warning", "kind": "warning", "note": "Evaluate EXIT"},
        ],
    }
