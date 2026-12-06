"""Admin Panel — health, status, strategy controls, security (PRD §2 #10 #13 #14)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from spot_ta_bot.modules.strategy_controls import StrategyControls, load_controls, save_controls
from spot_ta_bot.security import security_state
from spot_ta_bot.status_io import read_status

STATUS_PATH = os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
PASSWORD = os.getenv("ADMIN_PASSWORD") or os.getenv("CONTROL_PANEL_PASSWORD") or "change-me"

app = FastAPI(title="Spot TA Bot Admin", version="0.2.0-prd2")


def _auth(password: str | None) -> None:
    if not password or password != PASSWORD:
        raise HTTPException(status_code=401, detail="Authentication required")


class ControlsUpdate(BaseModel):
    master_enabled: bool | None = None
    signal_strategy_enabled: bool | None = None
    auto_execute_enabled: bool | None = None
    sl_tp_enabled: bool | None = None
    backtest_enabled: bool | None = None
    paper_trading_enabled: bool | None = None
    live_strategy_enabled: bool | None = Field(
        default=None,
        description="Cannot enable live orders without legal verification gate",
    )


@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    return """<!doctype html>
<html><head><meta charset="utf-8"><title>Spot TA Bot Admin</title>
<style>
 body{font-family:ui-sans-serif,system-ui;background:#0b1220;color:#e8eefc;margin:0;padding:2rem}
 .card{max-width:860px;margin:auto;padding:1.5rem;border:1px solid #243047;border-radius:12px;background:#121a2b}
 h1{margin:0 0 .5rem;font-size:1.4rem} p,li{opacity:.9;line-height:1.5}
 code{background:#1a2438;padding:.1rem .35rem;border-radius:4px}
 a{color:#8ec5ff}
</style></head>
<body><div class="card">
<h1>Professional Binance Spot Trading Bot — Admin</h1>
<p>PRD §2 control plane. Live trading remains legally gated.</p>
<ul>
<li><a href="/api/health">/api/health</a> — public</li>
<li><code>GET /api/status</code> — header <code>X-Admin-Password</code></li>
<li><code>GET/POST /api/strategy-controls</code> — manual strategy switches</li>
<li><code>GET /api/security</code> — API/live gates</li>
<li><code>GET /api/requirements</code> — §2 checklist</li>
</ul>
</div></body></html>"""


@app.get("/api/health")
async def health() -> dict[str, Any]:
    st = read_status(STATUS_PATH)
    sec = security_state()
    return {
        "ok": True,
        "prd_section": 2,
        "running": bool(st.get("running")),
        "trading_mode": st.get("trading_mode") or "unknown",
        "market_type": st.get("market_type") or "spot",
        "spot_only": True,
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt"),
        "live_orders_allowed": sec.live_orders_allowed,
        "live_block_reason": sec.reason,
        "api_ok": (st.get("api_monitor") or {}).get("ok"),
        "status_present": Path(STATUS_PATH).is_file(),
    }


@app.get("/api/status")
async def status(x_admin_password: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(x_admin_password)
    st = read_status(STATUS_PATH)
    if not st:
        return {"ok": False, "detail": "status_not_ready", "prd_section": 2}
    return {"ok": True, "prd_section": 2, "status": st}


@app.get("/api/security")
async def security(x_admin_password: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(x_admin_password)
    sec = security_state()
    return {
        "ok": True,
        "live_orders_allowed": sec.live_orders_allowed,
        "reason": sec.reason,
        "legal_requirements_verified": sec.legal_requirements_verified,
        "live_trading_enabled_flag": sec.live_trading_enabled_flag,
        "api_key_present": sec.api_key_present,
        "api_secret_present": sec.api_secret_present,
        "withdraw_permission_forbidden": sec.withdraw_permission_forbidden,
        "note": "PRD §2 #15 — live trading disabled until legal requirements verified",
    }


@app.get("/api/strategy-controls")
async def get_controls(x_admin_password: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(x_admin_password)
    return {"ok": True, "controls": load_controls().as_dict()}


@app.post("/api/strategy-controls")
async def set_controls(
    body: ControlsUpdate,
    x_admin_password: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(x_admin_password)
    ctrl = load_controls()
    data = body.model_dump(exclude_none=True)
    # Never allow live via admin alone without security gate
    if data.get("live_strategy_enabled") is True and not security_state().live_orders_allowed:
        raise HTTPException(
            status_code=403,
            detail="Live strategy cannot be enabled: legal/security gate closed (PRD §2 #15)",
        )
    for k, v in data.items():
        setattr(ctrl, k, v)
    save_controls(ctrl)
    return {"ok": True, "controls": ctrl.as_dict()}


@app.get("/api/requirements")
async def requirements(x_admin_password: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(x_admin_password)
    st = read_status(STATUS_PATH)
    sec = security_state()
    checklist = {
        1: bool((st.get("api_monitor") or {}).get("ok")),
        2: bool((st.get("analysis") or {}).get("ready")),
        3: bool(((st.get("analysis") or {}).get("regression") or {}).get("trend")),
        4: bool(((st.get("analysis") or {}).get("indicator_config"))),
        5: (st.get("signal") or {}).get("action") in {"hold", "buy", "sell"},
        6: "required_confirmations" in (st.get("signal") or {}),
        7: "position_size_usdt" in (st.get("risk") or {}),
        8: True,  # path exists; live blocked
        9: "stop_loss_pct" in (st.get("risk") or {}),
        10: True,  # this admin panel
        11: st.get("backtest") is not None,
        12: "realized_net_profit_usdt" in (st.get("analytics") or {}),
        13: st.get("api_monitor") is not None and st.get("security") is not None,
        14: st.get("strategy_controls") is not None,
        15: sec.live_orders_allowed is False or sec.legal_requirements_verified,
    }
    return {
        "ok": True,
        "prd_section": 2,
        "checklist": checklist,
        "all_pass": all(checklist.values()),
        "live_orders_allowed": sec.live_orders_allowed,
        "live_reason": sec.reason,
    }
