"""System Status indicators for Admin Panel §3.1 Main Dashboard."""

from __future__ import annotations

import time
from typing import Any


def _ind(
    *,
    id: str,
    label: str,
    state: str,
    detail: str = "",
    updated_at: float | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "label": label,
        "state": state,  # ok | degraded | error | unknown | info
        "detail": detail,
        "updated_at": updated_at,
    }


def _stage_ok(stages: dict[str, Any], name: str) -> bool | None:
    st = (stages or {}).get(name) or {}
    status = st.get("status")
    if status == "ok":
        return True
    if status == "error":
        return False
    if status == "pending":
        return None
    return None


def system_status_from_runtime(
    *,
    api_monitor: dict[str, Any] | None,
    websocket: dict[str, Any] | None,
    workflow_stages: dict[str, Any] | None,
    analysis: dict[str, Any] | None,
    strategy_decision: dict[str, Any] | None,
    strategy_controls: dict[str, Any] | None,
    risk: dict[str, Any] | None,
    trading_mode: str | None,
    effective_execution_mode: str | None,
    live_orders_allowed: bool | None,
    security_reason: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Build separate status indicators for every required service."""
    now_ts = float(now if now is not None else time.time())
    api = api_monitor or {}
    ws = websocket or {}
    stages = workflow_stages or {}
    anal = analysis or {}
    ctrl = strategy_controls or {}
    last_ok = api.get("last_ok_ts")
    last_data_update = last_ok or ws.get("last_message_ts")

    # 1) Binance API
    if api.get("ok") is True:
        binance = _ind(
            id="binance_api",
            label="Binance API Status",
            state="ok",
            detail=f"endpoint={api.get('endpoint') or '—'} latency_ms={api.get('last_latency_ms')}",
            updated_at=last_ok,
        )
    elif api.get("ok") is False:
        binance = _ind(
            id="binance_api",
            label="Binance API Status",
            state="error",
            detail=str(api.get("last_error") or "api_error"),
            updated_at=last_ok,
        )
    else:
        binance = _ind(id="binance_api", label="Binance API Status", state="unknown", detail="no_monitor")

    # 2) Market Data
    md_stage = _stage_ok(stages, "binance_market_data")
    if md_stage is True and api.get("ok") is True:
        market_data = _ind(
            id="market_data",
            label="Market Data Status",
            state="ok",
            detail="candles_and_ticker_ok",
            updated_at=last_ok,
        )
    elif md_stage is False or api.get("ok") is False:
        market_data = _ind(
            id="market_data",
            label="Market Data Status",
            state="error",
            detail=str((stages.get("binance_market_data") or {}).get("error") or api.get("last_error") or "market_data_error"),
            updated_at=last_ok,
        )
    else:
        market_data = _ind(id="market_data", label="Market Data Status", state="unknown", detail="awaiting_cycle")

    # 3) WebSocket
    if ws.get("connected"):
        websocket_ind = _ind(
            id="websocket",
            label="WebSocket Status",
            state="ok",
            detail=f"msgs={ws.get('messages')} symbol={ws.get('symbol')}",
            updated_at=ws.get("last_message_ts"),
        )
    elif ws.get("running") and not ws.get("connected"):
        websocket_ind = _ind(
            id="websocket",
            label="WebSocket Status",
            state="degraded",
            detail=str(ws.get("last_error") or "connecting_or_rest_fallback"),
            updated_at=ws.get("last_message_ts"),
        )
    elif ws:
        websocket_ind = _ind(
            id="websocket",
            label="WebSocket Status",
            state="error" if ws.get("last_error") else "unknown",
            detail=str(ws.get("last_error") or "not_running"),
            updated_at=ws.get("last_message_ts"),
        )
    else:
        websocket_ind = _ind(id="websocket", label="WebSocket Status", state="unknown", detail="no_status")

    # 4) Scanner
    sc = _stage_ok(stages, "market_scanner")
    if sc is True:
        scanner = _ind(
            id="scanner",
            label="Scanner Status",
            state="ok",
            detail=f"price={(stages.get('market_scanner') or {}).get('price')}",
            updated_at=last_ok,
        )
    elif sc is False:
        scanner = _ind(id="scanner", label="Scanner Status", state="error", detail="scanner_failed")
    else:
        scanner = _ind(id="scanner", label="Scanner Status", state="unknown", detail="awaiting_scan")

    # 5) Indicator Engine
    ind_ready = bool((anal.get("indicators") or {}) or anal.get("ready"))
    ind_stage = _stage_ok(stages, "technical_indicator_calculation")
    if ind_stage is True or (anal.get("ready") and ind_ready):
        indicators = _ind(
            id="indicator_engine",
            label="Indicator Engine Status",
            state="ok",
            detail="indicators_ready",
            updated_at=last_ok,
        )
    elif ind_stage is False:
        indicators = _ind(
            id="indicator_engine",
            label="Indicator Engine Status",
            state="error",
            detail=str((stages.get("technical_indicator_calculation") or {}).get("error") or "not_ready"),
        )
    else:
        indicators = _ind(id="indicator_engine", label="Indicator Engine Status", state="unknown", detail="pending")

    # 6) Regression Engine
    reg = anal.get("regression") or {}
    reg_stage = _stage_ok(stages, "regression_trend_analysis")
    if reg_stage is True or reg.get("trend"):
        regression = _ind(
            id="regression_engine",
            label="Regression Engine Status",
            state="ok",
            detail=f"trend={reg.get('trend')}",
            updated_at=last_ok,
        )
    elif reg_stage is False:
        regression = _ind(
            id="regression_engine",
            label="Regression Engine Status",
            state="error",
            detail=str((stages.get("regression_trend_analysis") or {}).get("error") or "not_ready"),
        )
    else:
        regression = _ind(id="regression_engine", label="Regression Engine Status", state="unknown", detail="pending")

    # 7) Strategy Engine
    if ctrl.get("master_enabled") is False:
        strategy = _ind(
            id="strategy_engine",
            label="Strategy Engine Status",
            state="degraded",
            detail="master_disabled",
        )
    elif strategy_decision is not None:
        strategy = _ind(
            id="strategy_engine",
            label="Strategy Engine Status",
            state="ok",
            detail=str((strategy_decision or {}).get("reason") or "ready"),
            updated_at=last_ok,
        )
    else:
        strategy = _ind(id="strategy_engine", label="Strategy Engine Status", state="unknown", detail="no_decision")

    # 8) Risk Engine
    if risk is not None:
        risk_ind = _ind(
            id="risk_engine",
            label="Risk Engine Status",
            state="ok",
            detail=f"allow={risk.get('allow')} reason={risk.get('reason')}",
            updated_at=last_ok,
        )
    else:
        risk_ind = _ind(id="risk_engine", label="Risk Engine Status", state="unknown", detail="no_eval")

    # 9) Execution Mode
    mode = effective_execution_mode or trading_mode or "unknown"
    if trading_mode == "live" and not live_orders_allowed:
        exec_mode = _ind(
            id="execution_mode",
            label="Execution Mode",
            state="degraded",
            detail=f"requested=live effective={mode} gated={security_reason or 'legal'}",
        )
    else:
        exec_mode = _ind(
            id="execution_mode",
            label="Execution Mode",
            state="info" if mode in {"simulation", "paper", "backtest"} else ("ok" if live_orders_allowed else "degraded"),
            detail=f"mode={mode} live_allowed={bool(live_orders_allowed)}",
        )

    # 10) Last Successful Data Update
    if last_data_update:
        age = max(0.0, now_ts - float(last_data_update))
        state = "ok" if age < 120 else ("degraded" if age < 600 else "error")
        last_update = _ind(
            id="last_data_update",
            label="Last Successful Data Update",
            state=state,
            detail=f"age_sec={round(age, 1)} ts={last_data_update}",
            updated_at=float(last_data_update),
        )
    else:
        last_update = _ind(
            id="last_data_update",
            label="Last Successful Data Update",
            state="unknown",
            detail="never",
        )

    services = [
        binance,
        market_data,
        websocket_ind,
        scanner,
        indicators,
        regression,
        strategy,
        risk_ind,
        exec_mode,
        last_update,
    ]
    summary = {
        "ok": sum(1 for s in services if s["state"] == "ok"),
        "degraded": sum(1 for s in services if s["state"] == "degraded"),
        "error": sum(1 for s in services if s["state"] == "error"),
        "unknown": sum(1 for s in services if s["state"] in {"unknown", "info"}),
        "total": len(services),
    }
    return {
        "services": services,
        "summary": summary,
        "last_successful_data_update_ts": last_data_update,
        "generated_at": now_ts,
    }


def system_status_from_status(st: dict[str, Any]) -> dict[str, Any]:
    if isinstance(st.get("system_status"), dict) and (st["system_status"].get("services")):
        return dict(st["system_status"])
    return system_status_from_runtime(
        api_monitor=st.get("api_monitor"),
        websocket=st.get("websocket"),
        workflow_stages=st.get("workflow_stages"),
        analysis=st.get("analysis"),
        strategy_decision=st.get("strategy_decision"),
        strategy_controls=st.get("strategy_controls"),
        risk=st.get("risk"),
        trading_mode=st.get("trading_mode"),
        effective_execution_mode=st.get("effective_execution_mode"),
        live_orders_allowed=(st.get("security") or {}).get("live_orders_allowed"),
        security_reason=(st.get("security") or {}).get("reason"),
    )
