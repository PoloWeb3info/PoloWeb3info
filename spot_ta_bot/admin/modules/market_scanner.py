from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data import BinancePublicClient

router = APIRouter(prefix="/api/admin/market-scanner", tags=["Admin: Market Scanner"])


@router.get("/")
async def market_scanner(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    symbol = st.get("symbol") or "BTC/USDT"
    client = BinancePublicClient()
    try:
        ticker = client.fetch_ticker(symbol)
        book = client.fetch_order_book(symbol, limit=10)
        err = None
    except Exception as exc:  # noqa: BLE001
        ticker, book, err = {}, {}, str(exc)
    return {
        "module": "market_scanner",
        "ok": err is None,
        "symbol": symbol,
        "ticker": ticker,
        "order_book": {
            "mid": book.get("mid"),
            "spread_bps": book.get("spread_bps"),
            "best_bid": book.get("best_bid"),
            "best_ask": book.get("best_ask"),
        },
        "structure": (st.get("market") or {}).get("structure"),
        "support_resistance": (st.get("market") or {}).get("support_resistance"),
        "error": err,
        "api_monitor": client.monitor.as_dict(),
    }
