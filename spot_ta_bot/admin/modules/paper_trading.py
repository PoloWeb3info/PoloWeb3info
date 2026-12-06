from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.strategy_controls import load_controls
from spot_ta_bot.modules.trading_modes import TradingModesConfig, TradingModesEngine

router = APIRouter(prefix="/api/admin/paper-trading", tags=["Admin: Paper Trading"])


@router.get("/")
async def paper_trading(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    ctrl = load_controls()
    eng = TradingModesEngine(TradingModesConfig())
    mode = eng.resolve_mode(st.get("trading_mode") or "simulation")
    testing = eng.testing_progress(last_backtest=st.get("backtest"))
    return {
        "module": "paper_trading",
        "ok": True,
        "prd_section": 14,
        "mode": "2",
        "mode_id": "live_market_paper_trading",
        "title": "Live Market Paper Trading",
        "features": [
            "real_binance_market_data",
            "simulated_order_execution",
            "simulated_balance",
            "simulated_commission",
            "simulated_position_management",
            "full_trade_analytics",
        ],
        "enabled": ctrl.paper_trading_enabled and ctrl.master_enabled,
        "controls": ctrl.as_dict(),
        "trading_mode": st.get("trading_mode"),
        "effective_execution_mode": st.get("effective_execution_mode"),
        "resolved": mode,
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt"),
        "last_execution": st.get("execution"),
        "testing": testing,
        "note": "Mode 2 uses real Binance public market data with fully simulated execution.",
    }
