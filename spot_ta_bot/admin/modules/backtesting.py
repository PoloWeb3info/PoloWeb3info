from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data import BinancePublicClient
from spot_ta_bot.modules.backtest import run_backtest

router = APIRouter(prefix="/api/admin/backtesting", tags=["Admin: Backtesting"])


@router.get("/")
async def get_backtest(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {"module": "backtesting", "ok": True, "last_result": st.get("backtest")}


@router.post("/run")
async def run_now(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    symbol = st.get("symbol") or "BTC/USDT"
    client = BinancePublicClient()
    candles = client.fetch_klines(symbol, interval="5m", limit=200)
    result = run_backtest(candles, symbol=symbol, starting_capital=float((st.get("capital") or {}).get("starting_usdt") or 100))
    return {"module": "backtesting", "ok": True, "result": result}
