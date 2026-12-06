"""PRD §11 — How the Bot Should Place a Trade (admin)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.execution.engine import Portfolio
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.trade_placement import (
    COMPLETION_ACTIONS,
    FAILURE_ACTIONS,
    FILL_RECORD_FIELDS,
    ORDER_STYLES,
    POSITION_SIZING_INPUTS,
    PROTECTION_ACTIONS,
    RISK_VALIDATION_CHECKS,
    TIMEOUT_ACTIONS,
    TRADE_PLACEMENT_STEPS,
    OrderPlacementConfig,
    PositionSizingConfig,
    ProtectionExitConfig,
    RiskValidationConfig,
    confirm_fill_from_execution,
    create_buy_candidate,
    evaluate_market_detection,
    evaluate_position_sizing,
    evaluate_protection_and_exit,
    evaluate_risk_validation,
    evaluate_trade_completion,
    load_buy_candidates,
    load_fill_confirmations,
    load_trade_completions,
    plan_order_placement,
)
from spot_ta_bot.modules.trade_placement.fill_confirmation import FIELD_LABELS as FILL_FIELD_LABELS
from spot_ta_bot.modules.trade_placement.trade_completion import ACTION_LABELS as COMPLETION_ACTION_LABELS
from spot_ta_bot.runtime_registry import get_bot
from spot_ta_bot.modules.trade_placement.market_detection import (
    MARKET_DETECTION_CHECKS,
    CHECK_LABELS,
    load_market_detections,
)
from spot_ta_bot.modules.trade_placement.position_sizing import INPUT_LABELS as SIZING_INPUT_LABELS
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
        "step_4_inputs": [
            {"id": i, "label": SIZING_INPUT_LABELS.get(i, i)} for i in POSITION_SIZING_INPUTS
        ],
        "step_5_styles": list(ORDER_STYLES),
        "step_5_timeout_policy": list(TIMEOUT_ACTIONS),
        "step_6_fields": [
            {"id": f, "label": FILL_FIELD_LABELS.get(f, f)} for f in FILL_RECORD_FIELDS
        ],
        "step_7_actions": list(PROTECTION_ACTIONS),
        "step_7_failure_actions": list(FAILURE_ACTIONS),
        "step_8_actions": [
            {"id": a, "label": COMPLETION_ACTION_LABELS.get(a, a)} for a in COMPLETION_ACTIONS
        ],
        "status": st.get("trade_placement"),
        "market_detection": st.get("market_detection"),
        "buy_candidate": st.get("buy_candidate"),
        "risk_validation": st.get("risk_validation"),
        "position_sizing": st.get("position_sizing"),
        "order_placement": st.get("order_placement"),
        "fill_confirmation": st.get("fill_confirmation"),
        "protection_and_exit": st.get("protection_and_exit"),
        "trade_completion": st.get("trade_completion"),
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
            "position_sizing_step_4",
            "order_placement_step_5",
            "fill_confirmation_step_6",
            "protection_and_exit_step_7",
            "trade_completion_step_8",
            "submitted_order_is_not_completed_trade",
            "protection_required_after_fill",
            "close_records_realized_net_not_gross_alone",
            "prefer_limit_post_only",
            "do_not_chase_price",
            "never_blindly_resubmit",
            "not_stop_loss_pct_alone",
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
        timeframe=str(sig.get("strategy_timeframe") or "15m"),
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


@router.get("/position-sizing")
async def position_sizing_live(_: None = Depends(require_admin)) -> dict:
    """Run §11 Step 4 position sizing with full risk economics."""
    st = current_status()
    existing = st.get("position_sizing")
    if existing and existing.get("prices"):
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "4_position_sizing",
            "sizing": existing,
            "places_order": False,
            "hard_rule": "not_stop_loss_pct_alone",
        }

    capital = st.get("capital") or {}
    equity = float(capital.get("equity_usdt") or 100.0)
    quote = float(capital.get("quote_usdt") or equity)
    starting = float(capital.get("starting_usdt") or equity)
    portfolio = Portfolio(quote_usdt=quote, starting_capital_usdt=starting)
    if abs(portfolio.equity_usdt - equity) > 0.01 and portfolio.position is None:
        portfolio.quote_usdt = equity

    price = float(
        ((st.get("signal") or {}).get("analysis_snapshot") or {}).get("price")
        or (st.get("price") or 0)
        or 0
    )
    scored = {
        "action": (st.get("signal") or {}).get("action") or "buy",
        "executable_buy_candidate": True,
        "price": price,
        "strategy_evaluation": ((st.get("strategies") or {}).get("evaluation") or {}),
        "risk_validation": st.get("risk_validation") or {},
        "buy_candidate": st.get("buy_candidate") or {"direction": "BUY"},
    }
    sizing = evaluate_position_sizing(
        portfolio=portfolio,
        cfg=PositionSizingConfig(),
        entry_price=price if price > 0 else 100.0,
        buy_candidate=scored.get("buy_candidate") or {},
        scored=scored,
        risk_validation=st.get("risk_validation") or {},
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "4_position_sizing",
        "sizing": sizing.as_dict(),
        "required_inputs": [
            {"id": i, "label": SIZING_INPUT_LABELS.get(i, i)} for i in POSITION_SIZING_INPUTS
        ],
        "places_order": False,
        "hard_rule": "not_stop_loss_pct_alone",
    }


@router.get("/order-placement")
async def order_placement_live(_: None = Depends(require_admin)) -> dict:
    """Return §11 Step 5 order placement plan (prefer limit/post-only; never chase)."""
    st = current_status()
    existing = st.get("order_placement")
    if existing and existing.get("style"):
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "5_order_placement",
            "plan": existing,
            "styles": list(ORDER_STYLES),
            "timeout_policy": list(TIMEOUT_ACTIONS),
            "places_order": False,
            "hard_rule": "do_not_chase_price;never_blindly_resubmit",
        }

    market = st.get("market") or {}
    book = market.get("order_book") or {}
    ps = st.get("position_sizing") or {}
    price = float(
        (ps.get("prices") or {}).get("entry_price")
        or ((st.get("signal") or {}).get("analysis_snapshot") or {}).get("price")
        or (st.get("price") or 0)
        or 100.0
    )
    qty = float(ps.get("quantity") or 0)
    size = float(ps.get("position_size_usdt") or 0)
    if qty <= 0 and size > 0 and price > 0:
        qty = size / price
    if size <= 0:
        size = 25.0
        qty = size / price if price > 0 else 0.0

    plan = plan_order_placement(
        entry_price=price,
        quantity=qty,
        position_size_usdt=size,
        order_book=book,
        cfg=OrderPlacementConfig(),
        allow_trade=True,
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "5_order_placement",
        "plan": plan.as_dict(),
        "styles": list(ORDER_STYLES),
        "timeout_policy": list(TIMEOUT_ACTIONS),
        "places_order": False,
        "hard_rule": "do_not_chase_price;never_blindly_resubmit",
    }


@router.get("/fill-confirmation")
async def fill_confirmation_live(_: None = Depends(require_admin)) -> dict:
    """§11 Step 6 — latest fill confirmation (submitted ≠ completed trade)."""
    st = current_status()
    existing = st.get("fill_confirmation")
    if existing and ("order_status" in existing or "confirmed" in existing):
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "6_fill_confirmation",
            "confirmation": existing,
            "recorded_fields": [
                {"id": f, "label": FILL_FIELD_LABELS.get(f, f)} for f in FILL_RECORD_FIELDS
            ],
            "places_order": False,
            "hard_rule": "submitted_order_is_not_completed_trade",
        }

    # Rebuild from status execution / capital fills if present
    exec_block = st.get("execution") or {}
    confirmation = confirm_fill_from_execution(
        exec_result=exec_block if isinstance(exec_block, dict) else {},
        pending_tick={},
        portfolio_fills=[],
        order_placement=st.get("order_placement") or {},
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "6_fill_confirmation",
        "confirmation": confirmation.as_dict(),
        "recorded_fields": [
            {"id": f, "label": FILL_FIELD_LABELS.get(f, f)} for f in FILL_RECORD_FIELDS
        ],
        "places_order": False,
        "hard_rule": "submitted_order_is_not_completed_trade",
    }


@router.get("/fill-confirmations")
async def fill_confirmation_history(_: None = Depends(require_admin), limit: int = 50) -> dict:
    data = load_fill_confirmations(limit=max(1, min(int(limit), 500)))
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "6_fill_confirmation",
        "count": len(data.get("confirmations") or []),
        "confirmations": data.get("confirmations") or [],
        "path": data.get("path"),
        "hard_rule": "submitted_order_is_not_completed_trade",
    }


@router.get("/protection-and-exit")
async def protection_and_exit_live(_: None = Depends(require_admin)) -> dict:
    """§11 Step 7 — protection status / evaluate against open position."""
    st = current_status()
    existing = st.get("protection_and_exit")
    if existing and ("protection_active" in existing or "actual_average_entry" in existing):
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "7_protection_and_exit",
            "protection": existing,
            "required_actions": list(PROTECTION_ACTIONS),
            "failure_actions": list(FAILURE_ACTIONS),
            "places_order": False,
            "hard_rule": "protection_required_after_fill;fail_stops_new_entries",
        }

    bot = get_bot()
    if bot is None:
        idle = evaluate_protection_and_exit(
            execution=None,
            fill_confirmation=st.get("fill_confirmation") or {},
            position_sizing=st.get("position_sizing") or {},
            cfg=ProtectionExitConfig(),
            mark_price=float(st.get("price") or 0) or None,
        )
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "7_protection_and_exit",
            "protection": idle.as_dict(),
            "required_actions": list(PROTECTION_ACTIONS),
            "failure_actions": list(FAILURE_ACTIONS),
            "places_order": False,
            "hard_rule": "protection_required_after_fill;fail_stops_new_entries",
        }

    result = evaluate_protection_and_exit(
        execution=bot.execution,
        fill_confirmation=st.get("fill_confirmation") or {},
        position_sizing=st.get("position_sizing") or {},
        cfg=ProtectionExitConfig(),
        mark_price=float(st.get("price") or bot.execution.portfolio.mark_px or 0) or None,
        trade_monitor=getattr(getattr(bot, "backend", None), "trade_monitor", None),
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "7_protection_and_exit",
        "protection": result.as_dict(),
        "required_actions": list(PROTECTION_ACTIONS),
        "failure_actions": list(FAILURE_ACTIONS),
        "places_order": False,
        "hard_rule": "protection_required_after_fill;fail_stops_new_entries",
    }


@router.get("/trade-completion")
async def trade_completion_live(_: None = Depends(require_admin)) -> dict:
    """§11 Step 8 — latest / evaluate trade completion from closed fills."""
    st = current_status()
    existing = st.get("trade_completion")
    if existing and ("completed" in existing or "realized_net_pnl_usdt" in existing):
        return {
            "ok": True,
            "module": "trade_placement",
            "section": "11_how_the_bot_should_place_a_trade",
            "step": "8_trade_completion",
            "completion": existing,
            "required_actions": list(COMPLETION_ACTIONS),
            "places_order": False,
            "hard_rule": "close_records_realized_net_not_gross_alone",
        }

    bot = get_bot()
    result = evaluate_trade_completion(
        execution=None if bot is None else bot.execution,
        fill_confirmation=st.get("fill_confirmation") or {},
        position_sizing=st.get("position_sizing") or {},
        scored=st.get("signal") or {},
        buy_candidate=st.get("buy_candidate"),
        market_detection=st.get("market_detection"),
        risk_validation=st.get("risk_validation"),
        order_placement=st.get("order_placement"),
        protection_and_exit=st.get("protection_and_exit"),
    )
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "8_trade_completion",
        "completion": result.as_dict(),
        "required_actions": list(COMPLETION_ACTIONS),
        "places_order": False,
        "hard_rule": "close_records_realized_net_not_gross_alone",
    }


@router.get("/trade-completions")
async def trade_completion_history(_: None = Depends(require_admin), limit: int = 50) -> dict:
    data = load_trade_completions(limit=max(1, min(int(limit), 500)))
    return {
        "ok": True,
        "module": "trade_placement",
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "8_trade_completion",
        "count": len(data.get("completions") or []),
        "completions": data.get("completions") or [],
        "path": data.get("path"),
        "hard_rule": "close_records_realized_net_not_gross_alone",
    }
