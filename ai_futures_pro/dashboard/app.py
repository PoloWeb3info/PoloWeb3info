"""AI Futures Pro command center — Phase 2 Admin API (FastAPI)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ai_futures_pro import __version__
from ai_futures_pro.config.settings import load_settings
from ai_futures_pro.dashboard.hub import Hub
from ai_futures_pro.security.auth import AuthSessions

# Load .env if present (simple parser — no python-dotenv dependency)
_env = Path(os.getenv("AI_FUTURES_PRO_ROOT") or Path.cwd()) / ".env"
if _env.exists():
    for line in _env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

settings = load_settings()
auth = AuthSessions(
    settings.admin_username, settings.admin_password, settings.session_secret
)
hub = Hub(settings)
app = FastAPI(title="AI Expert Futures Trading System", version=__version__)
STATIC = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


class LoginBody(BaseModel):
    username: str
    password: str


class SelectBody(BaseModel):
    symbol: str


class PartialCloseBody(BaseModel):
    position_id: str
    qty: float | None = None
    pct: float | None = None


class ModifySlTpBody(BaseModel):
    position_id: str
    stop: float | None = None
    take_profits: list[dict] | None = None


class PositionIdBody(BaseModel):
    position_id: str


class StrategyToggleBody(BaseModel):
    strategy_id: str
    enabled: bool


class RiskLimitsBody(BaseModel):
    maximum_risk_per_trade_pct: float | None = None
    maximum_daily_loss_pct: float | None = None
    maximum_open_positions: int | None = None
    maximum_concurrent_exposure_pct: float | None = None
    maximum_leverage: float | None = None
    maximum_spread_bps: float | None = None
    maximum_slippage_bps: float | None = None
    maximum_consecutive_losses: int | None = None
    daily_trading_limit: int | None = None
    emergency_stop: bool | None = None


class BoolFlagBody(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None
    active: bool | None = None


def _token(authorization: str | None, x_token: str | None) -> str | None:
    if x_token:
        return x_token
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return None


def _require(authorization: str | None = None, x_session_token: str | None = None) -> None:
    tok = _token(authorization, x_session_token)
    if not auth.valid(tok):
        raise HTTPException(status_code=401, detail="unauthorized")


@app.on_event("startup")
def _startup() -> None:
    hub.start()


@app.on_event("shutdown")
def _shutdown() -> None:
    hub.stop()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "service": "ai-futures-pro",
        "product": "AI Expert Futures Trading System",
        "version": __version__,
        "phase": 7,
        "paper_mode": settings.paper_mode,
        "trading_enabled": settings.trading_enabled,
        "legacy": False,
        "architecture": "phase7_admin_control_center",
        "step": "7.6",
        "steps": [
            "3.1",
            "3.2",
            "3.3",
            "3.4",
            "3.5",
            "4.1",
            "4.2",
            "4.3",
            "4.4",
            "5",
            "5.1",
            "5.2",
            "5.3",
            "5.4",
            "6",
            "6.1",
            "6.2",
            "6.3",
            "6.4",
            "6.5",
            "6.6",
            "7",
            "7.1",
            "7.2",
            "7.3",
            "7.4",
            "7.5",
            "7.6",
        ],
        "risk_per_trade_pct": settings.risk_per_trade_pct,
        "schedule_policy": "candle_close_event_interval",
        "db_namespace": settings.db_namespace,
        "app_root": str(settings.app_root),
        "storage": {
            "database_url_set": bool(settings.database_url),
            "redis_url_set": bool(settings.redis_url),
            "default_db": "sqlite_unless_DATABASE_URL",
            "default_cache": "memory_unless_REDIS_URL",
        },
    }


@app.post("/api/login")
def login(body: LoginBody) -> dict:
    if not auth.verify_login(body.username, body.password):
        raise HTTPException(status_code=401, detail="bad_credentials")
    return {"ok": True, "token": auth.issue()}


@app.get("/api/state")
def state(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    _require(authorization, x_session_token)
    return JSONResponse(hub.state())


@app.get("/api/control-center")
def control_center(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Phase 7 first-page Control Center KPIs — nothing important hidden."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.control_center(force_api_ping=True))


@app.get("/api/analysis")
def analysis_page(
    symbol: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.2 — advanced AI Analysis Page for selected coin."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.ai_analysis_page(symbol))


@app.get("/api/live-trading")
def live_trading(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.3 — Live Trading Page (paper open positions)."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.live_trading_page())


@app.post("/api/live-trading/close")
def live_trading_close(
    body: PositionIdBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return hub.manual_close_position(body.position_id)


@app.post("/api/live-trading/partial-close")
def live_trading_partial_close(
    body: PartialCloseBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return hub.partial_close_position(body.position_id, qty=body.qty, pct=body.pct)


@app.post("/api/live-trading/modify-sl-tp")
def live_trading_modify_sl_tp(
    body: ModifySlTpBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return hub.modify_position_sl_tp(
        body.position_id, stop=body.stop, take_profits=body.take_profits
    )


@app.get("/api/strategies")
def strategies(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.4 — Strategy Management table + backtest slots."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.strategy_management())


@app.post("/api/strategies/toggle")
def strategies_toggle(
    body: StrategyToggleBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return hub.set_strategy_enabled(body.strategy_id, body.enabled)


@app.get("/api/risk-controls")
def risk_controls(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.5 — Risk Control Center + Emergency Control Center."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.risk_control_center())


@app.post("/api/risk-controls/limits")
def risk_controls_limits(
    body: RiskLimitsBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return hub.update_risk_limits(patch)


@app.post("/api/risk-controls/bot-trading")
def risk_controls_bot_trading(
    body: BoolFlagBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    if body.enabled is None:
        raise HTTPException(status_code=400, detail="enabled_required")
    return hub.set_bot_trading(body.enabled)


@app.post("/api/risk-controls/emergency-pause")
def risk_controls_emergency_pause(
    body: BoolFlagBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    """Pause/resume new entries only — never cancels protective orders."""
    _require(authorization, x_session_token)
    if body.paused is None:
        raise HTTPException(status_code=400, detail="paused_required")
    return hub.set_emergency_pause(body.paused)


@app.post("/api/risk-controls/emergency-stop")
def risk_controls_emergency_stop(
    body: BoolFlagBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    if body.active is None:
        raise HTTPException(status_code=400, detail="active_required")
    return hub.set_emergency_stop(body.active)


@app.get("/api/trade-history")
def trade_history(
    limit: int = Query(default=50, ge=1, le=500),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.6 — Trade History & Performance."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.trade_history_performance(limit=limit))


@app.get("/api/architecture")
def architecture(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    st = hub.state()
    return {
        "ok": True,
        "phase": st.get("phase") or 7,
        "version": st.get("version"),
        "step": "7.6",
        "steps": [
            "3.1",
            "3.2",
            "3.3",
            "3.4",
            "3.5",
            "4.1",
            "4.2",
            "4.3",
            "4.4",
            "5",
            "5.1",
            "5.2",
            "5.3",
            "5.4",
            "6",
            "6.1",
            "6.2",
            "6.3",
            "6.4",
            "6.5",
            "6.6",
            "7",
            "7.1",
            "7.2",
            "7.3",
            "7.4",
            "7.5",
            "7.6",
        ],
        "components": st.get("architecture_map"),
        "ai_scanner": {
            "two_pass": True,
            "market_wide": True,
            "filters": 10,
            "top_n": "5-10",
            "selects_trade_coins": True,
            "idle_days_valid": True,
            "rule": "market_wide_ten_filters_then_top_5_10",
        },
        "ai_scoring": {
            "engine": "ai_scoring_model_v1",
            "weight_type": "engineering_initial",
            "not_profitability_proven": True,
            "trainable": True,
            "weights": {
                "market_structure": 20,
                "price_action_candle": 15,
                "trend_momentum": 15,
                "liquidity_analysis": 15,
                "futures_intelligence": 15,
                "volume_order_flow": 10,
                "volatility_risk": 10,
            },
            "total": 100,
            "rule": "engineering_weights_pending_oos_training",
        },
        "trade_decision": {
            "engine": "ai_trade_decision_v1",
            "thresholds": {
                "strong_setup": "85-100",
                "qualified_setup": "75-84",
                "watch_wait": "60-74",
                "no_trade": "<60",
            },
            "threshold_type": "initial_pending_backtest",
            "rule": "classification_thresholds_pending_backtest",
        },
        "ai_models": {
            "engine": "ai_model_stack_v1",
            "types": ["rule_based", "machine_learning", "ensemble"],
            "rule": "score_is_not_win_probability",
            "calibration": "historical_bucket_hit_rate",
            "note": "Calibrated P requires historical outcomes — raw model P ≠ win probability",
        },
        "position_sizing": {
            "step": "6.1",
            "engine": "position_sizing_v1",
            "risk_per_trade_pct": st.get("risk_per_trade_pct"),
            "capital": st.get("capital"),
            "schedule": st.get("position_sizing"),
            "leverage_increases_risk": False,
            "rule": "size_from_stop_loss_risk_budget",
            "paper_default_pct": 0.5,
        },
        "multi_entry": {
            "step": "6.2",
            "engine": "multi_entry_engine_v1",
            "allocations": {"E1": "40%", "E2": "35%", "E3": "25%"},
            "fills_guaranteed": False,
            "rule": "recalc_remaining_risk_before_each_entry",
        },
        "multi_tp": {
            "step": "6.3",
            "engine": "multi_tp_engine_v1",
            "allocations": {"TP1": "30%", "TP2": "30%", "TP3": "25%", "TP4": "15%"},
            "on_tp1_hit": [
                "partial_position_close",
                "realized_pnl_update",
                "remaining_position_risk_recalculate",
                "stop_loss_adjust",
            ],
            "rule": "partial_close_pnl_recalc_sl_adjust",
        },
        "stop_loss_management": {
            "step": "6.4",
            "engine": "stop_loss_manager_v1",
            "rules": [
                "initial_structural_sl",
                "atr_based_sl_validation",
                "exchange_side_protective_stop",
                "break_even_adjustment",
                "trailing_stop",
                "emergency_exit",
            ],
            "order_sync_required": True,
            "rule": "multi_rule_sl_with_order_sync",
            "note": "Multi-SL = management rules; single synced protective order prevents double-close",
        },
        "execution_safety": {
            "step": "6.5",
            "engine": "trade_execution_safety_v1",
            "checks": [
                "available_margin",
                "position_mode",
                "leverage",
                "tick_size",
                "lot_size",
                "minimum_notional",
                "slippage",
                "existing_position",
                "existing_orders",
            ],
            "confirmation_required": True,
            "assumed_success": False,
            "rule": "preflight_all_checks_then_await_exchange_confirmation",
        },
        "position_recovery": {
            "step": "6.6",
            "engine": "position_recovery_v1",
            "actions": [
                "reload_open_positions",
                "sync_existing_orders",
                "detect_missing_protective_orders",
                "duplicate_order_prevention",
                "state_recovery",
                "temporary_new_trade_block",
            ],
            "snapshot": st.get("position_recovery"),
            "new_trades_allowed": st.get("new_trades_allowed"),
            "rule": "exchange_positions_orders_are_source_of_truth",
        },
        "admin_control_center": {
            "step": "7.1",
            "engine": "admin_control_center_v1",
            "endpoint": "/api/control-center",
            "fields": [
                "total_account_balance",
                "available_balance",
                "used_margin",
                "unrealized_pnl",
                "realized_pnl",
                "daily_profit_loss",
                "weekly_profit_loss",
                "monthly_profit_loss",
                "active_positions",
                "open_orders",
                "ai_scanner_status",
                "websocket_status",
                "exchange_api_status",
                "current_risk_status",
            ],
            "snapshot": st.get("control_center"),
            "hidden_from_admin": False,
            "rule": "analysis_engine_decisions_never_hidden_from_admin",
        },
        "ai_analysis_page": {
            "step": "7.2",
            "engine": "ai_analysis_page_v1",
            "endpoint": "/api/analysis",
            "sections": [
                "header",
                "multi_timeframe",
                "analysis_findings",
                "candle_inspector",
                "market_structure_viewer",
                "futures_intelligence",
                "ai_explanation",
            ],
            "snapshot": st.get("ai_analysis"),
            "model_probability_live_prediction": False,
            "disclaimer": "Model Probability is illustrative — not a live prediction",
            "rule": "advanced_analysis_page_per_selected_coin",
        },
        "live_trading_page": {
            "step": "7.3",
            "engine": "live_trading_page_v1",
            "endpoint": "/api/live-trading",
            "actions": [
                "POST /api/live-trading/close",
                "POST /api/live-trading/partial-close",
                "POST /api/live-trading/modify-sl-tp",
            ],
            "fields": [
                "entry_average_price",
                "mark_price",
                "liquidation_price",
                "current_pnl",
                "current_sl",
                "active_tp",
                "remaining_quantity",
                "leverage",
                "margin_used",
            ],
            "snapshot": st.get("live_trading"),
            "paper_mode": True,
            "rule": "mark_price_closes_only_never_invent_fills",
        },
        "strategy_management": {
            "step": "7.4",
            "engine": "strategy_management_v1",
            "endpoint": "/api/strategies",
            "actions": ["POST /api/strategies/toggle"],
            "strategies": [
                "Trend Following",
                "Liquidity Sweep",
                "Breakout",
                "Mean Reversion",
                "Momentum",
                "Counter-Trend",
            ],
            "snapshot": st.get("strategy_management"),
            "backtest_per_strategy": True,
            "profitability_promised": False,
            "rule": "disabled_strategies_do_not_authorize_new_trades",
        },
        "risk_control_center": {
            "step": "7.5",
            "engine": "risk_control_center_v1",
            "endpoint": "/api/risk-controls",
            "actions": [
                "POST /api/risk-controls/limits",
                "POST /api/risk-controls/bot-trading",
                "POST /api/risk-controls/emergency-pause",
                "POST /api/risk-controls/emergency-stop",
            ],
            "fields": [
                "maximum_risk_per_trade",
                "maximum_daily_loss",
                "maximum_open_positions",
                "maximum_concurrent_exposure",
                "maximum_leverage",
                "maximum_spread",
                "maximum_slippage",
                "maximum_consecutive_losses",
                "daily_trading_limit",
                "emergency_stop",
            ],
            "emergency_control_center": {
                "bot_trading": "Enabled / Disabled",
                "new_order_placement": "Can Pause",
                "existing_position_protection": "Always Protected",
                "emergency_close": "Admin Controlled",
            },
            "snapshot": st.get("risk_control_center"),
            "rule": "emergency_pause_never_cancels_protective_orders",
        },
        "trade_history_performance": {
            "step": "7.6",
            "engine": "trade_history_performance_v1",
            "endpoint": "/api/trade-history",
            "fields": [
                "signal_generation_time",
                "analysis_snapshot",
                "entry_reason",
                "entry_price",
                "sl_tp_levels",
                "exit_price",
                "fees",
                "funding",
                "slippage",
                "realized_pnl",
                "strategy_name",
                "ai_model_version",
                "trade_outcome",
            ],
            "metrics": [
                "win_rate",
                "profit_factor",
                "average_win",
                "average_loss",
                "expectancy",
                "maximum_drawdown",
                "sharpe_ratio",
                "sortino_ratio",
                "consecutive_wins_losses",
                "strategy_wise_performance",
            ],
            "snapshot": st.get("trade_history"),
            "profitability_promised": False,
            "rule": "history_supports_strategy_keep_or_disable_decisions",
        },
        "schedule": st.get("schedule"),
        "storage": st.get("storage"),
        "tech": {
            "python": True,
            "fastapi": True,
            "postgresql": "optional_via_DATABASE_URL",
            "sqlite_default": True,
            "redis": "optional_via_REDIS_URL",
            "websocket": "ready_mark_feed_later",
            "admin_ui": "fastapi_static_reactish",
            "binance": True,
            "coinglass": "key_optional",
        },
        "futures_data_collection": {
            "fields": [
                "Open Interest",
                "OI Change",
                "Funding Rate",
                "Long/Short Ratio",
                "Liquidation Data",
                "Taker Buy/Sell",
                "CVD",
                "Order Book",
                "Basis",
            ],
            "rule": "interval_or_select_never_every_tick",
        },
        "special_signals": {
            "combinations": [
                "Price ↑ + OI ↑ → trend support",
                "Price ↑ + OI ↓ → short covering",
                "Price ↓ + OI ↑ → new shorts",
                "Price ↓ + OI ↓ → long liquidation/closing",
                "Funding very positive → long crowding risk",
                "Funding very negative → short crowding risk",
            ],
            "rule": "special_signals_are_context_not_entry",
        },
        "liquidation_heatmap": {
            "identifies": [
                "upside_liquidity_zone",
                "downside_liquidity_zone",
                "sweep_probability",
                "reversal_confirmation_after_sweep",
            ],
            "rule": "heatmap_estimated_not_real_liq_book",
            "disclaimer": "CoinGlass/modelled heatmap ≠ full real exchange liquidation order book",
        },
        "data_quality": {
            "tracks": [
                "last_updated_time",
                "api_availability",
                "data_delay",
                "missing_data_detection",
                "source_reliability",
                "fallback_provider",
            ],
            "rule": "missing_critical_futures_data_cancels_signal",
            "fill_missing_with_estimates": False,
        },
        "candle_analysis": {
            "anatomy_fields": [
                "open",
                "high",
                "low",
                "close",
                "body",
                "upper_wick",
                "lower_wick",
                "range",
                "volume",
            ],
            "patterns": [
                "Bullish Engulfing",
                "Bearish Engulfing",
                "Hammer",
                "Shooting Star",
                "Pin Bar",
                "Doji",
                "Inside Bar",
                "Outside Bar",
                "Morning Star",
                "Evening Star",
                "Marubozu",
            ],
            "context_required": ["location_zone", "volume", "higher_timeframe"],
            "rule": "pattern_alone_never_places",
        },
        "market_structure": {
            "detects": [
                "HH",
                "HL",
                "LH",
                "LL",
                "BOS",
                "CHoCH",
                "Trend Continuation",
                "Trend Reversal",
                "Range Market",
                "Consolidation",
            ],
            "filters": ["swing_high_low", "atr_swing_filter", "atr_break_buffer"],
            "rule": "noise_filtered_atr_structure",
        },
        "smart_money": {
            "detects": [
                "Buy-side Liquidity",
                "Sell-side Liquidity",
                "Equal Highs",
                "Equal Lows",
                "Liquidity Sweep",
                "Order Block",
                "Fair Value Gap",
                "Imbalance",
                "Supply Zone",
                "Demand Zone",
                "Premium/Discount Zone",
            ],
            "rules": [
                "level_touch_alone_never_places",
                "liquidity_sweep_requires_structure_confirmation",
            ],
        },
        "technical_indicators": {
            "set": [
                "EMA 9",
                "EMA 21",
                "EMA 50",
                "EMA 200",
                "RSI 14",
                "MACD",
                "ATR 14",
                "VWAP",
                "Bollinger Bands",
                "ADX",
                "Stochastic RSI",
                "Volume MA",
            ],
            "feature_selection": True,
            "correlation_analysis": True,
            "rule": "correlated_indicators_count_once_per_family",
        },
        "multi_timeframe": {
            "hierarchy": [
                "1D Macro Trend",
                "4H Primary Structure",
                "1H Setup Confirmation",
                "15M Entry Confirmation",
                "5M Execution Timing",
            ],
            "risk_classes": [
                "standard",
                "reduced_size",
                "counter_trend_elevated",
            ],
            "rule": "counter_trend_gets_separate_risk_class",
        },
        "resource_rule": "Calculations run on candle close, event triggers, and configured intervals — not every tick.",
    }


@app.get("/api/audit")
def audit(
    limit: int = Query(default=50, ge=1, le=200),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return {"ok": True, **hub.audit_history(limit)}


@app.post("/api/select")
def select(
    body: SelectBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    hub.select(body.symbol.upper())
    return {"ok": True, "selected": body.symbol.upper()}


@app.post("/api/scan")
def scan_now(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    hub.refresh_scan()
    return {"ok": True, "last_scan": hub.state()["last_scan"]}


@app.post("/api/paper/place")
def paper_place(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return hub.paper_place_selected()


@app.post("/api/recovery/run")
def recovery_run(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return hub.run_position_recovery(trigger="manual_api")


@app.post("/api/recovery/ws-disconnect")
def recovery_ws_disconnect(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    """Simulate / handle websocket disconnect → block trades + recover."""
    _require(authorization, x_session_token)
    return hub.notify_websocket_disconnect()


def main() -> None:
    import uvicorn

    uvicorn.run(
        "ai_futures_pro.dashboard.app:app",
        host=settings.dashboard_host,
        port=settings.dashboard_port,
        reload=False,
    )


if __name__ == "__main__":
    main()
