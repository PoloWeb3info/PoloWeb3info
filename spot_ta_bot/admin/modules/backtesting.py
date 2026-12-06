from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data import BinancePublicClient
from spot_ta_bot.modules.backtest import run_backtest
from spot_ta_bot.modules.trading_modes import TradingModesConfig, TradingModesEngine

router = APIRouter(prefix="/api/admin/backtesting", tags=["Admin: Backtesting"])


@router.get("/")
async def get_backtest(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    eng = TradingModesEngine(TradingModesConfig())
    return {
        "module": "backtesting",
        "ok": True,
        "prd_section": 14,
        "mode": "1",
        "mode_id": "historical_backtesting",
        "title": "Historical Backtesting",
        "features": [
            "historical_ohlcv",
            "historical_indicator_calculations",
            "regression_channel_reconstruction",
            "realistic_fees",
            "spread_and_slippage_simulation",
            "partial_fill_assumptions",
            "out_of_sample_testing",
        ],
        "last_result": st.get("backtest"),
        "testing": eng.testing_progress(last_backtest=st.get("backtest")),
        "hard_rule": "Do not optimize parameters on the entire historical dataset then report on the same dataset.",
    }


@router.post("/run")
async def run_now(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    symbol = st.get("symbol") or "BTC/USDT"
    client = BinancePublicClient()
    # Prefer daily bars for Mode 1 so 6–12 month history is reachable (Binance ~1000/req)
    candles = client.fetch_klines(symbol, interval="1d", limit=365)
    interval_minutes = 1440.0
    if len(candles) < 80:
        candles = client.fetch_klines(symbol, interval="1h", limit=1000)
        interval_minutes = 60.0
    result = run_backtest(
        candles,
        symbol=symbol,
        starting_capital=float((st.get("capital") or {}).get("starting_usdt") or 100),
        interval_minutes=interval_minutes,
    )
    return {
        "module": "backtesting",
        "ok": True,
        "mode": "1",
        "result": result,
        "performance_reported_on": result.get("performance_reported_on"),
        "anti_overfit_ok": result.get("anti_overfit_ok"),
    }
