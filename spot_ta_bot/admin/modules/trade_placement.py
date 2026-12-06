"""PRD §11 — How the Bot Should Place a Trade (admin)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.trade_placement import TRADE_PLACEMENT_STEPS, evaluate_market_detection
from spot_ta_bot.modules.trade_placement.market_detection import (
    MARKET_DETECTION_CHECKS,
    CHECK_LABELS,
    load_market_detections,
)

router = APIRouter(prefix="/api/admin/trade-placement", tags=["Admin: Trade Placement §11"])


@router.get("/")
async def trade_placement_overview(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "steps": list(TRADE_PLACEMENT_STEPS),
        "hard_rule": "no_immediate_buy_on_single_indicator",
        "note": (
            "Bot must not place a BUY immediately when RSI crosses 30 or when a "
            "single indicator changes direction. Complete signal-to-execution workflow required."
        ),
        "step_1_checks": [
            {"id": c, "label": CHECK_LABELS.get(c, c)} for c in MARKET_DETECTION_CHECKS
        ],
        "status": st.get("trade_placement"),
        "market_detection": st.get("market_detection"),
        "features": [
            "market_detection_step_1",
            "opportunity_not_order",
            "rsi_oversold_not_buy_alone",
            "complete_workflow_required",
        ],
    }


@router.get("/market-detection")
async def market_detection_live(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    analysis_raw = st.get("analysis") or {}
    market_raw = st.get("market") or {}
    mtf = st.get("multi_timeframe") or {}
    ind_raw = analysis_raw.get("indicators") or {}
    indicators = ind_raw if "values" in ind_raw else {"ready": True, "values": ind_raw}
    analysis = AnalysisSnapshot(
        symbol=str(st.get("symbol") or "BTC/USDT"),
        ready=bool(analysis_raw.get("ready", True)),
        indicators=indicators,
        regression=analysis_raw.get("regression") or {},
    )
    market = MarketSnapshot(
        symbol=str(st.get("symbol") or "BTC/USDT"),
        ready=bool(market_raw.get("ready", True)),
        structure=market_raw.get("structure") or {},
        support_resistance=market_raw.get("support_resistance") or {},
        market_structure=market_raw.get("market_structure") or {},
        order_book=market_raw.get("order_book") or {},
        volume=market_raw.get("volume") or {},
        volatility=market_raw.get("volatility") or {},
    )
    detection = evaluate_market_detection(
        symbol=str(st.get("symbol") or "BTC/USDT"),
        analysis=analysis,
        market=market,
        mtf=mtf if isinstance(mtf, dict) else {},
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "1_market_detection",
        "detection": detection.as_dict(),
        "places_order": False,
    }


@router.get("/detections")
async def detection_history(_: None = Depends(require_admin), limit: int = 50) -> dict:
    data = load_market_detections(limit=max(1, min(int(limit), 500)))
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "count": len(data.get("detections") or []),
        "detections": data.get("detections") or [],
        "path": data.get("path"),
    }
