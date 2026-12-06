"""PRD §11 — How the Bot Should Place a Trade (admin)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.execution.engine import Portfolio
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.trade_placement import (
    RISK_VALIDATION_CHECKS,
    TRADE_PLACEMENT_STEPS,
    RiskValidationConfig,
    create_buy_candidate,
    evaluate_market_detection,
    evaluate_risk_validation,
    load_buy_candidates,
)
from spot_ta_bot.modules.trade_placement.market_detection import (
    MARKET_DETECTION_CHECKS,
    CHECK_LABELS,
    load_market_detections,
)
from spot_ta_bot.modules.trade_placement.risk_validation import CHECK_LABELS as RISK_CHECK_LABELS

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
        "step_3_checks": [
            {"id": c, "label": RISK_CHECK_LABELS.get(c, c)} for c in RISK_VALIDATION_CHECKS
        ],
        "status": st.get("trade_placement"),
        "market_detection": st.get("market_detection"),
        "buy_candidate": st.get("buy_candidate"),
        "risk_validation": st.get("risk_validation"),
        "step_2_example_shape": {
            "Symbol": "BTCUSDT",
            "Direction": "BUY",
            "Strategy": "Regression Pullback",
            "Signal Score": "86/100",
            "Timeframe": "5m",
            "Signal Status": "Qualified",
            "note": "Illustrative example — not an actual market signal.",
        },
        "features": [
            "market_detection_step_1",
            "signal_creation_step_2",
            "risk_validation_step_3",
            "reject_if_any_risk_condition_fails",
            "buy_candidate_not_order",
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


@router.get("/signal-creation")
async def signal_creation_live(_: None = Depends(require_admin)) -> dict:
    """Return latest BUY candidate from status, or assemble from live signal block."""
    st = current_status()
    existing = st.get("buy_candidate")
    if existing:
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "2_signal_creation",
            "candidate": existing,
            "places_order": False,
            "illustrative_note": "PRD example scores are illustrative, not live market signals.",
        }
    sig = st.get("signal") or {}
    scored = {
        "action": sig.get("action"),
        "score": sig.get("score"),
        "classification": sig.get("classification"),
        "classification_label": sig.get("classification_label"),
        "signal_id": sig.get("signal_id"),
        "strategy_id": sig.get("strategy_id"),
        "allow_trade": sig.get("allow_trade"),
        "executable_buy_candidate": sig.get("executable_buy_candidate"),
        "market_detection": st.get("market_detection") or {},
        "strategy_evaluation": ((st.get("strategies") or {}).get("evaluation") or {}),
        "reasons": sig.get("reasons") or [],
    }
    cand = create_buy_candidate(
        symbol=str(st.get("symbol") or "BTC/USDT"),
        scored=scored,
        market_detection=st.get("market_detection") or {},
        timeframe=str(sig.get("strategy_timeframe") or "5m"),
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "2_signal_creation",
        "candidate": None if cand is None else cand.as_dict(),
        "places_order": False,
        "illustrative_note": "PRD example scores are illustrative, not live market signals.",
    }


@router.get("/candidates")
async def candidate_history(_: None = Depends(require_admin), limit: int = 50) -> dict:
    data = load_buy_candidates(limit=max(1, min(int(limit), 500)))
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "2_signal_creation",
        "count": len(data.get("candidates") or []),
        "candidates": data.get("candidates") or [],
        "path": data.get("path"),
    }


@router.get("/risk-validation")
async def risk_validation_live(_: None = Depends(require_admin)) -> dict:
    """Run §11 Step 3 Risk Engine checklist against current portfolio + candidate."""
    st = current_status()
    existing = st.get("risk_validation")
    if existing and existing.get("checks"):
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "3_risk_validation",
            "validation": existing,
            "places_order": False,
            "hard_rule": "reject_if_any_risk_condition_fails",
        }

    capital = st.get("capital") or {}
    equity = float(capital.get("equity_usdt") or 100.0)
    quote = float(capital.get("quote_usdt") or equity)
    starting = float(capital.get("starting_usdt") or equity)
    portfolio = Portfolio(
        quote_usdt=quote,
        starting_capital_usdt=starting,
    )
    # equity is computed from quote; seed quote to match reported equity when flat
    if abs(portfolio.equity_usdt - equity) > 0.01 and portfolio.position is None:
        portfolio.quote_usdt = equity

    scored = {
        "action": (st.get("signal") or {}).get("action"),
        "executable_buy_candidate": (st.get("signal") or {}).get("executable_buy_candidate"),
        "strategy_evaluation": ((st.get("strategies") or {}).get("evaluation") or {}),
        "buy_candidate": st.get("buy_candidate"),
    }
    buy_candidate = st.get("buy_candidate") or {}
    # If we have a candidate, treat as BUY path for checklist evaluation
    if buy_candidate and not scored.get("action"):
        scored["action"] = "buy"

    validation = evaluate_risk_validation(
        portfolio=portfolio,
        cfg=RiskValidationConfig(),
        buy_candidate=buy_candidate if isinstance(buy_candidate, dict) else {},
        scored=scored,
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "3_risk_validation",
        "validation": validation.as_dict(),
        "checklist": [{"id": c, "label": RISK_CHECK_LABELS.get(c, c)} for c in RISK_VALIDATION_CHECKS],
        "places_order": False,
        "hard_rule": "reject_if_any_risk_condition_fails",
    }
