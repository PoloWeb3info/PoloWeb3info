"""Admin: PRD §14 Paper Trading and Backtesting modes."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.trading_modes import (
    TRADING_MODES,
    TradingModesConfig,
    TradingModesEngine,
    run_historical_backtest,
)
from spot_ta_bot.market_data import BinancePublicClient
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/trading-modes", tags=["Admin: Trading Modes"])


def _engine() -> TradingModesEngine:
    return TradingModesEngine(TradingModesConfig())


@router.get("/")
async def trading_modes_overview(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    eng = _engine()
    requested = st.get("trading_mode") or "simulation"
    snap = eng.snapshot(requested_mode=requested, last_backtest=st.get("backtest"))
    return {
        "module": "trading_modes",
        "ok": True,
        "prd_section": 14,
        "modes": list(TRADING_MODES),
        "resolved": snap["resolved"],
        "live_gate": snap["live_gate"],
        "testing": snap["testing"],
        "config": TradingModesConfig().as_dict(),
        "security": {
            "live_orders_allowed": security_state().live_orders_allowed,
            "reason": security_state().reason,
        },
        "last_backtest": st.get("backtest"),
        "effective_execution_mode": st.get("effective_execution_mode"),
    }


@router.get("/catalog")
async def trading_modes_catalog(_: None = Depends(require_admin)) -> dict:
    return {"module": "trading_modes", **_engine().catalog()}


@router.get("/testing")
async def trading_modes_testing(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    fills = 0
    ex = st.get("execution") or {}
    fills = int(ex.get("fills") or ex.get("fill_count") or 0)
    progress = _engine().testing_progress(last_backtest=st.get("backtest"), paper_fills=fills)
    return {"module": "trading_modes", "ok": True, "testing": progress}


@router.post("/backtest/run")
async def trading_modes_backtest_run(_: None = Depends(require_admin)) -> dict:
    """Mode 1 historical backtest with OOS + walk-forward (admin trigger)."""
    st = current_status()
    symbol = st.get("symbol") or "BTC/USDT"
    client = BinancePublicClient()
    # Daily bars ≈ 12 months in one request; fall back to 1h if unavailable
    candles = client.fetch_klines(symbol, interval="1d", limit=365)
    interval_minutes = 1440.0
    if len(candles) < 80:
        candles = client.fetch_klines(symbol, interval="1h", limit=1000)
        interval_minutes = 60.0
    result = run_historical_backtest(
        candles,
        symbol=symbol,
        starting_capital=float((st.get("capital") or {}).get("starting_usdt") or 100),
        interval_minutes=interval_minutes,
    )
    return {
        "module": "trading_modes",
        "ok": bool(result.get("ok")),
        "mode": "1",
        "result": result,
        "testing": _engine().testing_progress(last_backtest=result),
    }
