"""PRD §9 — Signal Generation Engine admin API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.analysis.multi_timeframe import MultiTimeframeConfig, fetch_and_analyze_mtf
from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression
from spot_ta_bot.modules.charting import analysis_candles_for_signals
from spot_ta_bot.modules.market.engine import MarketEngine
from spot_ta_bot.engines.signal_scoring_engine import SignalScoringEngine
from spot_ta_bot.modules.signals.engine import FACTOR_PURPOSE, SIGNAL_INPUT_FACTORS
from spot_ta_bot.modules.signals.regression_channel import detect_regression_channel_signals
from spot_ta_bot.modules.signals.mandatory_conditions import (
    MANDATORY_CONDITIONS,
    MandatoryConditionsConfig,
    CONDITION_LABELS,
    load_signal_snapshots,
)
from spot_ta_bot.modules.signals.scoring import SignalScoringConfig
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/signals", tags=["Admin: Signal Generation Engine"])


def _live_preview(symbol: str) -> dict:
    """Run §9 combine + §9.1 scoring on live market data (ignores strategy pause)."""
    bot = get_bot()
    client = bot.backend.market_data.client if bot is not None else BinancePublicClient()
    ind_cfg = bot.cfg.indicator if bot is not None else IndicatorConfig()
    reg_cfg = bot.cfg.regression if bot is not None else RegressionConfig()
    mtf_cfg = bot.cfg.multi_timeframe if bot is not None and hasattr(bot.cfg, "multi_timeframe") else MultiTimeframeConfig()
    scorer = (
        bot.backend.signal_scoring
        if bot is not None and hasattr(bot.backend, "signal_scoring")
        else SignalScoringEngine(ind_cfg, system_cfg=bot.cfg if bot is not None else None)
    )

    raw = client.fetch_klines(symbol, interval=getattr(bot.cfg, "kline_interval", None) if bot else "5m", limit=250)
    closed = analysis_candles_for_signals(raw)
    book = client.fetch_order_book(symbol, limit=20)
    ticker = client.fetch_ticker(symbol)
    ind = compute_indicators(closed, ind_cfg)
    reg = compute_regression(closed, reg_cfg)
    channel = detect_regression_channel_signals(
        candles=closed,
        regression=reg,
        indicators=ind,
        market={"structure": {}, "volume": {}, "order_book": book},
        enabled=True,
    )
    reg = {**reg, "channel_signals": channel}
    analysis = AnalysisSnapshot(symbol=symbol, indicators=ind, regression=reg, ready=bool(ind.get("ready") and reg.get("ready")))
    market = MarketEngine().evaluate(symbol, candles=closed, order_book=book, ticker=ticker)
    mtf = fetch_and_analyze_mtf(
        symbol=symbol,
        fetch_klines=client.fetch_klines,
        cfg=mtf_cfg,
        indicator_cfg=ind_cfg,
        regression_cfg=reg_cfg,
    )
    scored = scorer.score(
        symbol=symbol,
        analysis=analysis,
        market=market,
        strategy_enabled=True,
        mtf=mtf,
    )
    factors = list(scored.get("factor_breakdown") or [])
    scoring = scored.get("scoring") or {}
    return {
        "action": scored.get("action"),
        "allow_trade": scored.get("allow_trade"),
        "confidence": scored.get("confidence"),
        "score": scored.get("score"),
        "classification": scored.get("classification"),
        "classification_label": scored.get("classification_label"),
        "scoring": scoring,
        "score_authorizes_trade": False,
        "reasons": list(scored.get("reasons") or []),
        "confirmations": list(scored.get("confirmations") or []),
        "required_confirmations": scored.get("required_confirmations"),
        "factor_breakdown": factors,
        "inputs_used": list(scored.get("inputs_used") or []),
        "buy_factor_count": scored.get("buy_factor_count"),
        "sell_factor_count": scored.get("sell_factor_count"),
        "block_factor_count": scored.get("block_factor_count"),
        "mtf": {
            "ready": mtf.get("ready"),
            "confluence": mtf.get("confluence"),
            "direction": mtf.get("direction"),
        },
        "preview_note": "live_preview_ignores_strategy_pause;score_does_not_authorize_trade",
    }


@router.get("/")
async def signals(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    live: bool = Query(default=True),
) -> dict:
    st = current_status()
    reg = (st.get("analysis") or {}).get("regression") or {}
    channel_signals = reg.get("channel_signals") or {}
    sig = st.get("signal") or {}
    sym = symbol or st.get("symbol") or "BTC/USDT"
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
    live_preview = None
    if live:
        try:
            live_preview = _live_preview(sym)
        except Exception as exc:  # noqa: BLE001
            live_preview = {"ok": False, "error": str(exc)[:300]}

    scoring_cfg = SignalScoringConfig().normalized().as_dict()
    if bot is not None and hasattr(bot.backend, "signal_scoring"):
        sc = getattr(bot.backend.signal_scoring, "scoring_cfg", None)
        if sc is not None:
            scoring_cfg = sc.as_dict()

    return {
        "module": "signals",
        "ok": True,
        "title": "Signal Generation Engine",
        "section": "9_signal_generation_engine",
        "sections": [
            "9_signal_generation_engine",
            "9.1_signal_scoring",
            "9.2_mandatory_signal_conditions",
            "5.4_regression_channel_trading_signals",
        ],
        "centralized": True,
        "note": (
            "Every strategy sends analysis here. §9.1 score is an engineering filter only — "
            "it must not independently authorize a trade. §9.2 mandatory gates required for executable BUY."
        ),
        "symbol": sym,
        "price": st.get("price"),
        "signal": sig,
        "live_preview": live_preview,
        "scoring_config": scoring_cfg,
        "mandatory_conditions_config": MandatoryConditionsConfig().as_dict(),
        "score_authorizes_trade": False,
        "required_confirmations": (live_preview or sig).get("required_confirmations")
        if isinstance(live_preview, dict)
        else sig.get("required_confirmations"),
        "factor_breakdown": (live_preview or {}).get("factor_breakdown") or sig.get("factor_breakdown") or [],
        "inputs_used": (live_preview or {}).get("inputs_used") or sig.get("inputs_used") or list(SIGNAL_INPUT_FACTORS),
        "input_catalog": catalog,
        "regression_channel_signals": channel_signals,
        "spot_only": True,
        "never_opens_short": True,
        "features": [
            "centralized_signal_engine",
            "strategy_submissions",
            "signal_scoring_9_1",
            "weighted_score_100",
            "strong_qualified_reject_bands",
            "score_does_not_authorize_trade",
            "mandatory_signal_conditions_9_2",
            "unique_signal_ids",
            "analysis_snapshot_retention",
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
            "live_preview",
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


@router.get("/scoring")
async def signal_scoring_config(_: None = Depends(require_admin)) -> dict:
    bot = get_bot()
    cfg = SignalScoringConfig().normalized()
    if bot is not None and hasattr(bot.backend, "signal_scoring"):
        sc = getattr(bot.backend.signal_scoring, "scoring_cfg", None)
        if sc is not None:
            cfg = sc.normalized()
    return {
        "ok": True,
        "module": "signals",
        "section": "9.1_signal_scoring",
        "settings": cfg.as_dict(),
        "score_authorizes_trade": False,
        "note": "Initial engineering parameters, not proven probabilities of success.",
    }


@router.get("/mandatory")
async def mandatory_conditions(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    sig = st.get("signal") or {}
    return {
        "ok": True,
        "module": "signals",
        "section": "9.2_mandatory_signal_conditions",
        "conditions": [
            {"id": c, "label": CONDITION_LABELS.get(c, c)} for c in MANDATORY_CONDITIONS
        ],
        "config": MandatoryConditionsConfig().as_dict(),
        "status": sig.get("mandatory_conditions"),
        "signal_id": sig.get("signal_id"),
        "executable_buy_candidate": sig.get("executable_buy_candidate"),
        "analysis_snapshot_meta": sig.get("analysis_snapshot"),
        "note": "All ten conditions must pass before an executable BUY candidate.",
    }


@router.get("/snapshots")
async def signal_snapshots(_: None = Depends(require_admin), limit: int = 50) -> dict:
    data = load_signal_snapshots(limit=max(1, min(int(limit), 500)))
    return {
        "ok": True,
        "module": "signals",
        "section": "9.2_mandatory_signal_conditions",
        "count": len(data.get("snapshots") or []),
        "snapshots": data.get("snapshots") or [],
        "path": data.get("path"),
        "note": "Signals have unique IDs and retain a complete analysis snapshot.",
    }
