"""PRD §19 — Secure internal backend API facade (suggested endpoints).

These are internal application endpoints, not Binance endpoints.
Auth + RBAC + validation + audit + rate limiting via require_secure().
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status
from spot_ta_bot.admin.security_deps import require_secure
from spot_ta_bot.modules.account_overview import account_overview_from_status
from spot_ta_bot.modules.backend_api import BackendApiEngine, full_catalog
from spot_ta_bot.modules.backend_api import backtest_store
from spot_ta_bot.modules.backend_api.audit import recent_audits
from spot_ta_bot.modules.performance_metrics import performance_from_status
from spot_ta_bot.modules.system_status import system_status_from_status
from spot_ta_bot.modules.trading_control import apply_action
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(tags=["Admin: Backend API §19"])
meta_router = APIRouter(prefix="/api/admin/backend-api", tags=["Admin: Backend API Design §19"])


# --------------------------------------------------------------------------- meta
@meta_router.get("/")
async def backend_api_overview(_: dict = Depends(require_secure("api.catalog.read"))) -> dict:
    return BackendApiEngine().admin_overview()


@meta_router.get("/catalog")
async def backend_api_catalog(_: dict = Depends(require_secure("api.catalog.read"))) -> dict:
    return full_catalog()


@meta_router.get("/audit")
async def backend_api_audit(
    limit: int = Query(default=50, ge=1, le=200),
    _: dict = Depends(require_secure("api.catalog.read")),
) -> dict:
    return {"ok": True, "section": "19_backend_and_api_design", "audits": recent_audits(limit)}


# --------------------------------------------------------------------------- Dashboard
@router.get("/api/admin/dashboard")
async def api_dashboard(_: dict = Depends(require_secure("dashboard.read"))) -> dict:
    st = current_status()
    overview = account_overview_from_status(st)
    performance = performance_from_status(st)
    system_status = system_status_from_status(st)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "dashboard",
        "account_overview": overview,
        "performance": performance,
        "system_status": system_status,
        "trading_mode": st.get("trading_mode"),
        "symbol": st.get("symbol"),
        "price": st.get("price"),
        "running": st.get("running"),
        "spot_only": True,
        "internal_api": True,
    }


@router.get("/api/admin/performance")
async def api_performance(_: dict = Depends(require_secure("performance.read"))) -> dict:
    st = current_status()
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "performance",
        "performance": performance_from_status(st),
        "analytics": st.get("analytics"),
        "backtest": st.get("backtest"),
        "internal_api": True,
    }


@router.get("/api/admin/system-health")
async def api_system_health(_: dict = Depends(require_secure("system_health.read"))) -> dict:
    st = current_status()
    system_status = system_status_from_status(st)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "system_health",
        "system_status": system_status,
        "api_ok": (st.get("api_monitor") or {}).get("ok"),
        "database": st.get("database"),
        "running": st.get("running"),
        "live_orders_allowed": (st.get("security") or {}).get("live_orders_allowed"),
        "internal_api": True,
    }


# --------------------------------------------------------------------------- Bot Control
class BotActionBody(BaseModel):
    reason: str = Field(default="", max_length=500)
    policy: str | None = Field(default=None, max_length=64)


def _bot_action(action: str, body: BotActionBody) -> dict[str, Any]:
    result = apply_action(action, policy=body.policy, reason=body.reason or f"api:{action}")
    return {
        "ok": bool(result.get("ok", True)) and "error" not in result,
        "section": "19_backend_and_api_design",
        "module": "bot_control",
        "action": action,
        "result": result,
        "internal_api": True,
    }


@router.post("/api/admin/bot/start-scanner")
async def bot_start_scanner(
    body: BotActionBody = BotActionBody(),
    _: dict = Depends(require_secure("bot.control", mutating=True)),
) -> dict:
    return _bot_action("start_scanner", body)


@router.post("/api/admin/bot/stop-scanner")
async def bot_stop_scanner(
    body: BotActionBody = BotActionBody(),
    _: dict = Depends(require_secure("bot.control", mutating=True)),
) -> dict:
    return _bot_action("stop_scanner", body)


@router.post("/api/admin/bot/pause")
async def bot_pause(
    body: BotActionBody = BotActionBody(),
    _: dict = Depends(require_secure("bot.control", mutating=True)),
) -> dict:
    return _bot_action("pause_trading", body)


@router.post("/api/admin/bot/resume")
async def bot_resume(
    body: BotActionBody = BotActionBody(),
    _: dict = Depends(require_secure("bot.control", mutating=True)),
) -> dict:
    return _bot_action("resume_trading", body)


@router.post("/api/admin/bot/emergency-stop")
async def bot_emergency_stop(
    body: BotActionBody = BotActionBody(),
    _: dict = Depends(require_secure("bot.emergency", mutating=True, high_risk=True)),
) -> dict:
    return _bot_action("emergency_kill_switch", body)


# --------------------------------------------------------------------------- Indicators
class IndicatorPutBody(BaseModel):
    enabled: bool | None = None
    weight: float | None = Field(default=None, ge=0, le=10)
    parameters: dict[str, Any] | None = None
    source: str | None = Field(default=None, max_length=32)
    timeframe: str | None = Field(default=None, max_length=16)


@router.get("/api/admin/indicators")
async def api_indicators(_: dict = Depends(require_secure("indicators.read"))) -> dict:
    from spot_ta_bot.admin.modules import indicators as ind_mod

    # Reuse existing handler logic via settings/config snapshot
    st = current_status()
    cfg = ind_mod._effective_cfg()
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "indicators",
        "config": cfg.as_dict(),
        "catalog": list(ind_mod.INDICATOR_CATALOG),
        "status_snapshot": (st.get("analysis") or {}).get("indicators"),
        "internal_api": True,
    }


@router.put("/api/admin/indicators/{id}")
async def api_indicators_put(
    id: str,
    body: IndicatorPutBody,
    _: dict = Depends(require_secure("indicators.write", mutating=True)),
) -> dict:
    indicator_id = id
    from spot_ta_bot.modules.analysis.indicator_management import (
        load_indicator_settings,
        save_indicator_settings,
    )

    cfg = load_indicator_settings()
    entries = dict(getattr(cfg, "indicators", None) or {})
    entry = entries.get(indicator_id)
    if not isinstance(entry, dict):
        # Also allow updates via enabled map keys
        enabled_map = dict(getattr(cfg, "enabled", None) or {})
        if indicator_id not in enabled_map and indicator_id not in entries:
            raise HTTPException(status_code=404, detail="unknown_indicator")
        entry = entries.setdefault(indicator_id, {"id": indicator_id, "enabled": True, "weight": 1.0, "params": {}})
    if body.enabled is not None:
        entry["enabled"] = bool(body.enabled)
        enabled_map = dict(getattr(cfg, "enabled", None) or {})
        enabled_map[indicator_id] = bool(body.enabled)
        cfg.enabled = enabled_map
    if body.weight is not None:
        entry["weight"] = float(body.weight)
        weights = dict(getattr(cfg, "weights", None) or {})
        weights[indicator_id] = float(body.weight)
        cfg.weights = weights
    if body.parameters is not None:
        params = dict(entry.get("params") or {})
        params.update(dict(body.parameters))
        entry["params"] = params
    if body.source is not None:
        entry["source"] = body.source
    if body.timeframe is not None:
        entry["timeframe"] = body.timeframe
    entries[indicator_id] = entry
    cfg.indicators = entries
    save_indicator_settings(cfg)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "indicators",
        "indicator_id": indicator_id,
        "updated": True,
        "config": cfg.as_dict(),
        "internal_api": True,
    }


@router.post("/api/admin/indicators/recalculate")
async def api_indicators_recalculate(
    _: dict = Depends(require_secure("indicators.write", mutating=True)),
) -> dict:
    from spot_ta_bot.admin.modules import indicators as ind_mod

    try:
        live = ind_mod._live_compute()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "indicators",
        "recalculated": True,
        "live": live,
        "internal_api": True,
    }


# --------------------------------------------------------------------------- Regression
class RegressionSettingsBody(BaseModel):
    source: str | None = Field(default=None, max_length=32)
    lookback: int | None = Field(default=None, ge=10, le=500)
    upper_deviation: float | None = Field(default=None, ge=0, le=10)
    lower_deviation: float | None = Field(default=None, ge=0, le=10)
    active_timeframe: str | None = Field(default=None, max_length=16)
    channel_enabled: bool | None = None
    signals_enabled: bool | None = None


@router.get("/api/admin/regression/settings")
async def api_regression_settings(_: dict = Depends(require_secure("regression.read"))) -> dict:
    from spot_ta_bot.admin.modules import regression as reg_mod

    cfg = reg_mod._effective_cfg()
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "regression",
        "settings": cfg.as_dict(),
        "internal_api": True,
    }


@router.put("/api/admin/regression/settings")
async def api_regression_settings_put(
    body: RegressionSettingsBody,
    _: dict = Depends(require_secure("regression.write", mutating=True)),
) -> dict:
    from spot_ta_bot.admin.modules import regression as reg_mod
    from spot_ta_bot.modules.analysis.regression import SUPPORTED_REGRESSION_SOURCES, save_regression_settings

    cfg = reg_mod._effective_cfg()
    data = body.model_dump(exclude_none=True)
    if "source" in data:
        src = str(data["source"]).strip().lower()
        if src not in SUPPORTED_REGRESSION_SOURCES:
            raise HTTPException(status_code=400, detail=f"unsupported_source:{src}")
        cfg.source = src
    if "lookback" in data:
        cfg.lookback = int(data["lookback"])
    if "upper_deviation" in data:
        cfg.upper_deviation = float(data["upper_deviation"])
    if "lower_deviation" in data:
        cfg.lower_deviation = float(data["lower_deviation"])
    if "active_timeframe" in data:
        cfg.active_timeframe = str(data["active_timeframe"])
    if "channel_enabled" in data:
        cfg.channel_enabled = bool(data["channel_enabled"])
    if "signals_enabled" in data:
        cfg.signals_enabled = bool(data["signals_enabled"])
    save_regression_settings(cfg)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "regression",
        "settings": cfg.as_dict(),
        "internal_api": True,
    }


@router.get("/api/admin/regression/{symbol}")
async def api_regression_symbol(
    symbol: str,
    _: dict = Depends(require_secure("regression.read")),
) -> dict:
    from spot_ta_bot.admin.modules import regression as reg_mod

    try:
        payload = reg_mod._payload(symbol=symbol)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "regression",
        "symbol": symbol,
        "regression": payload,
        "internal_api": True,
    }


# --------------------------------------------------------------------------- Strategies
class StrategyPutBody(BaseModel):
    enabled: bool | None = None
    weight: float | None = Field(default=None, ge=0, le=10)
    parameters: dict[str, Any] | None = None
    notes: str | None = Field(default=None, max_length=1000)


@router.get("/api/admin/strategies")
async def api_strategies(_: dict = Depends(require_secure("strategies.read"))) -> dict:
    from spot_ta_bot.modules.strategy_management import catalog_summary, load_strategies

    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "strategies",
        "catalog": catalog_summary(),
        "strategies": load_strategies().get("strategies"),
        "internal_api": True,
    }


@router.put("/api/admin/strategies/{id}")
async def api_strategies_put(
    id: str,
    body: StrategyPutBody,
    _: dict = Depends(require_secure("strategies.write", mutating=True)),
) -> dict:
    from spot_ta_bot.modules.strategy_management import STRATEGY_IDS, update_strategy

    strategy_id = id
    if strategy_id not in STRATEGY_IDS:
        raise HTTPException(status_code=404, detail="unknown_strategy")
    try:
        catalog = update_strategy(strategy_id, body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "strategies",
        "strategy_id": strategy_id,
        "strategy": catalog["strategies"][strategy_id],
        "internal_api": True,
    }


@router.post("/api/admin/strategies/{id}/enable")
async def api_strategies_enable(
    id: str,
    _: dict = Depends(require_secure("strategies.write", mutating=True)),
) -> dict:
    from spot_ta_bot.modules.strategy_management import STRATEGY_IDS, set_strategy_enabled

    strategy_id = id
    if strategy_id not in STRATEGY_IDS:
        raise HTTPException(status_code=404, detail="unknown_strategy")
    catalog = set_strategy_enabled(strategy_id, True)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "strategies",
        "strategy_id": strategy_id,
        "enabled": True,
        "strategy": catalog["strategies"][strategy_id],
        "internal_api": True,
    }


@router.post("/api/admin/strategies/{id}/disable")
async def api_strategies_disable(
    id: str,
    _: dict = Depends(require_secure("strategies.write", mutating=True)),
) -> dict:
    from spot_ta_bot.modules.strategy_management import STRATEGY_IDS, set_strategy_enabled

    strategy_id = id
    if strategy_id not in STRATEGY_IDS:
        raise HTTPException(status_code=404, detail="unknown_strategy")
    catalog = set_strategy_enabled(strategy_id, False)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "strategies",
        "strategy_id": strategy_id,
        "enabled": False,
        "strategy": catalog["strategies"][strategy_id],
        "internal_api": True,
    }


# --------------------------------------------------------------------------- Signals
@router.get("/api/admin/signals")
async def api_signals(
    limit: int = Query(default=50, ge=1, le=200),
    _: dict = Depends(require_secure("signals.read")),
) -> dict:
    st = current_status()
    from spot_ta_bot.modules.signal_management import SignalManagementEngine

    ledger = SignalManagementEngine().list_signals(limit=limit)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "signals",
        "current": st.get("signal"),
        "ledger": ledger,
        "internal_api": True,
    }


@router.get("/api/admin/signals/{id}")
async def api_signal_one(
    id: str,
    _: dict = Depends(require_secure("signals.read")),
) -> dict:
    from spot_ta_bot.modules.signal_management import SignalManagementEngine

    signal_id = id
    eng = SignalManagementEngine()
    detail = eng.get_signal(signal_id)
    if not detail:
        # fallback: current cycle signal id match
        st = current_status()
        cur = st.get("signal") or {}
        if str(cur.get("signal_id") or "") == signal_id:
            return {
                "ok": True,
                "section": "19_backend_and_api_design",
                "module": "signals",
                "signal": cur,
                "internal_api": True,
            }
        raise HTTPException(status_code=404, detail="signal_not_found")
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "signals",
        "signal": detail,
        "internal_api": True,
    }


# --------------------------------------------------------------------------- Trades / orders / positions
@router.get("/api/admin/trades")
async def api_trades(_: dict = Depends(require_secure("trades.read"))) -> dict:
    from spot_ta_bot.modules.trade_management import TradeManagementEngine

    snap = TradeManagementEngine().snapshot()
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "trades",
        "snapshot": snap,
        "internal_api": True,
    }


@router.get("/api/admin/orders")
async def api_orders(_: dict = Depends(require_secure("trades.read"))) -> dict:
    bot = get_bot()
    pending = []
    if bot is not None and hasattr(bot, "execution"):
        for o in list(bot.execution.portfolio.pending_orders or []):
            pending.append(
                {
                    "order_id": o.order_id,
                    "symbol": o.symbol,
                    "side": o.side,
                    "order_type": o.order_type,
                    "qty": o.qty,
                    "price": o.price,
                    "status": o.status,
                    "created_at": o.created_at,
                    "meta": o.meta,
                }
            )
    from spot_ta_bot.modules.trade_management import TradeManagementEngine

    snap = TradeManagementEngine().snapshot()
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "orders",
        "pending_orders": pending or snap.get("pending_orders") or [],
        "cancelled_orders": snap.get("cancelled_orders") or [],
        "rejected_orders": snap.get("rejected_orders") or [],
        "internal_api": True,
    }


@router.get("/api/admin/positions")
async def api_positions(_: dict = Depends(require_secure("trades.read"))) -> dict:
    from spot_ta_bot.modules.trade_management import TradeManagementEngine

    snap = TradeManagementEngine().snapshot()
    bot = get_bot()
    live_pos = None
    if bot is not None and hasattr(bot, "execution"):
        pos = bot.execution.portfolio.position
        if pos:
            live_pos = {
                "symbol": pos.symbol,
                "qty": pos.qty,
                "entry_px": pos.entry_px,
                "stop_px": pos.stop_px,
                "take_px": pos.take_px,
                "opened_at": pos.opened_at,
            }
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "positions",
        "open_positions": snap.get("open_positions") or ([] if live_pos is None else [live_pos]),
        "current_position": live_pos,
        "internal_api": True,
    }


# --------------------------------------------------------------------------- Backtesting
@router.get("/api/admin/backtests")
async def api_backtests_list(_: dict = Depends(require_secure("backtests.read"))) -> dict:
    st = current_status()
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "backtests",
        "runs": backtest_store.list_runs(),
        "last_result": st.get("backtest"),
        "internal_api": True,
    }


@router.post("/api/admin/backtests")
async def api_backtests_create(_: dict = Depends(require_secure("backtests.write", mutating=True))) -> dict:
    from spot_ta_bot.market_data import BinancePublicClient
    from spot_ta_bot.modules.backtest import run_backtest

    st = current_status()
    symbol = st.get("symbol") or "BTC/USDT"
    client = BinancePublicClient()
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
    row = backtest_store.save_run(result, symbol=symbol)
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "backtests",
        "id": row["id"],
        "run": row,
        "internal_api": True,
    }


@router.get("/api/admin/backtests/{id}")
async def api_backtests_one(
    id: str,
    _: dict = Depends(require_secure("backtests.read")),
) -> dict:
    row = backtest_store.get_run(id)
    if not row:
        raise HTTPException(status_code=404, detail="backtest_not_found")
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "backtests",
        "run": row,
        "internal_api": True,
    }


# --------------------------------------------------------------------------- Paper Trading
@router.post("/api/admin/paper/start")
async def api_paper_start(
    body: BotActionBody = BotActionBody(),
    _: dict = Depends(require_secure("paper.write", mutating=True)),
) -> dict:
    result = apply_action("enable_paper_trading", reason=body.reason or "api:paper_start")
    resume = apply_action("resume_trading", reason=body.reason or "api:paper_start")
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "paper",
        "action": "start",
        "enable": result,
        "resume": resume,
        "internal_api": True,
    }


@router.post("/api/admin/paper/pause")
async def api_paper_pause(
    body: BotActionBody = BotActionBody(),
    _: dict = Depends(require_secure("paper.write", mutating=True)),
) -> dict:
    result = apply_action("pause_trading", reason=body.reason or "api:paper_pause")
    return {
        "ok": bool(result.get("ok", True)) and "error" not in result,
        "section": "19_backend_and_api_design",
        "module": "paper",
        "action": "pause",
        "result": result,
        "internal_api": True,
    }


@router.get("/api/admin/paper/performance")
async def api_paper_performance(_: dict = Depends(require_secure("paper.read"))) -> dict:
    st = current_status()
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "module": "paper",
        "performance": performance_from_status(st),
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt"),
        "trading_mode": st.get("trading_mode"),
        "effective_execution_mode": st.get("effective_execution_mode"),
        "last_execution": st.get("execution"),
        "internal_api": True,
    }
