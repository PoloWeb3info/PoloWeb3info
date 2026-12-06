"""PRD §9 — Signal Generation Engine admin API."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.signals.engine import FACTOR_PURPOSE, SIGNAL_INPUT_FACTORS
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/signals", tags=["Admin: Signal Generation Engine"])


@router.get("/")
async def signals(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    reg = (st.get("analysis") or {}).get("regression") or {}
    channel_signals = reg.get("channel_signals") or {}
    sig = st.get("signal") or {}
    bot = get_bot()
    engine = None
    if bot is not None and hasattr(bot.backend, "signal_scoring"):
        engine = getattr(bot.backend.signal_scoring, "_engine", None) or getattr(
            bot.backend.signal_scoring, "engine", None
        )
    catalog = (
        engine.input_catalog()
        if engine is not None and hasattr(engine, "input_catalog")
        else [{"id": f, "purpose": FACTOR_PURPOSE.get(f, "")} for f in SIGNAL_INPUT_FACTORS]
    )
    return {
        "module": "signals",
        "ok": True,
        "title": "Signal Generation Engine",
        "section": "9_signal_generation_engine",
        "sections": ["9_signal_generation_engine", "5.4_regression_channel_trading_signals"],
        "centralized": True,
        "note": "Every strategy sends analysis to this engine; factors are combined here.",
        "signal": sig,
        "symbol": st.get("symbol"),
        "price": st.get("price"),
        "required_confirmations": sig.get("required_confirmations"),
        "factor_breakdown": sig.get("factor_breakdown") or [],
        "inputs_used": sig.get("inputs_used") or list(SIGNAL_INPUT_FACTORS),
        "input_catalog": catalog,
        "regression_channel_signals": channel_signals,
        "spot_only": True,
        "never_opens_short": True,
        "features": [
            "centralized_signal_engine",
            "strategy_submissions",
            "regression_trend",
            "ema",
            "rsi",
            "macd",
            "bollinger_bands",
            "volume",
            "adx",
            "atr",
            "vwap",
            "market_structure",
            "multi_timeframe_trend",
            "liquidity",
            "spread",
            "spot_only_no_short",
        ],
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


@router.get("/inputs")
async def signal_inputs(_: None = Depends(require_admin)) -> dict:
    return {
        "ok": True,
        "module": "signals",
        "section": "9_signal_generation_engine",
        "inputs": [{"id": f, "purpose": FACTOR_PURPOSE.get(f, "")} for f in SIGNAL_INPUT_FACTORS],
    }
