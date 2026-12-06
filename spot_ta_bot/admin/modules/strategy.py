"""PRD §10 — Strategy Management admin API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.strategy_controls import load_controls, save_controls
from spot_ta_bot.modules.strategy_management import (
    STRATEGY_IDS,
    STRATEGY_LABELS,
    catalog_summary,
    evaluate_all_strategies,
    load_strategies,
    save_strategies,
    set_strategy_enabled,
    update_strategy,
)
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/strategy", tags=["Admin: Strategy Management"])


class StrategyUpdate(BaseModel):
    master_enabled: bool | None = None
    signal_strategy_enabled: bool | None = None
    auto_execute_enabled: bool | None = None
    sl_tp_enabled: bool | None = None
    backtest_enabled: bool | None = None
    paper_trading_enabled: bool | None = None
    live_strategy_enabled: bool | None = None


class StrategyPatch(BaseModel):
    enabled: bool | None = None
    min_signal_score: float | None = None
    timeframes: dict[str, Any] | None = None
    indicator_parameters: dict[str, Any] | None = None
    entry_conditions: list[str] | None = None
    exit_conditions: dict[str, Any] | None = None
    risk_reward: dict[str, Any] | None = None
    historical_performance: dict[str, Any] | None = None
    paper_trading_stats: dict[str, Any] | None = None


class EnableBody(BaseModel):
    enabled: bool = True


@router.get("/")
async def get_strategy(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    summary = catalog_summary()
    return {
        "module": "strategy",
        "ok": True,
        "section": "10_strategy_management",
        "controls": load_controls().as_dict(),
        "catalog": summary,
        "strategies": summary["strategies"],
        "dedupe": summary.get("dedupe"),
        "status_evaluation": (st.get("strategies") or {}).get("evaluation"),
        "features": [
            "strategy_a_ema_rsi_pullback",
            "strategy_b_regression_channel_reclaim",
            "strategy_c_volume_breakout_retest",
            "strategy_d_bollinger_mean_reversion",
            "per_strategy_enable",
            "timeframe_configuration",
            "indicator_parameters",
            "entry_exit_conditions",
            "minimum_signal_score",
            "risk_reward_configuration",
            "historical_performance",
            "paper_trading_statistics",
            "single_winner_dedupe",
        ],
        "note": "Strategies must not duplicate the same signal and create multiple orders for one market event.",
    }


@router.post("/")
async def set_strategy(body: StrategyUpdate, _: None = Depends(require_admin)) -> dict:
    ctrl = load_controls()
    data = body.model_dump(exclude_none=True)
    if data.get("live_strategy_enabled") is True and not security_state().live_orders_allowed:
        raise HTTPException(status_code=403, detail="Live strategy blocked by security/legal gate")
    for k, v in data.items():
        setattr(ctrl, k, v)
    save_controls(ctrl)
    return {"module": "strategy", "ok": True, "controls": ctrl.as_dict()}


@router.get("/catalog")
async def strategy_catalog(_: None = Depends(require_admin)) -> dict:
    return {"ok": True, "module": "strategy", **catalog_summary()}


@router.put("/catalog")
async def replace_catalog(body: dict[str, Any], _: None = Depends(require_admin)) -> dict:
    current = load_strategies()
    if "strategies" in body and isinstance(body["strategies"], dict):
        for sid, patch in body["strategies"].items():
            if sid in STRATEGY_IDS and isinstance(patch, dict):
                current["strategies"][sid] = {
                    **current["strategies"][sid],
                    **{k: v for k, v in patch.items() if k != "id"},
                }
    if "dedupe" in body and isinstance(body["dedupe"], dict):
        current["dedupe"] = {**current.get("dedupe", {}), **body["dedupe"]}
    saved = save_strategies(current)
    return {"ok": True, "module": "strategy", "catalog": catalog_summary(saved)}


@router.get("/evaluate")
async def live_evaluate(_: None = Depends(require_admin)) -> dict:
    """Evaluate A–D against current status snapshots (read-only)."""
    st = current_status()
    analysis_raw = st.get("analysis") or {}
    market_raw = st.get("market") or {}
    mtf = st.get("multi_timeframe") or {}
    # status.json flattens indicator values; AnalysisSnapshot expects {{values:…}}
    ind_raw = analysis_raw.get("indicators") or {}
    if "values" in ind_raw:
        indicators = ind_raw
    else:
        indicators = {"ready": True, "values": ind_raw, "config": analysis_raw.get("indicator_config") or {}}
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
    equity = float(((st.get("capital") or {}).get("equity_usdt")) or 100.0)
    evaluation = evaluate_all_strategies(
        analysis=analysis,
        market=market,
        mtf=mtf if isinstance(mtf, dict) else {},
        equity_usdt=equity,
    )
    return {
        "ok": True,
        "module": "strategy",
        "section": "10_strategy_management",
        "symbol": st.get("symbol"),
        "evaluation": evaluation,
        "catalog": catalog_summary(),
    }


@router.get("/{strategy_id}")
async def get_one(strategy_id: str, _: None = Depends(require_admin)) -> dict:
    if strategy_id not in STRATEGY_IDS:
        raise HTTPException(status_code=404, detail="unknown_strategy")
    catalog = load_strategies()
    return {
        "ok": True,
        "module": "strategy",
        "section": "10_strategy_management",
        "strategy": catalog["strategies"][strategy_id],
        "label": STRATEGY_LABELS.get(strategy_id),
    }


@router.post("/{strategy_id}")
async def patch_one(strategy_id: str, body: StrategyPatch, _: None = Depends(require_admin)) -> dict:
    if strategy_id not in STRATEGY_IDS:
        raise HTTPException(status_code=404, detail="unknown_strategy")
    try:
        catalog = update_strategy(strategy_id, body.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "ok": True,
        "module": "strategy",
        "strategy": catalog["strategies"][strategy_id],
        "catalog": catalog_summary(catalog),
    }


@router.post("/{strategy_id}/enable")
async def enable_one(strategy_id: str, body: EnableBody, _: None = Depends(require_admin)) -> dict:
    if strategy_id not in STRATEGY_IDS:
        raise HTTPException(status_code=404, detail="unknown_strategy")
    catalog = set_strategy_enabled(strategy_id, body.enabled)
    return {
        "ok": True,
        "module": "strategy",
        "strategy_id": strategy_id,
        "enabled": body.enabled,
        "strategy": catalog["strategies"][strategy_id],
    }
