"""Centralized Admin Panel — mounts all independent Admin modules (PRD Architecture A + §3.1)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import json

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import PASSWORD, SESSION_COOKIE, STATUS_PATH, require_admin
from spot_ta_bot.admin.modules import get_admin_modules
from spot_ta_bot.admin.ws_hub import (
    ADMIN_WS_ENABLED,
    ADMIN_WS_PATH,
    admin_ws_endpoint,
    hub as admin_ws_hub,
    live_config_for_ui,
)
from spot_ta_bot.admin.modules import (
    api_integration,
    backtesting,
    backend_api,
    backend_engines,
    chart_analysis,
    dashboard,
    database,
    database_structure,
    exchange_api,
    futures_execution,
    indicators,
    logs,
    market_scanner,
    volume_breakout_top100,
    market_structure,
    multi_timeframe,
    notifications,
    paper_trading,
    performance,
    portfolio,
    regression,
    risk,
    security,
    security_failure,
    admin_permissions,
    development_phases,
    acceptance_criteria,
    development_instructions,
    signals,
    signal_management,
    fee_net_profit,
    stop_take,
    strategy,
    trade_placement,
    trades,
    trading_control,
    trading_modes,
)
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.modules.security_failure.auth import (
    SESSION_TTL_SEC,
    create_session,
    destroy_session,
    get_session,
    refresh_session,
    timing_safe_password_check,
    totp_enabled,
    totp_secret,
    verify_totp,
)
from spot_ta_bot.security import security_state
from spot_ta_bot.status_io import read_status

app = FastAPI(title="Spot TA Bot Admin", version="0.4.0-admin-3.1")
_STATIC_DIR = Path(__file__).resolve().parent / "static"
_STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="admin_static")


@app.on_event("startup")
async def _admin_ws_startup() -> None:
    if ADMIN_WS_ENABLED:
        admin_ws_hub.ensure_push_loop()


@app.websocket(ADMIN_WS_PATH)
async def ws_admin(websocket: WebSocket) -> None:
    await admin_ws_endpoint(websocket)


class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    totp: str | None = Field(default=None, max_length=16)
    role: str | None = Field(default=None, max_length=32)


def _cookie_max_age() -> int:
    try:
        return max(300, int(os.getenv("ADMIN_SESSION_TTL_SEC") or SESSION_TTL_SEC or 86400))
    except ValueError:
        return 86400


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=_cookie_max_age(),
        path="/",
    )


@app.post("/api/login")
async def api_login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
    if not timing_safe_password_check(body.password, PASSWORD):
        raise HTTPException(status_code=401, detail="invalid_password")
    if totp_enabled() and not verify_totp(totp_secret(), body.totp or ""):
        raise HTTPException(status_code=401, detail="totp_required_or_invalid")
    ip = request.client.host if request.client else None
    sess = create_session(role=body.role, ip=ip)
    _set_session_cookie(response, sess["session_token"])
    return {
        "ok": True,
        "authenticated": True,
        "role": sess["role"],
        "csrf_token": sess["csrf_token"],
        "expires_at": sess["expires_at"],
        "ttl_sec": sess["ttl_sec"],
        "persistent": sess.get("persistent", True),
        "totp_enabled": totp_enabled(),
    }


@app.post("/api/logout")
async def api_logout(
    response: Response,
    spot_ta_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> dict[str, Any]:
    destroy_session(spot_ta_session)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True, "authenticated": False}


@app.post("/api/session/refresh")
async def api_session_refresh(
    response: Response,
    spot_ta_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> dict[str, Any]:
    """Sliding session renew — keeps admin logged in across activity / deploys."""
    out = refresh_session(spot_ta_session)
    if not out.get("ok"):
        raise HTTPException(status_code=401, detail="session_expired")
    if spot_ta_session:
        _set_session_cookie(response, spot_ta_session)
    out["totp_enabled"] = totp_enabled()
    return out


@app.get("/api/me")
async def api_me(
    spot_ta_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> dict[str, Any]:
    sess = get_session(spot_ta_session)
    if sess is None:
        return {
            "ok": True,
            "authenticated": False,
            "totp_enabled": totp_enabled(),
        }
    return {
        "ok": True,
        "authenticated": True,
        "role": sess.role,
        "csrf_token": sess.csrf_token,
        "expires_at": sess.expires_at,
        "ttl_sec": _cookie_max_age(),
        "totp_enabled": totp_enabled(),
    }

for mod in (
    dashboard,
    trading_control,
    exchange_api,
    futures_execution,
    market_scanner,
    volume_breakout_top100,
    chart_analysis,
    indicators,
    regression,
    market_structure,
    multi_timeframe,
    strategy,
    signals,
    signal_management,
    trade_placement,
    stop_take,
    fee_net_profit,
    trades,
    api_integration,
    database_structure,
    backend_api,
    security_failure,
    admin_permissions,
    development_phases,
    acceptance_criteria,
    development_instructions,
    risk,
    backtesting,
    paper_trading,
    trading_modes,
    portfolio,
    performance,
    notifications,
    logs,
    security,
    backend_engines,
    database,
):
    app.include_router(mod.router)
    if hasattr(mod, "meta_router"):
        app.include_router(mod.meta_router)


@app.get("/api/admin/modules")
async def list_modules(_: None = Depends(require_admin)) -> dict[str, Any]:
    mods = get_admin_modules()
    return {"ok": True, "count": len(mods), "modules": list(mods)}


@app.get("/api/health")
async def health() -> dict[str, Any]:
    st = read_status(STATUS_PATH)
    sec = security_state()
    overview = st.get("account_overview") or {}
    market_type = str(st.get("market_type") or os.getenv("MARKET_TYPE") or "futures").lower()
    futures_mode = market_type in {"futures", "usdtm", "perp", "perpetual", "fapi"}
    fut_gate: dict[str, Any] = {}
    fut_wallet: dict[str, Any] = {}
    if futures_mode:
        try:
            from spot_ta_bot.modules.futures.engine import futures_live_gate, futures_wallet_status

            fut_gate = futures_live_gate()
            fut_wallet = futures_wallet_status()
        except Exception as exc:  # noqa: BLE001
            fut_gate = {"allowed": False, "reason": f"futures_gate_error:{exc}"}
    # Futures live uses FUTURES_LIVE_ENABLED; spot security flag stays off on purpose.
    live_allowed = bool(fut_gate.get("allowed")) if futures_mode else bool(sec.live_orders_allowed)
    live_reason = (
        str(fut_gate.get("reason") or "futures_gate")
        if futures_mode
        else str(sec.reason)
    )
    return {
        "ok": True,
        "prd_section": "admin_panel_3_1",
        "running": bool(st.get("running")),
        "trading_mode": st.get("trading_mode") or "unknown",
        "market_type": market_type,
        "spot_only": False if futures_mode else True,
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt")
        or overview.get("current_simulated_equity_usdt"),
        "account_overview": overview or None,
        "live_orders_allowed": live_allowed,
        "live_block_reason": None if live_allowed else live_reason,
        "spot_live_orders_allowed": sec.live_orders_allowed,
        "spot_live_block_reason": sec.reason,
        "futures_live_gate": fut_gate or None,
        "futures_wallet": {
            "futures_usdt_available": fut_wallet.get("futures_usdt_available"),
            "futures_live_enabled": fut_wallet.get("futures_live_enabled"),
            "approx_max_notional_usdt": fut_wallet.get("approx_max_notional_usdt"),
        }
        if fut_wallet
        else None,
        "api_ok": (st.get("api_monitor") or {}).get("ok"),
        "admin_modules": len(get_admin_modules()),
        "backend_engines": len(BACKEND_ENGINES),
        "balance_source": st.get("balance_source")
        or (st.get("account_overview") or {}).get("balance_source")
        or "simulation",
        "status_present": Path(STATUS_PATH).is_file(),
    }


@app.get("/api/status")
async def status(_: None = Depends(require_admin)) -> dict[str, Any]:
    st = read_status(STATUS_PATH)
    if not st:
        return {"ok": False, "detail": "status_not_ready"}
    return {"ok": True, "status": st}


@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    mods = get_admin_modules()
    nav = "".join(
        f'<button type="button" data-path="{m["path"]}" data-id="{m["id"]}">{m["title"]}</button>'
        for m in mods
    )
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Spot TA Bot — Admin Panel</title>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet"/>
<script src="/static/lightweight-charts.standalone.production.js"></script>
<script>
window.LightweightCharts || document.write('<script src="https://unpkg.com/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js"><\\/script>');
</script>
<style>
:root {{
  --bg:#0a0f14; --panel:#111820; --panel2:#0d141c; --line:#1c2a38;
  --text:#e6edf5; --muted:#8fa3b8; --accent:#2f9e7b; --accent2:#3d8bfd;
  --ok:#2f9e7b; --bad:#d64545; --warn:#c9a227; --chip:#16202b;
}}
*{{box-sizing:border-box}}
body{{margin:0;font-family:"IBM Plex Sans",ui-sans-serif,sans-serif;background:
  radial-gradient(1200px 600px at 10% -10%, #12202c 0%, transparent 55%),
  radial-gradient(900px 500px at 100% 0%, #0f1a16 0%, transparent 50%),
  var(--bg);color:var(--text);min-height:100vh}}
#app-shell:not([hidden]){{display:grid;grid-template-columns:260px 1fr;min-height:100vh}}
aside{{border-right:1px solid var(--line);background:rgba(13,20,28,.92);padding:1.1rem .9rem;overflow:auto}}
main{{padding:1.25rem 1.5rem 2rem;overflow:auto}}
h1{{font-size:1.2rem;margin:0 0 .2rem;font-weight:600;letter-spacing:.01em}}
.sub{{color:var(--muted);font-size:.82rem;margin-bottom:.9rem;line-height:1.4}}
.brand{{font-size:.72rem;text-transform:uppercase;letter-spacing:.14em;color:var(--accent);margin-bottom:.35rem;font-weight:600}}
nav{{display:flex;flex-direction:column;gap:.3rem}}
nav button{{text-align:left;background:transparent;border:1px solid transparent;color:var(--text);padding:.55rem .7rem;border-radius:6px;cursor:pointer;font:inherit;font-size:.9rem}}
nav button:hover,nav button.active{{background:var(--chip);border-color:var(--line)}}
.top{{display:flex;gap:.75rem;flex-wrap:wrap;align-items:end;margin-bottom:1.1rem}}
input{{background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.55rem .7rem;border-radius:6px;min-width:200px;font:inherit}}
.btn{{background:var(--accent);color:#04110c;border:0;border-radius:6px;padding:.55rem .95rem;font-weight:600;cursor:pointer;font:inherit}}
.btn.secondary{{background:transparent;color:var(--text);border:1px solid var(--line)}}
.pill{{display:inline-block;padding:.2rem .55rem;border-radius:4px;background:var(--chip);color:var(--muted);font-size:.75rem;font-family:"IBM Plex Mono",monospace}}
.pill.ok{{color:var(--ok)}} .pill.bad{{color:var(--bad)}}
#view-dashboard,#view-controls,#view-exchange,#view-scanner,#view-chart,#view-regression,#view-indicators,#view-mtf,#view-strategy,#view-signal-mgmt,#view-trades,#view-performance{{display:none}}
#view-json{{display:block}}
.sig-table-wrap{{overflow:auto;border:1px solid var(--line);border-radius:10px;background:var(--panel)}}
.sig-table{{width:100%;border-collapse:collapse;font-size:.78rem;font-family:"IBM Plex Mono",monospace}}
.sig-table th,.sig-table td{{padding:.45rem .55rem;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}}
.sig-table th{{color:var(--muted);font-weight:500;position:sticky;top:0;background:var(--panel2)}}
.sig-table tr{{cursor:pointer}}
.sig-table tr:hover,.sig-table tr.active{{background:rgba(45,158,123,.08)}}
.sig-detail{{display:grid;grid-template-columns:1.2fr .8fr;gap:.85rem;margin-top:1rem}}
.sig-card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:1rem}}
.sig-card h2{{font-size:.95rem;margin:0 0 .55rem;font-weight:600}}
.sig-actions{{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:.75rem}}
.tm-tabs{{display:flex;flex-wrap:wrap;gap:.35rem;margin:.55rem 0 .75rem}}
.tm-tabs button{{background:var(--chip);border:1px solid var(--line);color:var(--muted);padding:.4rem .7rem;border-radius:6px;cursor:pointer;font:inherit;font-size:.8rem}}
.tm-tabs button.active{{color:var(--text);border-color:var(--accent);background:rgba(47,158,123,.12)}}
@media (max-width:1100px){{.sig-detail{{grid-template-columns:1fr}}}}
.strat-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.85rem;margin:.75rem 0}}
.strat-card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:1rem}}
.strat-card.disabled{{opacity:.55}}
.strat-card .head{{display:flex;justify-content:space-between;align-items:flex-start;gap:.6rem;margin-bottom:.65rem}}
.strat-card .name{{font-weight:600;font-size:.95rem}}
.strat-card .conds{{font-family:"IBM Plex Mono",monospace;font-size:.72rem;color:var(--muted);line-height:1.45;margin:.4rem 0}}
.strat-card .row{{display:grid;grid-template-columns:1fr 1fr;gap:.45rem;margin-top:.35rem}}
.strat-card label{{display:block;color:var(--muted);font-size:.68rem;margin-bottom:.2rem}}
.strat-card input,.strat-card select{{width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.4rem .5rem;border-radius:6px;font:inherit;font-size:.82rem}}
.strat-card .toggle{{display:flex;align-items:center;gap:.4rem;font-size:.78rem;color:var(--muted)}}
.strat-card .stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:.35rem;margin-top:.55rem}}
.strat-card .stat{{background:var(--panel2);border-radius:6px;padding:.4rem .45rem}}
.strat-card .stat .k{{font-size:.62rem;color:var(--muted);text-transform:uppercase}}
.strat-card .stat .v{{font-family:"IBM Plex Mono",monospace;font-size:.8rem;margin-top:.15rem}}
@media (max-width:1000px){{.strat-grid{{grid-template-columns:1fr}}}}
.mtf-grid{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.65rem;margin:.75rem 0}}
.mtf-card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:.9rem}}
.mtf-card .tf{{font-weight:600;font-size:1rem}}
.mtf-card .purpose{{color:var(--muted);font-size:.72rem;margin:.25rem 0 .55rem}}
.mtf-card .bias{{font-family:"IBM Plex Mono",monospace;font-size:1.05rem;margin-top:.2rem}}
@media (max-width:900px){{.mtf-grid{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
#chart-box,#reg-chart-box{{height:520px;width:100%;border:1px solid var(--line);border-radius:10px;background:#0b1218;position:relative}}
#reg-chart-box{{height:min(62vh,640px);min-height:420px}}
#chart-box.loading::after,#reg-chart-box.loading::after{{content:'Loading chart…';position:absolute;inset:0;display:flex;align-items:center;justify-content:center;background:rgba(11,18,24,.72);color:var(--muted);font-size:.95rem;z-index:2}}
.tf-row{{display:flex;flex-wrap:wrap;gap:.35rem;margin:.6rem 0}}
.tf-row button{{background:var(--chip);border:1px solid var(--line);color:var(--text);border-radius:4px;padding:.35rem .55rem;cursor:pointer;font:inherit;font-size:.78rem}}
.tf-row button.active{{border-color:var(--accent);color:var(--accent)}}
.reg-stage{{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(280px,.95fr);gap:1rem;align-items:start;margin-top:.35rem}}
.reg-chart-pane{{min-width:0}}
.reg-settings{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:.7rem .9rem}}
.reg-settings > summary{{cursor:pointer;font-weight:600;margin-bottom:.55rem;list-style:none}}
.reg-settings > summary::-webkit-details-marker{{display:none}}
.reg-settings .form-grid{{margin:.35rem 0 0}}
@media (max-width:1100px){{.reg-stage{{grid-template-columns:1fr}}}}
.reg-metrics{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.65rem;margin:.75rem 0}}
.reg-metric{{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:.75rem}}
.reg-metric .k{{color:var(--muted);font-size:.7rem;text-transform:uppercase;letter-spacing:.04em}}
.reg-metric .v{{font-family:"IBM Plex Mono",monospace;font-size:.95rem;margin-top:.35rem}}
@media (max-width:900px){{.reg-metrics{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
#ws-pill.ok{{color:var(--ok)}} #ws-pill.bad{{color:var(--bad)}}
.ind-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:.85rem;margin:.75rem 0;align-items:start}}
.ind-card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:.9rem 1rem 1rem;display:flex;flex-direction:column;gap:.55rem;min-width:0;overflow:visible}}
.ind-card.is-off{{border-style:dashed;border-color:#2a3a4c;background:rgba(17,24,32,.72)}}
.ind-card.is-off .name{{color:var(--muted)}}
.ind-card .head{{display:flex;justify-content:space-between;align-items:flex-start;gap:.65rem}}
.ind-card .name{{font-weight:600;line-height:1.25;min-width:0}}
.ind-card .badge{{display:inline-block;margin-left:.35rem;padding:.1rem .35rem;border-radius:4px;background:var(--chip);color:var(--muted);font-size:.65rem;font-weight:500;vertical-align:middle}}
.ind-card .vals{{font-family:"IBM Plex Mono",monospace;font-size:.74rem;color:var(--muted);line-height:1.5;word-break:break-word;overflow-wrap:anywhere}}
.ind-card .rules{{color:var(--muted);font-size:.72rem;line-height:1.4}}
.ind-card .row{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:.5rem .55rem;min-width:0}}
.ind-card .row.params{{grid-template-columns:repeat(auto-fit,minmax(120px,1fr))}}
.ind-card label{{display:block;color:var(--muted);font-size:.68rem;margin-bottom:.22rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.ind-card input,.ind-card select{{width:100%;min-width:0 !important;max-width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.42rem .5rem;border-radius:6px;font:inherit;font-size:.82rem}}
.ind-card input:disabled,.ind-card select:disabled{{opacity:.7;cursor:not-allowed}}
.ind-card .toggle{{display:inline-flex;align-items:center;gap:.4rem;font-size:.78rem;color:var(--text);flex:0 0 auto;white-space:nowrap;cursor:pointer;user-select:none}}
.ind-card .toggle input{{width:auto;min-width:0 !important;accent-color:var(--accent)}}
.ind-card .hint{{color:var(--muted);font-size:.7rem;line-height:1.35}}
.compare-table{{width:100%;border-collapse:collapse;font-size:.78rem;margin-top:.5rem}}
.compare-table th,.compare-table td{{border-bottom:1px solid var(--line);padding:.4rem .35rem;text-align:left}}
.compare-table th{{color:var(--muted);font-size:.68rem;text-transform:uppercase}}
.scan-table{{width:100%;border-collapse:collapse;font-size:.78rem;margin-top:.75rem}}
.scan-table th,.scan-table td{{border-bottom:1px solid var(--line);padding:.45rem .4rem;text-align:left;white-space:nowrap}}
.scan-table th{{color:var(--muted);font-weight:500;text-transform:uppercase;letter-spacing:.03em;font-size:.68rem}}
.scan-table tr.fail{{opacity:.55}}
.scan-wrap{{overflow:auto;max-height:55vh;border:1px solid var(--line);border-radius:8px;background:var(--panel)}}
.form-grid{{display:grid;grid-template-columns:1fr 1fr;gap:.75rem;margin:.75rem 0}}
.form-grid label{{display:block;color:var(--muted);font-size:.75rem;margin-bottom:.3rem}}
.form-grid input{{width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.55rem .7rem;border-radius:6px;font:inherit}}
.form-grid .full{{grid-column:1/-1}}
@media (max-width:700px){{.form-grid{{grid-template-columns:1fr}}}}
.ctrl-grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.65rem;margin-top:.75rem}}
.ctrl-btn{{background:var(--panel);border:1px solid var(--line);color:var(--text);border-radius:8px;padding:.85rem .7rem;cursor:pointer;font:inherit;text-align:left}}
.ctrl-btn:hover{{border-color:#3a5168}}
.ctrl-btn .t{{font-weight:600;font-size:.92rem;display:block}}
.ctrl-btn .d{{color:var(--muted);font-size:.72rem;margin-top:.25rem;display:block}}
.ctrl-btn.danger{{border-color:#5a2a2a;background:#1a1010}}
.ctrl-btn.danger:hover{{border-color:var(--bad)}}
.ctrl-btn.warn{{border-color:#5a4a1a}}
.flags{{display:flex;flex-wrap:wrap;gap:.45rem;margin:.75rem 0}}
.sw-row{{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:.65rem;margin:.85rem 0 1rem}}
.sw-card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:.85rem .9rem;display:flex;justify-content:space-between;align-items:center;gap:.75rem}}
.sw-card.locked{{opacity:.72}}
.sw-card .sw-title{{font-weight:600;font-size:.9rem}}
.sw-card .sw-sub{{color:var(--muted);font-size:.7rem;margin-top:.2rem;line-height:1.35}}
.sw-card .sw-state{{font-family:"IBM Plex Mono",monospace;font-size:.72rem;margin-top:.35rem}}
.sw-card .sw-state.on{{color:var(--ok)}}
.sw-card .sw-state.off{{color:var(--bad)}}
.switch{{position:relative;display:inline-block;width:46px;height:26px;flex-shrink:0}}
.switch input{{opacity:0;width:0;height:0}}
.switch .slider{{position:absolute;cursor:pointer;inset:0;background:#2a3544;border-radius:26px;transition:.2s}}
.switch .slider:before{{position:absolute;content:"";height:20px;width:20px;left:3px;top:3px;background:#d7e0ea;border-radius:50%;transition:.2s}}
.switch input:checked + .slider{{background:var(--accent)}}
.switch input:checked + .slider:before{{transform:translateX(20px)}}
.switch input:disabled + .slider{{opacity:.45;cursor:not-allowed}}
@media (max-width:900px){{.ctrl-grid{{grid-template-columns:1fr 1fr}}}}
@media (max-width:520px){{.ctrl-grid{{grid-template-columns:1fr}}}}
.dash-head{{display:flex;justify-content:space-between;gap:1rem;flex-wrap:wrap;align-items:flex-end;margin-bottom:1rem}}
.meta{{display:flex;gap:.5rem;flex-wrap:wrap}}
.grid{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.85rem}}
.metric{{background:linear-gradient(180deg,var(--panel) 0%,var(--panel2) 100%);border:1px solid var(--line);border-radius:10px;padding:1rem 1.05rem;min-height:108px;display:flex;flex-direction:column;justify-content:space-between}}
.metric .label{{color:var(--muted);font-size:.78rem;letter-spacing:.04em;text-transform:uppercase;font-weight:500}}
.metric .value{{font-family:"IBM Plex Mono",monospace;font-size:1.45rem;font-weight:500;margin-top:.55rem;letter-spacing:-.02em}}
.metric .value.ok{{color:var(--ok)}} .metric .value.bad{{color:var(--bad)}}
.metric .hint{{color:var(--muted);font-size:.75rem;margin-top:.35rem}}
.metric.accent{{border-color:#245747}}
.section-title{{font-size:1rem;font-weight:600;margin:0 0 .75rem}}
.status-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.7rem}}
.status-row{{display:flex;align-items:center;justify-content:space-between;gap:.75rem;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:.75rem .9rem}}
.status-row .name{{font-size:.9rem;font-weight:500}}
.status-row .detail{{color:var(--muted);font-size:.72rem;font-family:"IBM Plex Mono",monospace;margin-top:.2rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:42vw}}
.badge{{flex-shrink:0;min-width:5.2rem;text-align:center;padding:.28rem .55rem;border-radius:4px;font-size:.72rem;font-weight:600;letter-spacing:.04em;text-transform:uppercase;font-family:"IBM Plex Mono",monospace}}
.badge.ok{{background:#143528;color:var(--ok)}}
.badge.degraded{{background:#3a3010;color:var(--warn)}}
.badge.error{{background:#3a1515;color:var(--bad)}}
.badge.unknown,.badge.info{{background:var(--chip);color:var(--muted)}}
pre{{white-space:pre-wrap;word-break:break-word;background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:1rem;max-height:70vh;overflow:auto;font-size:.8rem;font-family:"IBM Plex Mono",monospace}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:1rem}}
@media (max-width:1100px){{.grid{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
@media (max-width:860px){{#app-shell:not([hidden]){{grid-template-columns:1fr}} aside{{border-right:0;border-bottom:1px solid var(--line)}} .grid{{grid-template-columns:1fr 1fr}} .status-grid{{grid-template-columns:1fr}}}}
@media (max-width:520px){{.grid{{grid-template-columns:1fr}}}}
.gen-list{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:1rem;margin-bottom:.85rem}}
.gen-list h2{{font-size:.95rem;margin:0 0 .55rem;font-weight:600}}
.gen-list ul{{margin:0;padding-left:1.1rem;color:var(--muted);font-size:.85rem;line-height:1.55}}
.gen-list table{{width:100%;border-collapse:collapse;font-size:.78rem;font-family:"IBM Plex Mono",monospace}}
.gen-list th,.gen-list td{{text-align:left;padding:.4rem .45rem;border-bottom:1px solid var(--line);vertical-align:top}}
.gen-list th{{color:var(--muted);font-weight:500}}
#gen-metrics .metric .value{{font-size:1rem;word-break:break-word;overflow-wrap:anywhere}}
#gen-rows .detail{{word-break:break-word;overflow-wrap:anywhere}}
details > summary{{list-style:none}}
details > summary::-webkit-details-marker{{display:none}}
#login-gate{{position:fixed;inset:0;z-index:50;display:flex;align-items:center;justify-content:center;padding:1.5rem;
  background:radial-gradient(ellipse at 30% 20%,#143028 0%,transparent 45%),radial-gradient(ellipse at 80% 80%,#122238 0%,transparent 40%),var(--bg)}}
#login-gate[hidden]{{display:none !important}}
.login-card{{width:min(420px,100%);background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:1.6rem 1.5rem 1.4rem;box-shadow:0 18px 50px rgba(0,0,0,.35)}}
.login-card .brand{{letter-spacing:.14em;text-transform:uppercase;font-size:.72rem;color:var(--accent);font-weight:600}}
.login-card h1{{margin:.35rem 0 .25rem;font-size:1.55rem;font-weight:600}}
.login-card .sub{{margin:0 0 1.2rem}}
.login-card label{{display:block;font-size:.78rem;color:var(--muted);margin:0 0 .35rem}}
.login-card input{{width:100%;box-sizing:border-box;background:var(--panel2);border:1px solid var(--line);color:var(--text);
  border-radius:8px;padding:.7rem .85rem;font:inherit;margin:0 0 .9rem}}
.login-card input:focus{{outline:1px solid var(--accent);border-color:var(--accent)}}
.login-card .btn{{width:100%;justify-content:center;padding:.75rem 1rem}}
.login-card .err{{color:var(--bad);font-size:.85rem;min-height:1.2em;margin:.35rem 0 .7rem}}
.login-card .hint{{margin-top:.9rem;font-size:.78rem;color:var(--muted)}}
#app-shell[hidden]{{display:none !important}}
body.gated{{display:block;min-height:100vh}}
</style></head>
<body class="gated">
<div id="login-gate">
  <form class="login-card" id="login-form" autocomplete="on">
    <div class="brand">Spot TA · Admin</div>
    <h1>Sign in</h1>
    <p class="sub">Enter the admin password to open the control panel.</p>
    <label for="login-password">Password</label>
    <input id="login-password" name="password" type="password" placeholder="Admin password" autocomplete="current-password" required autofocus/>
    <div id="totp-wrap" hidden>
      <label for="login-totp">Authenticator code</label>
      <input id="login-totp" name="totp" type="text" inputmode="numeric" pattern="[0-9]*" placeholder="6-digit TOTP" autocomplete="one-time-code"/>
    </div>
    <div class="err" id="login-err" aria-live="polite"></div>
    <button class="btn" type="submit" id="login-submit">Login</button>
    <p class="hint">Session cookie auth · Spot only · Live trading gated</p>
  </form>
</div>
<div id="app-shell" hidden>
<aside>
  <div class="brand">Spot TA · Admin</div>
  <h1>Control Panel</h1>
  <div class="sub">Independent modules · Spot only · Live gated</div>
  <nav id="nav">{nav}</nav>
</aside>
<main>
  <div class="top">
    <button class="btn" id="load" type="button">Refresh</button>
    <button class="btn secondary" id="auto" type="button">Poll: off</button>
    <button class="btn secondary" id="logout" type="button">Logout</button>
    <span id="health" class="pill">health…</span>
    <span id="ws-pill" class="pill">ws…</span>
    <span id="auth-role" class="pill">role…</span>
  </div>

  <section id="view-dashboard">
    <div class="dash-head">
      <div>
        <div class="brand">§3.1 Main Dashboard</div>
        <h1>Account Overview</h1>
        <div class="sub" id="dash-sub">Simulated spot account · no code changes required</div>
      </div>
      <div class="meta">
        <span class="pill" id="m-mode">mode</span>
        <span class="pill" id="m-symbol">symbol</span>
        <span class="pill" id="m-cycle">cycle</span>
        <span class="pill" id="m-api">api</span>
      </div>
    </div>
    <div class="grid" id="metrics"></div>
    <h1 class="section-title" style="margin-top:1.4rem">Performance</h1>
    <div class="sub" style="margin-top:-.35rem">Realized / unrealized PnL · fees · risk stats</div>
    <div class="grid" id="perf-metrics"></div>
    <h1 class="section-title" style="margin-top:1.4rem">System Status</h1>
    <div class="sub" style="margin-top:-.35rem">Separate indicators for every service</div>
    <div class="status-grid" id="sys-status"></div>
  </section>

  <section id="view-controls">
    <div class="dash-head">
      <div>
        <div class="brand">§3.2 Trading Control Center</div>
        <h1>Engine Controls</h1>
        <div class="sub">Complete control without changing source code</div>
      </div>
      <div class="meta" id="ctrl-meta"></div>
    </div>
    <div class="flags" id="ctrl-flags"></div>
    <div class="sub" style="margin-top:.35rem">Quick On / Off</div>
    <div class="sw-row" id="ctrl-toggles"></div>
    <div class="sub">Emergency policy</div>
    <div class="top" style="margin-top:.35rem">
      <select id="policy" style="background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.5rem .7rem;border-radius:6px;font:inherit">
        <option value="block_entries">block_entries (default — keep positions)</option>
        <option value="protect_with_stops">protect_with_stops</option>
        <option value="close_simulated">close_simulated (sim/paper only)</option>
      </select>
      <button class="btn secondary" id="set-policy" type="button">Set policy</button>
    </div>
    <div class="ctrl-grid" id="ctrl-grid"></div>
    <pre id="ctrl-out" style="margin-top:1rem;max-height:28vh"></pre>
  </section>

  <section id="view-exchange">
    <div class="dash-head">
      <div>
        <div class="brand">§3.3 Exchange API Management</div>
        <h1>Binance API Settings</h1>
        <div class="sub">Encrypted at rest · secret never re-displayed · withdraw forbidden · live gated</div>
      </div>
      <div class="meta" id="ex-meta"></div>
    </div>
    <div class="status-grid" id="ex-status"></div>
    <div class="card" style="margin-top:1rem">
      <div class="section-title">Credentials</div>
      <div class="form-grid">
        <div class="full"><label>API Name</label><input id="ex-name" placeholder="Binance Spot" autocomplete="off"/></div>
        <div><label>API Key</label><input id="ex-key" placeholder="Paste key" autocomplete="off"/></div>
        <div><label>API Secret</label><input id="ex-secret" type="password" placeholder="Paste secret (kept until Connect succeeds)" autocomplete="new-password"/></div>
      </div>
      <div class="ctrl-grid" id="ex-actions"></div>
      <div class="sub" style="margin-top:.8rem">Public market data works without private credentials. Live execution stays disabled until legal authorization is verified.</div>
      <details style="margin-top:1rem">
        <summary style="cursor:pointer;color:var(--muted);font-size:.85rem">Connection / API details</summary>
        <pre id="ex-out" style="margin-top:.6rem;max-height:28vh"></pre>
      </details>
    </div>
  </section>

  <section id="view-chart">
    <div class="dash-head">
      <div>
        <div class="brand">§4 Professional Charting</div>
        <h1>Interactive Chart</h1>
        <div class="sub">Candles · volume · overlays · closed-candle confirmed signals</div>
      </div>
      <div class="meta" id="ch-meta"></div>
    </div>
    <div class="top">
      <input id="ch-symbol" placeholder="BTC/USDT" style="min-width:140px"/>
      <select id="ch-type" style="background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.5rem .7rem;border-radius:6px;font:inherit">
        <option value="candlestick">Candlestick</option>
        <option value="line">Line</option>
        <option value="volume">Volume focus</option>
      </select>
      <button class="btn" id="ch-load" type="button">Load chart</button>
    </div>
    <div class="tf-row" id="ch-tf"></div>
    <div id="chart-box"></div>
    <div class="sub" id="ch-policy" style="margin-top:.6rem"></div>
    <pre id="ch-out" style="margin-top:.75rem;max-height:18vh"></pre>
  </section>

  <section id="view-indicators">
    <div class="dash-head">
      <div>
        <div class="brand">§6 / §6.1 Technical Indicator Engine</div>
        <h1>Indicator Management</h1>
        <div class="sub">Edit any card (including optional/off). Toggle enabled + Save to include in signals. Analysis TF defaults to 15m.</div>
      </div>
      <div class="meta" id="ind-meta"></div>
    </div>
    <div class="top">
      <input id="ind-symbol" placeholder="BTC/USDT" style="min-width:140px"/>
      <select id="ind-tf" style="background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.5rem .7rem;border-radius:6px;font:inherit">
        <option value="15m" selected>15m</option>
        <option value="5m">5m</option>
        <option value="1h">1h</option>
        <option value="4h">4h</option>
      </select>
      <select id="ind-source" style="background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.5rem .7rem;border-radius:6px;font:inherit">
        <option value="close">Close</option>
        <option value="open">Open</option>
        <option value="hl2">HL2</option>
        <option value="hlc3">HLC3</option>
        <option value="ohlc4">OHLC4</option>
      </select>
      <button class="btn" id="ind-load" type="button">Refresh</button>
      <button class="btn secondary" id="ind-save" type="button">Save settings</button>
      <button class="btn secondary" id="ind-compare" type="button">Compare</button>
    </div>
    <div class="ind-grid" id="ind-grid"></div>
    <h1 class="section-title" style="margin-top:1rem">Historical Signals</h1>
    <div class="scan-wrap" style="max-height:28vh"><table class="scan-table" id="ind-hist-table"><thead><tr>
      <th>Time</th><th>Indicator</th><th>Kind</th><th>Code</th><th>Weight</th><th>Detail</th>
    </tr></thead><tbody></tbody></table></div>
    <h1 class="section-title" style="margin-top:1rem">Performance Compare</h1>
    <div class="scan-wrap" style="max-height:28vh"><table class="compare-table" id="ind-compare-table"><thead><tr>
      <th>Indicator</th><th>Total</th><th>Buy</th><th>Sell</th><th>Context</th><th>Weighted</th><th>Last</th>
    </tr></thead><tbody></tbody></table></div>
    <pre id="ind-out" style="margin-top:.75rem;max-height:18vh"></pre>
  </section>

  <section id="view-regression">
    <div class="dash-head">
      <div>
        <div class="brand">§5.1–§5.5 Regression Engine</div>
        <h1>Auto Drawing &amp; Trend Analysis</h1>
        <div class="sub">Channel · labels · non-repainting history · live WebSocket (no auto page refresh)</div>
      </div>
      <div class="meta" id="reg-meta"></div>
    </div>
    <div class="top">
      <input id="reg-symbol" placeholder="BTC/USDT" style="min-width:140px"/>
      <button class="btn" id="reg-load" type="button">Recompute</button>
      <button class="btn secondary" id="reg-save" type="button">Save settings</button>
    </div>
    <div class="reg-stage">
      <div class="reg-chart-pane">
        <div class="tf-row" id="reg-tf"></div>
        <div id="reg-chart-box"></div>
        <div class="reg-metrics" id="reg-metrics"></div>
        <div class="sub" id="reg-formula" style="margin-top:.6rem"></div>
      </div>
      <details class="reg-settings" open>
        <summary>Engine settings</summary>
        <div class="form-grid" id="reg-controls">
          <div>
            <label>Lookback</label>
            <input id="reg-lookback" type="number" min="10" max="500" value="100"/>
          </div>
          <div>
            <label>Source</label>
            <select id="reg-source" style="width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.55rem .7rem;border-radius:6px;font:inherit">
              <option value="close">Close</option>
              <option value="open">Open</option>
              <option value="hl2">HL2</option>
              <option value="hlc3">HLC3</option>
              <option value="ohlc4">OHLC4</option>
            </select>
          </div>
          <div>
            <label>Upper Deviation (σ)</label>
            <input id="reg-upper" type="number" min="0" max="10" step="0.1" value="2.0"/>
          </div>
          <div>
            <label>Lower Deviation (σ)</label>
            <input id="reg-lower" type="number" min="0" max="10" step="0.1" value="2.0"/>
          </div>
          <div>
            <label>Slope normalize</label>
            <select id="reg-slope-norm" style="width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.55rem .7rem;border-radius:6px;font:inherit">
              <option value="price_bps">Price (bps/bar)</option>
              <option value="atr">ATR units</option>
            </select>
          </div>
          <div>
            <label>Min slope (norm)</label>
            <input id="reg-min-slope" type="number" min="0" step="0.05" value="2.0"/>
          </div>
          <div>
            <label>Sideways slope (norm)</label>
            <input id="reg-side-slope" type="number" min="0" step="0.05" value="1.0"/>
          </div>
          <div>
            <label>Min R² (fit)</label>
            <input id="reg-min-r2" type="number" min="0" max="1" step="0.01" value="0.45"/>
          </div>
          <div class="full" style="display:flex;flex-wrap:wrap;gap:.85rem;align-items:center;padding-top:.35rem">
            <label style="display:flex;gap:.4rem;align-items:center;margin:0;color:var(--text);font-size:.85rem"><input type="checkbox" id="reg-ch-enabled" checked/> Enable Regression Channel</label>
            <label style="display:flex;gap:.4rem;align-items:center;margin:0;color:var(--text);font-size:.85rem"><input type="checkbox" id="reg-show-line" checked/> Line Visibility</label>
            <label style="display:flex;gap:.4rem;align-items:center;margin:0;color:var(--text);font-size:.85rem"><input type="checkbox" id="reg-show-ch" checked/> Channel Visibility</label>
            <label style="display:flex;gap:.4rem;align-items:center;margin:0;color:var(--text);font-size:.85rem"><input type="checkbox" id="reg-signals" checked/> Regression Signals</label>
            <label style="display:flex;gap:.4rem;align-items:center;margin:0;color:var(--text);font-size:.85rem"><input type="checkbox" id="reg-block-bear" checked/> Block bullish on bearish regime</label>
          </div>
        </div>
      </details>
    </div>
    <pre id="reg-out" style="margin-top:.75rem;max-height:18vh"></pre>
  </section>

  <section id="view-mtf">
    <div class="dash-head">
      <div>
        <div class="brand">§8 Multi-Timeframe Analysis</div>
        <h1>Synchronized Confluence</h1>
        <div class="sub">1h direction · 15m entry/analysis (all positions) · 5m timing · HTF veto · closed-candle sync</div>
      </div>
      <div class="meta" id="mtf-meta"></div>
    </div>
    <div class="top">
      <input id="mtf-symbol" placeholder="BTC/USDT" style="min-width:140px"/>
      <button class="btn" id="mtf-load" type="button">Analyze</button>
      <button class="btn secondary" id="mtf-save" type="button">Save settings</button>
    </div>
    <div class="form-grid">
      <div>
        <label>Min BUY confluence</label>
        <input id="mtf-min-conf" type="number" min="2" max="10" value="4"/>
      </div>
      <div>
        <label>HTF conflict score scale</label>
        <input id="mtf-scale" type="number" min="0" max="1" step="0.05" value="0.35"/>
      </div>
      <div class="full" style="display:flex;flex-wrap:wrap;gap:.85rem;align-items:center;padding-top:.35rem">
        <label style="display:flex;gap:.4rem;align-items:center;margin:0;color:var(--text);font-size:.85rem"><input type="checkbox" id="mtf-block-bear" checked/> Strong 1h bearish blocks BUY</label>
        <label style="display:flex;gap:.4rem;align-items:center;margin:0;color:var(--text);font-size:.85rem"><input type="checkbox" id="mtf-1m-opt" checked/> 1m optional</label>
      </div>
    </div>
    <div class="mtf-grid" id="mtf-frames"></div>
    <div class="reg-metrics" id="mtf-metrics"></div>
    <div class="sub" id="mtf-example" style="margin-top:.4rem"></div>
    <pre id="mtf-out" style="margin-top:.75rem;max-height:28vh"></pre>
  </section>

  <section id="view-signal-mgmt">
    <div class="dash-head">
      <div>
        <div class="brand">§15 Signal Management</div>
        <h1>Signal Management</h1>
        <div class="sub">Inspect acceptance/rejection · audited changes · immutable after paper execution</div>
      </div>
      <div class="meta" id="sig-meta"></div>
    </div>
    <div style="display:flex;gap:.6rem;flex-wrap:wrap;margin:.5rem 0 0.85rem;align-items:end">
      <div>
        <div class="sub" style="margin:0 0 .25rem">Status filter</div>
        <select id="sig-status-filter" style="background:var(--panel2);border:1px solid var(--line);color:var(--text);padding:.5rem .65rem;border-radius:6px;font:inherit">
          <option value="">All</option>
          <option>Detected</option><option>Analyzing</option><option>Qualified</option>
          <option>Rejected</option><option>Paper Executed</option><option>Expired</option><option>Cancelled</option>
        </select>
      </div>
      <button class="btn secondary" type="button" id="sig-refresh">Refresh</button>
    </div>
    <div class="sig-table-wrap" style="max-height:340px">
      <table class="sig-table" id="sig-table">
        <thead><tr id="sig-head"></tr></thead>
        <tbody id="sig-body"><tr><td colspan="12">No signals yet.</td></tr></tbody>
      </table>
    </div>
    <div class="sig-detail">
      <div class="sig-card">
        <h2>Decision inspect</h2>
        <div class="sub" id="sig-decision-summary">Select a signal to see why it was accepted or rejected.</div>
        <pre id="sig-decision-out" style="margin:0;white-space:pre-wrap;font-size:.78rem;color:var(--muted)">—</pre>
        <div class="sig-actions">
          <button class="btn secondary" type="button" id="sig-cancel" disabled>Cancel (logged)</button>
          <button class="btn secondary" type="button" id="sig-expire" disabled>Expire (logged)</button>
          <button class="btn secondary" type="button" id="sig-annotate" disabled>Annotate (logged)</button>
        </div>
        <div class="sub" style="margin-top:.65rem">Hard rule: never silently change a historical signal after execution — all changes are audited.</div>
      </div>
      <div class="sig-card">
        <h2>Record + audit</h2>
        <pre id="sig-record-out" style="margin:0;white-space:pre-wrap;font-size:.78rem;color:var(--muted)">—</pre>
      </div>
    </div>
  </section>

  <section id="view-strategy">
    <div class="dash-head">
      <div>
        <div class="brand">§10 Strategy Management</div>
        <h1>Strategies A–D</h1>
        <div class="sub">Enable/config per strategy · single-winner dedupe · paper stats · historical performance</div>
      </div>
      <div class="meta" id="strat-meta"></div>
    </div>
    <div class="top">
      <button class="btn" id="strat-load" type="button">Refresh</button>
      <button class="btn secondary" id="strat-eval" type="button">Evaluate live</button>
      <button class="btn secondary" id="strat-save" type="button">Save all</button>
    </div>
    <div class="sub" id="strat-dedupe"></div>
    <div class="strat-grid" id="strat-cards"></div>
    <pre id="strat-out" style="margin-top:.75rem;max-height:22vh"></pre>
  </section>

  <section id="view-scanner">
    <div class="dash-head">
      <div>
        <div class="brand">§3.4 Market Scanner</div>
        <h1>Binance Spot USDT Watchlist</h1>
        <div class="sub">Liquid universe sync · multi-pair route · live exchangeInfo · admin filters</div>
      </div>
      <div class="meta" id="sc-meta"></div>
    </div>
    <div class="top">
      <input id="sc-symbol" placeholder="Add e.g. ADAUSDT" style="min-width:160px"/>
      <button class="btn" id="sc-add" type="button">Add symbol</button>
      <button class="btn secondary" id="sc-scan" type="button">Scan now</button>
      <button class="btn secondary" id="sc-universe" type="button">Sync liquid universe</button>
    </div>
    <div class="sub" id="sc-multipair" style="margin:.55rem 0 .35rem">Multi-pair route…</div>
    <div class="flags" id="sc-watch"></div>
    <div class="form-grid" id="sc-filters"></div>
    <div class="form-grid" id="sc-universe-fields" style="margin-top:.5rem"></div>
    <button class="btn secondary" id="sc-save-filters" type="button">Save filters</button>
    <button class="btn secondary" id="sc-save-universe" type="button">Save multi-pair / universe</button>
    <div class="scan-wrap"><table class="scan-table"><thead id="sc-head"></thead><tbody id="sc-body"></tbody></table></div>
    <pre id="sc-out" style="margin-top:1rem;max-height:20vh"></pre>
  </section>

  <section id="view-trades">
    <div class="dash-head">
      <div>
        <div class="brand">§16 Trade Management</div>
        <h1>Trade Management</h1>
        <div class="sub">One buy = one history row · Status: TP Hit / SL Hit (or Open · SL+TP armed)</div>
      </div>
      <div class="meta" id="tm-meta"></div>
    </div>
    <div class="tm-tabs" id="tm-tabs">
      <button type="button" data-bucket="open_positions" class="active">Open Positions</button>
      <button type="button" data-bucket="pending_orders">Pending Orders</button>
      <button type="button" data-bucket="completed_trades">Completed Trades</button>
      <button type="button" data-bucket="cancelled_orders">Cancelled</button>
      <button type="button" data-bucket="rejected_orders">Rejected</button>
      <button type="button" data-bucket="partial_fills">Partial Fills</button>
    </div>
    <div class="grid" id="tm-settle-metrics" style="margin:.85rem 0 1rem;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:.65rem"></div>
    <div class="sig-table-wrap" style="max-height:320px">
      <table class="sig-table">
        <thead><tr id="tm-head"></tr></thead>
        <tbody id="tm-body"><tr><td colspan="12">No rows.</td></tr></tbody>
      </table>
    </div>
    <div class="sig-detail">
      <div class="sig-card">
        <h2>Trade details</h2>
        <div class="sub" id="tm-detail-summary">Select a row for details.</div>
        <pre id="tm-detail-out" style="margin:0;white-space:pre-wrap;font-size:.78rem;color:var(--muted)">—</pre>
        <div class="sig-actions">
          <button class="btn secondary" type="button" id="tm-cancel" disabled>Cancel Pending Entry</button>
          <button class="btn secondary" type="button" id="tm-pause">Pause New Entries</button>
          <button class="btn secondary" type="button" id="tm-exit">Request Simulated Exit</button>
          <button class="btn secondary" type="button" id="tm-chart">View Chart</button>
          <button class="btn secondary" type="button" id="tm-signal">View Signal Snapshot</button>
          <button class="btn secondary" type="button" id="tm-export">Export History</button>
        </div>
        <div class="sub" style="margin-top:.65rem">Safety: administrative actions require permissions and produce audit records.</div>
      </div>
      <div class="sig-card">
        <h2>Action result / audit</h2>
        <pre id="tm-action-out" style="margin:0;white-space:pre-wrap;font-size:.78rem;color:var(--muted)">—</pre>
      </div>
    </div>
  </section>

  <section id="view-performance">
    <div class="dash-head">
      <div>
        <div class="brand">Performance Analytics</div>
        <h1>Performance</h1>
        <div class="sub" id="perf-page-sub">Realized / unrealized PnL · fees · win rate · drawdown</div>
      </div>
      <div class="meta" id="perf-page-meta"></div>
    </div>
    <div class="grid" id="perf-page-account"></div>
    <h1 class="section-title" style="margin-top:1.4rem">PnL &amp; Risk</h1>
    <div class="sub" style="margin-top:-.35rem">Same metrics as Dashboard Performance (live session truth)</div>
    <div class="grid" id="perf-page-metrics"></div>
    <h1 class="section-title" style="margin-top:1.4rem">Trade Stats</h1>
    <div class="grid" id="perf-page-stats"></div>
    <details style="margin-top:1.1rem">
      <summary style="cursor:pointer;color:var(--muted);font-size:.85rem">Raw API response</summary>
      <pre id="perf-page-out" style="margin-top:.6rem;max-height:28vh"></pre>
    </details>
  </section>

  <section id="view-json">
    <div class="dash-head">
      <div>
        <div class="brand" id="gen-brand">Admin Module</div>
        <h1 id="title">Module</h1>
        <div class="sub" id="path">/api/admin/…</div>
      </div>
      <div class="meta" id="gen-meta"></div>
    </div>
    <div class="sub" id="gen-note" style="margin-top:-.4rem"></div>
    <div class="grid" id="gen-metrics"></div>
    <h1 class="section-title" style="margin-top:1.2rem">Details</h1>
    <div class="status-grid" id="gen-rows"></div>
    <div id="gen-lists" style="margin-top:1rem"></div>
    <details style="margin-top:1.1rem">
      <summary style="cursor:pointer;color:var(--muted);font-size:.85rem">Raw API response</summary>
      <pre id="out" style="margin-top:.6rem">Select a module.</pre>
    </details>
  </section>
</main>
<script>
const ADMIN_LIVE = {json.dumps(live_config_for_ui())};
const METRICS = [
  {{key:'initial_capital', label:'Initial Capital', hint:'Starting sim capital', money:true, simOnly:true}},
  {{key:'current_simulated_equity', label:'Current Equity', hint:'Mark-to-market', money:true, accent:true}},
  {{key:'available_balance', label:'Available Balance', hint:'Free USDT', money:true}},
  {{key:'locked_balance', label:'Locked Balance', hint:'In open positions', money:true}},
  {{key:'active_positions', label:'Active Positions', hint:'Open spot positions', money:false}},
  {{key:'total_trades', label:'Total Trades', hint:'Closed round-trips', money:false}},
  {{key:'total_buy_orders', label:'Total Buy Orders', hint:'Buy fills', money:false}},
  {{key:'total_sell_orders', label:'Total Sell Orders', hint:'Sell fills', money:false}},
];
const SYS_LABELS = [
  'Binance API Status','Market Data Status','WebSocket Status','Scanner Status',
  'Indicator Engine Status','Regression Engine Status','Strategy Engine Status',
  'Risk Engine Status','Execution Mode','Last Successful Data Update'
];
const PERF = [
  {{key:'total_realized_net_pnl', label:'Total Realized Net PnL', hint:'Closed trades net', money:true, signed:true, accent:true}},
  {{key:'unrealized_pnl', label:'Unrealized PnL', hint:'Open position MTM', money:true, signed:true}},
  {{key:'daily_pnl', label:'Daily PnL', hint:'Realized last 24h', money:true, signed:true}},
  {{key:'weekly_pnl', label:'Weekly PnL', hint:'Realized last 7d', money:true, signed:true}},
  {{key:'monthly_pnl', label:'Monthly PnL', hint:'Realized last 30d', money:true, signed:true}},
  {{key:'total_trading_fees', label:'Total Trading Fees', hint:'Fees paid', money:true}},
  {{key:'win_rate_pct', label:'Win Rate', hint:'Winning closes', pct:true}},
  {{key:'profit_factor_display', label:'Profit Factor', hint:'Gross win / |loss|', raw:true}},
  {{key:'maximum_drawdown', label:'Maximum Drawdown', hint:'Peak to trough', pct:true}},
];
const out = document.getElementById('out');
const title = document.getElementById('title');
const pathEl = document.getElementById('path');
const health = document.getElementById('health');
const viewDash = document.getElementById('view-dashboard');
const viewCtrl = document.getElementById('view-controls');
const viewEx = document.getElementById('view-exchange');
const viewScan = document.getElementById('view-scanner');
const viewChart = document.getElementById('view-chart');
const viewInd = document.getElementById('view-indicators');
const viewReg = document.getElementById('view-regression');
const viewMtf = document.getElementById('view-mtf');
const viewStrat = document.getElementById('view-strategy');
const viewSig = document.getElementById('view-signal-mgmt');
const viewTrades = document.getElementById('view-trades');
const viewPerf = document.getElementById('view-performance');
const viewJson = document.getElementById('view-json');
const PERF_ACCOUNT = [
  {{key:'equity_usdt', label:'Equity', hint:'Mark-to-market', money:true, accent:true}},
  {{key:'available_balance', label:'Available', hint:'Free USDT', money:true}},
  {{key:'active_positions', label:'Open Positions', hint:'Simultaneous books', money:false}},
  {{key:'initial_capital', label:'Starting Capital', hint:'Session / sim start', money:true}},
];
const PERF_STATS = [
  {{key:'closed_trades', label:'Closed Trades', hint:'Round trips', money:false}},
  {{key:'winning_trades', label:'Winning Trades', hint:'Profitable closes', money:false}},
  {{key:'win_rate_pct', label:'Win Rate', hint:'Wins / closes', pct:true}},
  {{key:'profit_factor_display', label:'Profit Factor', hint:'Gross win / |loss|', raw:true}},
];
let sigState = {{ signals: [], selected: null }};
let tmState = {{ snap: null, bucket: 'open_positions', selected: null }};
const TM_COLS = [
  ['status','Status'],['settle','Settle'],['trade_id','Trade/Order ID'],['symbol','Symbol'],['strategy_name','Strategy'],
  ['entry_price','Entry'],['average_entry_price','Avg Entry'],['current_price','Current/Exit'],
  ['position_quantity','Qty'],['stop_loss','SL'],['take_profit','TP'],
  ['gross_pnl','Gross PnL'],['net_pnl','Net PnL'],['total_commission','Commission'],
  ['entry_reason','Entry Reason'],['exit_reason','Exit Reason'],['closed_at','Closed At']
];
const SIG_COLS = [
  ['signal_status','Status'],['signal_id','Signal ID'],['symbol','Symbol'],['strategy','Strategy'],
  ['direction','Direction'],['timeframe','TF'],['signal_score','Score'],
  ['regression_direction','Reg Dir'],['regression_slope','Slope'],['rsi','RSI'],
  ['ema_status','EMA'],['macd_status','MACD'],['volume_status','Vol'],['market_structure','Structure'],
  ['expected_entry','Entry'],['expected_stop_loss','SL'],['expected_take_profit','TP'],
  ['expected_net_reward','Net Rew'],['signal_created_time','Created'],['signal_expiry','Expiry']
];
let stratState = {{ strategies: [] }};
const TIMEFRAMES = ['1m','3m','5m','15m','30m','1h','4h','1d'];
const REG_TFS = ['5m','15m','1h'];
let lastIndPayload = null;
let chartObj = null;
let candleSeries = null;
let volumeSeries = null;
let overlaySeries = [];
let activeTf = '15m';
let regChartObj = null;
let regCandleSeries = null;
let regOverlaySeries = [];
let activeRegTf = '15m';
let lastRegPayload = null;
const SCAN_COLS = [
  ['symbol','Symbol'],['current_price','Price'],['change_24h_pct','24h Change'],['quote_volume_24h','24h Volume'],
  ['bid_price','Bid'],['ask_price','Ask'],['spread_pct','Spread %'],['market_trend','Trend'],
  ['rsi','RSI'],['ema_trend','EMA Trend'],['regression_trend','Reg Trend'],['signal_score','Signal Score'],
  ['strategy_status','Strategy'],['tradable','Tradable'],['market_status','Market Status']
];
const FILTER_FIELDS = [
  ['min_quote_volume_24h','24h Quote Volume min'],
  ['min_trading_volume','Trading Volume min'],
  ['max_spread_pct','Maximum Spread %'],
  ['min_volatility_pct','Volatility min %'],
  ['max_volatility_pct','Volatility max %'],
  ['min_atr','ATR min'],
  ['min_order_book_depth_quote','Order Book Depth min'],
  ['min_liquidity_quote','Minimum Liquidity'],
];
const EX_ACTIONS = [
  {{id:'connect', title:'Connect API', detail:'Save encrypted + verify', path:'/api/admin/exchange-api/connect', needsCreds:true}},
  {{id:'verify', title:'Verify Connection', detail:'Signed ping + permissions', path:'/api/admin/exchange-api/verify'}},
  {{id:'test', title:'Test Account Access', detail:'Spot account check', path:'/api/admin/exchange-api/test-account'}},
  {{id:'disconnect', title:'Disconnect API', detail:'Wipe stored credentials', path:'/api/admin/exchange-api/disconnect', warn:true}},
  {{id:'rotate', title:'Rotate Credentials', detail:'Replace key/secret', path:'/api/admin/exchange-api/rotate', needsCreds:true, warn:true}},
];
const metricsEl = document.getElementById('metrics');
const perfEl = document.getElementById('perf-metrics');
const sysEl = document.getElementById('sys-status');
const CONTROLS = [
  {{action:'start_scanner', title:'Start Scanner', detail:'Resume market scanning'}},
  {{action:'stop_scanner', title:'Stop Scanner', detail:'Halt scanner stage'}},
  {{action:'enable_strategies', title:'Enable Strategies', detail:'Master strategy on'}},
  {{action:'disable_strategies', title:'Disable Strategies', detail:'Master strategy off'}},
  {{action:'enable_signal_generation', title:'Enable Signal Generation', detail:'Allow signal engine'}},
  {{action:'disable_signal_generation', title:'Disable Signal Generation', detail:'Mute new signals'}},
  {{action:'enable_paper_trading', title:'Enable Paper Trading', detail:'Sim execution path on'}},
  {{action:'disable_paper_trading', title:'Disable Paper Trading', detail:'Sim execution path off', warn:true}},
  {{action:'enable_auto_execute', title:'Enable Auto Execute', detail:'Allow order placement'}},
  {{action:'disable_auto_execute', title:'Disable Auto Execute', detail:'Block new order placement', warn:true}},
  {{action:'enable_live_strategy', title:'Enable Live Strategy', detail:'Requires LIVE_TRADING unlock', warn:true}},
  {{action:'disable_live_strategy', title:'Disable Live Strategy', detail:'Force paper/sim path'}},
  {{action:'pause_trading', title:'Pause Trading', detail:'Block new entries', warn:true}},
  {{action:'resume_trading', title:'Resume Trading', detail:'Clear pause (not kill switch)'}},
  {{action:'cancel_pending_orders', title:'Cancel Pending Orders', detail:'Cancel open pending entries', warn:true}},
  {{action:'close_simulated_positions', title:'Close Simulated Positions', detail:'Sim/paper only — checks mode', warn:true}},
  {{action:'emergency_kill_switch', title:'Emergency Kill Switch', detail:'Disable entries + safety policy', danger:true}},
  {{action:'clear_kill_switch', title:'Clear Kill Switch', detail:'Re-arm after review'}},
];
const FUTURES_HIDDEN_ACTIONS = new Set([
  'enable_paper_trading',
  'disable_paper_trading',
  'close_simulated_positions',
]);
let active = '/api/admin/dashboard/';
// Polling off by default — live updates come from WebSocket push.
let autoOn = !!(ADMIN_LIVE && ADMIN_LIVE.auto_refresh_default);
let timer = null;
let adminPwd = '';
let csrfToken = '';
let healthTimer = null;
let adminWs = null;
let adminWsRetry = null;
let adminWsManualClose = false;
let lastLiveStatus = null;
function setWsPill(state, text) {{
  const el = document.getElementById('ws-pill');
  if (!el) return;
  el.className = 'pill' + (state === 'ok' ? ' ok' : (state === 'bad' ? ' bad' : ''));
  el.textContent = text;
}}
function adminWsUrl() {{
  if (ADMIN_LIVE && ADMIN_LIVE.ws_public_url) return ADMIN_LIVE.ws_public_url;
  const path = (ADMIN_LIVE && ADMIN_LIVE.ws_path) || '/ws/admin';
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return proto + '//' + location.host + path;
}}
function softRefreshFromWs(msg) {{
  // Light pages: pull latest; heavy chart/regression only on closed-candle.
  const heavy = String(active).includes('/chart-analysis')
    || (String(active).includes('/regression') && !String(active).includes('multi-timeframe'));
  if (heavy) {{
    if (msg && msg.event === 'candle_closed') load(active);
    return;
  }}
  if (String(active).includes('/exchange-api') && exchangeCredInputsBusy()) return;
  if (String(active).includes('/indicators') && indicatorsFormBusy()) return;
  // Trades/positions update from the positions channel — no full HTTP reload.
  if (String(active).includes('/trades') && !String(active).includes('trade-placement')) return;
  load(active);
}}
function applyPositionsLive(msg) {{
  if (!msg) return;
  // Patch Trade Management open-positions table without auto page refresh.
  if (typeof tmState !== 'undefined' && tmState) {{
    tmState.snap = Object.assign({{}}, tmState.snap || {{}}, {{
      ok: true,
      open_positions: msg.open_positions || [],
      pending_orders: msg.pending_orders || (tmState.snap || {{}}).pending_orders || [],
      counts: Object.assign({{}}, (tmState.snap || {{}}).counts || {{}}, msg.counts || {{}}),
      settle_summary: Object.assign({{}}, (tmState.snap || {{}}).settle_summary || {{}}, msg.settle_summary || {{}}),
    }});
    if (String(active).includes('/trades') && !String(active).includes('trade-placement')) {{
      try {{ renderTradesBucket(); }} catch(e) {{}}
    }}
  }}
  const h = document.getElementById('health');
  if (h && msg.active_positions != null) {{
    const parts = (h.textContent || '').split(' · ');
    // Keep mode/eq if present; refresh pos count.
    if (parts.length >= 3) {{
      parts[2] = 'pos ' + msg.active_positions;
      h.textContent = parts.join(' · ');
    }}
  }}
}}
function applyLiveStatus(msg) {{
  lastLiveStatus = msg;
  const h = document.getElementById('health');
  if (h && msg) {{
    const eq = (msg.equity_usdt != null) ? Number(msg.equity_usdt).toFixed(2) : '—';
    const nPos = msg.active_positions != null ? msg.active_positions
      : ((msg.counts || {{}}).open_positions != null ? msg.counts.open_positions : '—');
    h.textContent = (msg.trading_mode || 'mode') + ' · eq ' + eq + ' · pos ' + nPos;
    h.className = 'pill' + (msg.running ? ' ok' : '');
  }}
  // Keep dashboard numbers fresh without a full module reload when already on dash.
  if (String(active).includes('/dashboard') && msg && document.getElementById('m-mode')) {{
    document.getElementById('m-mode').textContent = msg.trading_mode || 'mode';
    if (msg.symbol) document.getElementById('m-symbol').textContent = msg.symbol;
  }}
  if (msg && (msg.open_positions || msg.counts)) applyPositionsLive(msg);
}}
let wsPingTimer = null;
let sessionRefreshTimer = null;
let authGateLock = false;
async function ensureSessionOrLogin() {{
  if (authGateLock) return false;
  try {{
    const me = await fetch('/api/me', {{ credentials: 'include' }}).then(r => r.json()).catch(() => null);
    if (me && me.authenticated) {{
      csrfToken = me.csrf_token || csrfToken;
      return true;
    }}
  }} catch (e) {{}}
  authGateLock = true;
  disconnectAdminWs();
  await showLoginGate({{ totp_enabled: false }});
  authGateLock = false;
  return false;
}}
async function refreshSessionKeepalive() {{
  try {{
    const r = await fetch('/api/session/refresh', {{ method: 'POST', credentials: 'include' }});
    if (r.status === 401) {{
      await ensureSessionOrLogin();
      return;
    }}
    const j = await r.json().catch(() => ({{}}));
    if (j && j.csrf_token) csrfToken = j.csrf_token;
  }} catch (e) {{}}
}}
function connectAdminWs() {{
  if (!ADMIN_LIVE || ADMIN_LIVE.ws_enabled === false) {{
    setWsPill('bad', 'ws off');
    return;
  }}
  try {{
    if (adminWs && (adminWs.readyState === 0 || adminWs.readyState === 1)) return;
    adminWsManualClose = false;
    setWsPill('', 'ws…');
    adminWs = new WebSocket(adminWsUrl());
    adminWs.onopen = () => {{
      // Cookie is sent automatically for same-origin WS; password only as fallback.
      adminWs.send(JSON.stringify({{ type: 'auth', password: adminPwd || '' }}));
      adminWs.send(JSON.stringify({{ type: 'subscribe', channels: ['status', 'positions', 'candle_closed'] }}));
      if (wsPingTimer) clearInterval(wsPingTimer);
      wsPingTimer = setInterval(() => {{
        try {{
          if (adminWs && adminWs.readyState === 1) adminWs.send(JSON.stringify({{ type: 'ping' }}));
        }} catch (e) {{}}
      }}, 20000);
      setWsPill('ok', 'ws live');
    }};
    adminWs.onmessage = (ev) => {{
      let msg = null;
      try {{ msg = JSON.parse(ev.data); }} catch(e) {{ return; }}
      if (!msg || !msg.type) return;
      if (msg.type === 'hello') {{
        setWsPill('ok', 'ws live');
        if (msg.config && msg.config.ws_push_sec) {{
          setWsPill('ok', 'ws live · ' + msg.config.ws_push_sec + 's');
        }}
      }}
      if (msg.type === 'pong') return;
      if (msg.type === 'status') applyLiveStatus(msg);
      if (msg.type === 'positions') applyPositionsLive(msg);
      if (msg.type === 'refresh') softRefreshFromWs(msg);
      if (msg.type === 'error') {{
        setWsPill('bad', 'ws auth');
        ensureSessionOrLogin();
      }}
    }};
    adminWs.onclose = () => {{
      if (wsPingTimer) {{ clearInterval(wsPingTimer); wsPingTimer = null; }}
      if (adminWsManualClose) return;
      setWsPill('bad', 'ws reconnect');
      // Deploy restarts close the socket — reconnect if still logged in.
      if (adminWsRetry) clearTimeout(adminWsRetry);
      adminWsRetry = setTimeout(async () => {{
        const ok = await ensureSessionOrLogin();
        if (ok) connectAdminWs();
      }}, 2500);
    }};
    adminWs.onerror = () => setWsPill('bad', 'ws error');
  }} catch (e) {{
    setWsPill('bad', 'ws fail');
  }}
}}
function disconnectAdminWs() {{
  adminWsManualClose = true;
  if (adminWsRetry) clearTimeout(adminWsRetry);
  adminWsRetry = null;
  if (wsPingTimer) {{ clearInterval(wsPingTimer); wsPingTimer = null; }}
  try {{ if (adminWs) adminWs.close(); }} catch(e) {{}}
  adminWs = null;
  setWsPill('', 'ws…');
}}

function fmtMoney(v, signed=false) {{
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  const sign = signed && n > 0 ? '+' : '';
  return sign + n.toLocaleString(undefined, {{minimumFractionDigits:2, maximumFractionDigits:2}}) + ' USDT';
}}
function fmtNum(v) {{
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return String(Math.trunc(n));
}}
function fmtPct(v) {{
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return n.toLocaleString(undefined, {{minimumFractionDigits:2, maximumFractionDigits:2}}) + '%';
}}
function toneClass(v, {{pct=false}}={{}}) {{
  const n = Number(v);
  if (!Number.isFinite(n) || n === 0) return '';
  if (pct) return n > 0 ? ' bad' : ''; // drawdown positive is bad; win rate positive ok
  return n > 0 ? ' ok' : ' bad';
}}
function cardHtml(m, raw) {{
  let value;
  if (m.raw) value = (raw === null || raw === undefined || raw === '') ? '—' : String(raw);
  else if (m.pct) value = fmtPct(raw);
  else if (m.money) value = fmtMoney(raw, !!m.signed);
  else value = fmtNum(raw);
  let tone = '';
  if (m.money) tone = toneClass(raw);
  if (m.key === 'win_rate_pct') tone = Number(raw) > 0 ? ' ok' : '';
  if (m.key === 'maximum_drawdown') tone = Number(raw) > 0 ? ' bad' : ' ok';
  return `<article class="metric${{m.accent ? ' accent' : ''}}"><div class="label">${{m.label}}</div><div class="value${{tone}}">${{value}}</div><div class="hint">${{m.hint}}</div></article>`;
}}
function renderOverview(j) {{
  const liveBal = (j.balance_source === 'binance_live') || ((j.account_overview || {{}}).balance_source === 'binance_live');
  metricsEl.innerHTML = METRICS.map(m => {{
    const raw = j[m.key] ?? (j.account_overview || {{}})[m.key + (m.money ? '_usdt' : '')] ?? (j.account_overview || {{}})[m.key];
    const card = {{ ...m }};
    if (liveBal) {{
      if (m.key === 'current_simulated_equity') {{
        card.label = 'Binance Equity (est.)';
        card.hint = 'USDT + base×price (live read)';
      }} else if (m.key === 'available_balance') {{
        card.label = 'Binance Available';
        card.hint = 'Live free USDT';
      }} else if (m.key === 'locked_balance') {{
        card.label = 'Binance Locked';
        card.hint = 'Live locked USDT';
      }} else if (m.key === 'initial_capital') {{
        card.hint = 'Sim starting capital (reference)';
      }}
    }}
    return cardHtml(card, raw);
  }}).join('');
  perfEl.innerHTML = PERF.map(m => {{
    let raw = j[m.key];
    if (raw === undefined && j.performance) {{
      raw = j.performance[m.key]
        ?? j.performance[m.key + '_usdt']
        ?? j.performance[m.key + '_pct']
        ?? j.performance.profit_factor_display;
    }}
    if (m.key === 'profit_factor_display') raw = j.profit_factor_display ?? (j.performance || {{}}).profit_factor_display;
    if (m.key === 'maximum_drawdown') raw = j.maximum_drawdown ?? (j.performance || {{}}).maximum_drawdown_pct;
    if (m.key === 'win_rate_pct') raw = j.win_rate_pct ?? (j.performance || {{}}).win_rate_pct;
    return cardHtml(m, raw);
  }}).join('');
  document.getElementById('m-mode').textContent = j.trading_mode || '—';
  document.getElementById('m-symbol').textContent = j.symbol || '—';
  document.getElementById('m-cycle').textContent = 'cycle ' + (j.cycle ?? '—');
  const api = j.api_ok;
  const apiEl = document.getElementById('m-api');
  apiEl.textContent = api === true ? 'api ok' : (api === false ? 'api down' : 'api —');
  apiEl.className = 'pill ' + (api ? 'ok' : 'bad');
  let balPill = document.getElementById('m-balance-source');
  if (!balPill) {{
    balPill = document.createElement('span');
    balPill.id = 'm-balance-source';
    document.getElementById('m-api').parentElement.appendChild(balPill);
  }}
  balPill.className = 'pill ' + (liveBal ? 'ok' : '');
  balPill.textContent = liveBal ? 'balance: Binance live' : 'balance: simulation';
  const mp = j.multi_pair || {{}};
  let mpPill = document.getElementById('m-multipair');
  if (!mpPill) {{
    mpPill = document.createElement('span');
    mpPill.id = 'm-multipair';
    document.getElementById('m-api').parentElement.appendChild(mpPill);
  }}
  mpPill.className = 'pill ' + (mp.enabled ? 'ok' : '');
  mpPill.textContent = mp.enabled
    ? `multi ${{mp.active_symbol || j.symbol || '—'}} (${{mp.reason || 'route'}})`
    : 'multi off';
  const liveErr = (j.live_binance && j.live_binance.error) || (j.account_overview || {{}}).live_binance_error;
  const scoreBit = (j.signal_score != null) ? ` · score ${{j.signal_score}}` : '';
  document.getElementById('dash-sub').textContent = liveBal
    ? `Price ${{j.price ?? '—'}} · Signal ${{(j.signal || '—')}}${{scoreBit}} · Binance live balances · Orders ${{j.live_orders_allowed ? 'UNLOCKED' : 'gated'}}`
    : `Price ${{j.price ?? '—'}} · Signal ${{(j.signal || '—')}}${{scoreBit}} · Sim balances · Orders ${{j.live_orders_allowed ? 'UNLOCKED' : 'gated'}}${{liveErr ? ' · live bal err' : ''}}`;
  const services = (j.system_status && j.system_status.services) || j.system_status_services || [];
  sysEl.innerHTML = services.map(s => {{
    const state = s.state || 'unknown';
    const when = s.updated_at ? new Date(Number(s.updated_at) * 1000).toLocaleString() : '';
    return `<div class="status-row"><div><div class="name">${{s.label || s.id}}</div><div class="detail" title="${{(s.detail || '') + (when ? ' · ' + when : '')}}">${{s.detail || ''}}${{when ? ' · ' + when : ''}}</div></div><span class="badge ${{state}}">${{state}}</span></div>`;
  }}).join('') || '<div class="sub">No system status yet.</div>';
}}
async function refreshHealth() {{
  try {{
    const r = await fetch('/api/health');
    const j = await r.json();
    const eq = j.equity_usdt ?? (j.account_overview || {{}}).current_simulated_equity_usdt;
    health.textContent = `modules=${{j.admin_modules}} live=${{j.live_orders_allowed}} api=${{j.api_ok}} equity=${{eq}}`;
    health.className = 'pill ' + (j.ok && j.live_orders_allowed === false ? 'ok' : 'bad');
  }} catch (e) {{ health.textContent = 'health error'; health.className = 'pill bad'; }}
}}
function showView(which) {{
  viewDash.style.display = which === 'dash' ? 'block' : 'none';
  viewCtrl.style.display = which === 'ctrl' ? 'block' : 'none';
  viewEx.style.display = which === 'ex' ? 'block' : 'none';
  viewScan.style.display = which === 'scan' ? 'block' : 'none';
  viewChart.style.display = which === 'chart' ? 'block' : 'none';
  viewInd.style.display = which === 'ind' ? 'block' : 'none';
  viewReg.style.display = which === 'reg' ? 'block' : 'none';
  viewMtf.style.display = which === 'mtf' ? 'block' : 'none';
  viewStrat.style.display = which === 'strat' ? 'block' : 'none';
  viewSig.style.display = which === 'sig' ? 'block' : 'none';
  viewTrades.style.display = which === 'trades' ? 'block' : 'none';
  viewPerf.style.display = which === 'perf' ? 'block' : 'none';
  viewJson.style.display = which === 'json' ? 'block' : 'none';
  if (which === 'chart') requestAnimationFrame(() => resizeChart());
  if (which === 'reg') requestAnimationFrame(() => resizeRegChart());
}}
function renderPerformancePage(j) {{
  showView('perf');
  const liveBal = (j.balance_source === 'binance_live') || ((j.account_overview || {{}}).balance_source === 'binance_live');
  document.getElementById('perf-page-meta').innerHTML =
    `<span class="pill">${{j.trading_mode || '—'}}</span>` +
    `<span class="pill">${{j.symbol || '—'}}</span>` +
    `<span class="pill">cycle ${{j.cycle ?? '—'}}</span>` +
    `<span class="pill ${{liveBal ? 'ok' : ''}}">${{liveBal ? 'Binance live' : 'sim/session'}}</span>` +
    `<span class="pill ${{j.ok ? 'ok' : 'bad'}}">${{j.ok ? 'ok' : 'error'}}</span>`;
  document.getElementById('perf-page-sub').textContent = j.note
    || `Price ${{j.price ?? '—'}} · ${{j.currency || 'USDT'}} · ${{liveBal ? 'live wallet truth' : 'session book'}}`;
  document.getElementById('perf-page-account').innerHTML = PERF_ACCOUNT.map(m => {{
    let raw = j[m.key];
    if (raw === undefined && m.key === 'equity_usdt') raw = (j.account_overview || {{}}).current_simulated_equity_usdt;
    if (raw === undefined && m.key === 'available_balance') raw = (j.account_overview || {{}}).available_balance_usdt;
    if (raw === undefined && m.key === 'initial_capital') raw = (j.account_overview || {{}}).initial_capital_usdt;
    if (raw === undefined && m.key === 'active_positions') raw = (j.account_overview || {{}}).active_positions;
    return cardHtml(m, raw);
  }}).join('');
  document.getElementById('perf-page-metrics').innerHTML = PERF.map(m => {{
    let raw = j[m.key];
    if (raw === undefined && j.performance) {{
      raw = j.performance[m.key]
        ?? j.performance[m.key + '_usdt']
        ?? j.performance[m.key + '_pct']
        ?? j.performance.profit_factor_display;
    }}
    if (m.key === 'profit_factor_display') raw = j.profit_factor_display ?? (j.performance || {{}}).profit_factor_display;
    if (m.key === 'maximum_drawdown') raw = j.maximum_drawdown ?? (j.performance || {{}}).maximum_drawdown_pct;
    if (m.key === 'win_rate_pct') raw = j.win_rate_pct ?? (j.performance || {{}}).win_rate_pct;
    return cardHtml(m, raw);
  }}).join('');
  document.getElementById('perf-page-stats').innerHTML = PERF_STATS.map(m => {{
    let raw = j[m.key];
    if (raw === undefined && j.performance) {{
      raw = j.performance[m.key] ?? j.performance[m.key + '_pct'] ?? j.performance.profit_factor_display;
    }}
    return cardHtml(m, raw);
  }}).join('');
  document.getElementById('perf-page-out').textContent = JSON.stringify(j, null, 2);
}}
function priceFormatFromSeries(rows) {{
  const vals = (rows || []).map(r => Number(r.close ?? r.value)).filter(Number.isFinite);
  const mx = vals.length ? Math.max(...vals.map(Math.abs)) : 1;
  if (mx >= 1000) return {{ type: 'price', precision: 2, minMove: 0.01 }};
  if (mx >= 1) return {{ type: 'price', precision: 4, minMove: 0.0001 }};
  if (mx >= 0.01) return {{ type: 'price', precision: 6, minMove: 0.000001 }};
  return {{ type: 'price', precision: 8, minMove: 0.00000001 }};
}}
function resizeChart() {{
  const el = document.getElementById('chart-box');
  if (!chartObj || !el) return;
  const w = Math.max(el.clientWidth || el.offsetWidth || 0, 320);
  chartObj.applyOptions({{ width: w, height: 520 }});
}}
function resizeRegChart() {{
  const el = document.getElementById('reg-chart-box');
  if (!regChartObj || !el) return;
  const w = Math.max(el.clientWidth || el.offsetWidth || 0, 320);
  const h = Math.max(el.clientHeight || el.offsetHeight || 0, 420);
  regChartObj.applyOptions({{ width: w, height: h }});
}}
function humanizeKey(k) {{
  return String(k || '').replace(/_/g, ' ').replace(/\\b\\w/g, c => c.toUpperCase());
}}
function fmtGenericVal(v) {{
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? 'yes' : 'no';
  if (typeof v === 'number') {{
    if (!Number.isFinite(v)) return '—';
    if (Math.abs(v) >= 1000 || Number.isInteger(v)) return String(v);
    return v.toLocaleString(undefined, {{ maximumFractionDigits: 6 }});
  }}
  if (typeof v === 'string') {{
    if (/^\\d{{10,13}}(\\.\\d+)?$/.test(v)) {{
      const n = Number(v);
      const ms = n > 1e12 ? n : n * 1000;
      const d = new Date(ms);
      if (!Number.isNaN(d.getTime())) return d.toLocaleString();
    }}
    return v.length > 160 ? v.slice(0, 157) + '…' : v;
  }}
  return JSON.stringify(v);
}}
function renderGenericModule(j, path) {{
  showView('json');
  const brand = j.section || j.module || 'admin_module';
  document.getElementById('gen-brand').textContent = String(brand).replace(/_/g, ' ');
  title.textContent = j.title || j.module || 'Module';
  pathEl.textContent = path || '';
  document.getElementById('gen-note').textContent = j.note || j.hard_rule || j.rule || '';
  const meta = document.getElementById('gen-meta');
  const pills = [];
  if (j.ok === true) pills.push('<span class="pill ok">ok</span>');
  if (j.ok === false) pills.push('<span class="pill bad">error</span>');
  if (j.spot_only) pills.push('<span class="pill">spot only</span>');
  if (j.live_orders_allowed === false) pills.push('<span class="pill ok">live gated</span>');
  if (j.live_orders_allowed === true) pills.push('<span class="pill bad">live ON</span>');
  if (j.completion_pct != null) pills.push(`<span class="pill">completion ${{j.completion_pct}}%</span>`);
  if (j.priority_count != null) pills.push(`<span class="pill">${{j.priority_count}} priorities</span>`);
  if (j.criterion_count != null) pills.push(`<span class="pill">${{j.criterion_count}} criteria</span>`);
  if (j.phase_count != null) pills.push(`<span class="pill">${{j.phase_count}} phases</span>`);
  meta.innerHTML = pills.join('') || '<span class="pill">module</span>';

  const skip = new Set(['ok','module','title','section','note','hard_rule','rule','path']);
  const metricsEl = document.getElementById('gen-metrics');
  const rowsEl = document.getElementById('gen-rows');
  const listsEl = document.getElementById('gen-lists');
  const metricCards = [];
  const detailRows = [];
  const listBlocks = [];

  Object.keys(j || {{}}).forEach(k => {{
    if (skip.has(k)) return;
    const v = j[k];
    if (v === null || v === undefined) return;
    if (typeof v === 'number' || typeof v === 'boolean' || (typeof v === 'string' && v.length < 80)) {{
      metricCards.push(`<article class="metric"><div class="label">${{humanizeKey(k)}}</div><div class="value">${{fmtGenericVal(v)}}</div><div class="hint">${{typeof v}}</div></article>`);
      return;
    }}
    if (Array.isArray(v)) {{
      if (!v.length) {{
        detailRows.push([humanizeKey(k), 'empty']);
        return;
      }}
      if (v.every(x => typeof x !== 'object' || x === null)) {{
        listBlocks.push(`<div class="gen-list"><h2>${{humanizeKey(k)}}</h2><ul>${{v.map(x => `<li>${{fmtGenericVal(x)}}</li>`).join('')}}</ul></div>`);
        return;
      }}
      // array of objects → compact table from union of keys
      const cols = [];
      v.slice(0, 40).forEach(row => {{
        if (row && typeof row === 'object') Object.keys(row).forEach(ck => {{ if (!cols.includes(ck)) cols.push(ck); }});
      }});
      const useCols = cols.slice(0, 6);
      const head = useCols.map(c => `<th>${{humanizeKey(c)}}</th>`).join('');
      const body = v.slice(0, 40).map(row => {{
        const cells = useCols.map(c => `<td>${{fmtGenericVal(row ? row[c] : null)}}</td>`).join('');
        return `<tr>${{cells}}</tr>`;
      }}).join('');
      listBlocks.push(`<div class="gen-list"><h2>${{humanizeKey(k)}} <span class="pill">${{v.length}}</span></h2><div class="sig-table-wrap"><table class="sig-table"><thead><tr>${{head}}</tr></thead><tbody>${{body}}</tbody></table></div></div>`);
      return;
    }}
    if (typeof v === 'object') {{
      Object.keys(v).slice(0, 24).forEach(sk => {{
        const sv = v[sk];
        if (sv !== null && typeof sv === 'object') {{
          detailRows.push([humanizeKey(k) + ' · ' + humanizeKey(sk), Array.isArray(sv) ? `${{sv.length}} items` : 'object']);
        }} else {{
          detailRows.push([humanizeKey(k) + ' · ' + humanizeKey(sk), fmtGenericVal(sv)]);
        }}
      }});
      return;
    }}
    detailRows.push([humanizeKey(k), fmtGenericVal(v)]);
  }});

  metricsEl.innerHTML = metricCards.slice(0, 12).join('') || '<div class="sub">No summary metrics for this module.</div>';
  rowsEl.innerHTML = detailRows.slice(0, 40).map(([label, val]) =>
    `<div class="status-row"><div><div class="name">${{label}}</div><div class="detail">${{val}}</div></div><span class="badge info">field</span></div>`
  ).join('') || '<div class="sub">No detail fields.</div>';
  listsEl.innerHTML = listBlocks.join('');
  out.textContent = JSON.stringify(j, null, 2);
}}
function fmtSigCell(v) {{
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'number') return Number.isFinite(v) ? (Math.abs(v) >= 100 ? v.toFixed(2) : v.toFixed(4)) : '—';
  const s = String(v);
  return s.length > 18 ? s.slice(0, 16) + '…' : s;
}}
function renderSignalMgmt(j) {{
  const signals = j.signals || [];
  sigState.signals = signals;
  document.getElementById('sig-meta').innerHTML =
    `<span class="pill">${{signals.length}} shown</span>` +
    `<span class="pill ok">§15</span>` +
    `<span class="pill">immutable after exec</span>`;
  document.getElementById('sig-head').innerHTML = SIG_COLS.map(c => `<th>${{c[1]}}</th>`).join('');
  const body = document.getElementById('sig-body');
  if (!signals.length) {{
    body.innerHTML = `<tr><td colspan="${{SIG_COLS.length}}">No managed signals yet — waiting for pipeline cycles.</td></tr>`;
  }} else {{
    body.innerHTML = signals.map((s, i) => {{
      const cells = SIG_COLS.map(c => `<td>${{fmtSigCell(s[c[0]])}}</td>`).join('');
      const active = sigState.selected && sigState.selected === s.signal_id ? 'active' : '';
      return `<tr data-sid="${{s.signal_id || ''}}" class="${{active}}">${{cells}}</tr>`;
    }}).join('');
  }}
}}
async function selectSignal(sid) {{
  if (!sid) return;
  sigState.selected = sid;
  document.querySelectorAll('#sig-body tr').forEach(tr => {{
    tr.classList.toggle('active', tr.dataset.sid === sid);
  }});
  const headers = {{ 'X-Admin-Password': adminPwd }};
  const [dec, rec, aud] = await Promise.all([
    fetch(`/api/admin/signal-management/signals/${{encodeURIComponent(sid)}}/decision`, {{ headers }}).then(r => r.json()),
    fetch(`/api/admin/signal-management/signals/${{encodeURIComponent(sid)}}`, {{ headers }}).then(r => r.json()),
    fetch(`/api/admin/signal-management/audit?signal_id=${{encodeURIComponent(sid)}}&limit=20`, {{ headers }}).then(r => r.json()),
  ]);
  document.getElementById('sig-decision-summary').textContent = dec.summary || '—';
  document.getElementById('sig-decision-out').textContent = JSON.stringify(dec.why || dec, null, 2);
  document.getElementById('sig-record-out').textContent = JSON.stringify({{
    signal: rec.signal,
    audit: aud.entries || [],
    immutable: !!(rec.signal || {{}}).immutable,
  }}, null, 2);
  const locked = !!(rec.signal || {{}}).immutable || (rec.signal || {{}}).signal_status === 'Paper Executed';
  document.getElementById('sig-cancel').disabled = locked;
  document.getElementById('sig-expire').disabled = locked;
  document.getElementById('sig-annotate').disabled = false;
}}
async function loadSignalMgmt() {{
  const status = document.getElementById('sig-status-filter').value;
  const qs = status ? `?status=${{encodeURIComponent(status)}}&limit=100` : '?limit=100';
  const r = await fetch('/api/admin/signal-management/signals' + qs, {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
  const j = await r.json();
  renderSignalMgmt(j);
  if (sigState.selected) await selectSignal(sigState.selected);
}}
async function sigChange(action) {{
  if (!sigState.selected) return;
  const note = prompt(`Audit note required for ${{action}}:`) || '';
  if (!note.trim()) {{ alert('Note required — changes must be logged.'); return; }}
  const r = await fetch(`/api/admin/signal-management/signals/${{encodeURIComponent(sigState.selected)}}/change`, {{
    method: 'POST',
    headers: {{ 'X-Admin-Password': adminPwd, 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ action, note, actor: 'admin' }}),
  }});
  const j = await r.json();
  if (!j.ok) alert((j.reason || 'change_blocked') + (j.hard_rule ? '\\n' + j.hard_rule : ''));
  await loadSignalMgmt();
  if (sigState.selected) await selectSignal(sigState.selected);
}}
function renderTradesBucket() {{
  const snap = tmState.snap || {{}};
  const rows = snap[tmState.bucket] || [];
  const counts = snap.counts || {{}};
  const settle = snap.settle_summary || counts;
  document.getElementById('tm-meta').innerHTML =
    `<span class="pill ok">§16</span>` +
    `<span class="pill">open ${{counts.open_positions||0}}</span>` +
    `<span class="pill">pending ${{counts.pending_orders||0}}</span>` +
    `<span class="pill">TP ${{counts.tp_hits||0}}</span>` +
    `<span class="pill">SL ${{counts.sl_hits||0}}</span>` +
    `<span class="pill">done ${{counts.completed_trades||0}}</span>`;
  const metrics = document.getElementById('tm-settle-metrics');
  if (metrics) {{
    const card = (label, value, hint) =>
      `<div class="metric"><div class="label">${{label}}</div><div class="value">${{value}}</div><div class="hint">${{hint||''}}</div></div>`;
    metrics.innerHTML =
      card('TP Hits', settle.tp_hits ?? counts.tp_hits ?? 0, 'Take-profit settles') +
      card('SL Hits', settle.sl_hits ?? counts.sl_hits ?? 0, 'Stop-loss settles') +
      card('Partial TP', settle.partial_tp_hits ?? counts.partial_tp_hits ?? 0, 'Partial take-profit') +
      card('Total Settled', settle.total_settled ?? counts.total_settled ?? counts.completed_trades ?? 0, 'All closed trades') +
      card('TP PnL', (Number(settle.tp_pnl_usdt ?? counts.tp_pnl_usdt ?? 0)).toFixed(4) + ' USDT', 'Net from TP hits') +
      card('SL PnL', (Number(settle.sl_pnl_usdt ?? counts.sl_pnl_usdt ?? 0)).toFixed(4) + ' USDT', 'Net from SL hits');
  }}
  document.getElementById('tm-head').innerHTML = TM_COLS.map(c => `<th>${{c[1]}}</th>`).join('');
  const body = document.getElementById('tm-body');
  if (!rows.length) {{
    body.innerHTML = `<tr><td colspan="${{TM_COLS.length}}">No ${{tmState.bucket.replace(/_/g,' ')}}.</td></tr>`;
    return;
  }}
  body.innerHTML = rows.map(r => {{
    const id = r.trade_id || r.order_id || '';
    const cells = TM_COLS.map(c => {{
      const key = c[0] === 'trade_id' ? (r.trade_id || r.order_id) : r[c[0]];
      return `<td>${{fmtSigCell(key)}}</td>`;
    }}).join('');
    const active = tmState.selected === id ? 'active' : '';
    return `<tr data-tid="${{id}}" class="${{active}}">${{cells}}</tr>`;
  }}).join('');
}}
async function loadTrades() {{
  const r = await fetch('/api/admin/trades/', {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
  tmState.snap = await r.json();
  document.querySelectorAll('#tm-tabs button').forEach(b => b.classList.toggle('active', b.dataset.bucket === tmState.bucket));
  renderTradesBucket();
  document.getElementById('tm-cancel').disabled = tmState.bucket !== 'pending_orders' || !tmState.selected;
}}
async function selectTrade(tid) {{
  tmState.selected = tid;
  document.querySelectorAll('#tm-body tr').forEach(tr => tr.classList.toggle('active', tr.dataset.tid === tid));
  document.getElementById('tm-cancel').disabled = tmState.bucket !== 'pending_orders' || !tid;
  if (!tid) return;
  const r = await fetch(`/api/admin/trades/details/${{tid.split('/').map(encodeURIComponent).join('/')}}`, {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
  const j = await r.json();
  document.getElementById('tm-detail-summary').textContent = (j.bucket || '') + ' · ' + tid;
  document.getElementById('tm-detail-out').textContent = JSON.stringify(j.trade || j, null, 2);
}}
async function tmAction(action, extra = {{}}) {{
  const mutating = ['cancel_pending_entry','pause_new_entries','request_simulated_exit'].includes(action);
  let note = 'read';
  if (mutating) {{
    note = prompt(`Audit note required for ${{action}}:`) || '';
    if (!note.trim()) {{ alert('Note required — admin actions must produce audit records.'); return; }}
  }}
  const body = {{
    action, note, actor: 'admin',
    order_id: tmState.bucket === 'pending_orders' ? tmState.selected : null,
    trade_id: tmState.selected,
    ...extra,
  }};
  const r = await fetch('/api/admin/trades/action', {{
    method: 'POST',
    headers: {{ 'X-Admin-Password': adminPwd, 'Content-Type': 'application/json' }},
    body: JSON.stringify(body),
  }});
  const j = await r.json();
  // Prefer compact action result (omit bulky catalogs in the pane)
  const compact = {{
    ok: j.ok, action: j.action, reason: j.reason, error: j.error,
    chart_path: j.chart_path, signal_id: j.signal_id, format: j.format,
    filename: j.filename, count: j.count, content: j.content,
    canceled_ids: j.canceled_ids, trade: j.trade, snapshot: j.snapshot,
    audit: j.audit, state: j.state, effects: j.effects,
  }};
  document.getElementById('tm-action-out').textContent = JSON.stringify(compact, null, 2);
  if (!j.ok) alert(j.reason || j.error || 'action_failed');
  if (action === 'view_chart' && j.chart_path) {{
    // Jump to chart module
    const btn = document.querySelector('nav button[data-id="chart_analysis"]');
    if (btn) btn.click();
    return;
  }}
  if (action === 'export_trade_history' && j.content) {{
    const blob = new Blob([j.content], {{ type: j.format === 'csv' ? 'text/csv' : 'application/json' }});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = j.filename || 'trade_history.json';
    a.click();
  }}
  await loadTrades();
}}
function renderStrategies(j, evaluation) {{
  const strategies = j.strategies || (j.catalog && j.catalog.strategies) || [];
  stratState.strategies = strategies.map(s => JSON.parse(JSON.stringify(s)));
  const dedupe = j.dedupe || (j.catalog && j.catalog.dedupe) || {{}};
  const winner = (evaluation && evaluation.winner) || (j.status_evaluation && j.status_evaluation.winner);
  const evalMap = {{}};
  ((evaluation && evaluation.evaluations) || (j.status_evaluation && j.status_evaluation.evaluations) || []).forEach(e => {{ evalMap[e.strategy_id] = e; }});
  document.getElementById('strat-meta').innerHTML =
    `<span class="pill">${{strategies.length}} strategies</span>` +
    `<span class="pill ok">${{strategies.filter(s=>s.enabled).length}} enabled</span>` +
    `<span class="pill">${{winner && winner.strategy_id ? ('winner '+winner.strategy_id.replace('strategy_','').slice(0,12)) : 'no winner'}}</span>`;
  document.getElementById('strat-dedupe').textContent = dedupe.note || 'Single-winner dedupe: only one BUY strategy per market event.';
  document.getElementById('strat-cards').innerHTML = strategies.map((s, idx) => {{
    const ev = evalMap[s.id] || {{}};
    const rr = s.risk_reward || {{}};
    const tf = s.timeframes || {{}};
    const ip = s.indicator_parameters || {{}};
    const hist = s.historical_performance || {{}};
    const paper = s.paper_trading_stats || {{}};
    const exit = s.exit_conditions || {{}};
    const conds = (s.entry_conditions || []).join(' · ');
    const paramKeys = Object.keys(ip).slice(0, 6);
    return `<div class="strat-card ${{s.enabled?'':'disabled'}}" data-idx="${{idx}}">
      <div class="head">
        <div>
          <div class="name">${{s.label || s.id}}</div>
          <div class="conds">${{conds}}</div>
        </div>
        <label class="toggle"><input type="checkbox" class="st-en" ${{s.enabled?'checked':''}}/> Enabled</label>
      </div>
      <div class="row">
        <div><label>Min signal score</label><input class="st-min" type="number" min="75" max="100" value="${{s.min_signal_score ?? 75}}"/></div>
        <div><label>Min R:R</label><input class="st-minrr" type="number" step="0.1" value="${{rr.min_rr ?? 1.5}}"/></div>
        <div><label>Stop loss %</label><input class="st-sl" type="number" step="0.1" value="${{rr.stop_loss_pct ?? 1}}"/></div>
        <div><label>Take profit %</label><input class="st-tp" type="number" step="0.1" value="${{rr.take_profit_pct ?? 1.5}}"/></div>
        <div><label>Direction TF</label><input class="st-tf-d" value="${{tf.direction || '1h'}}"/></div>
        <div><label>Entry TF</label><input class="st-tf-e" value="${{tf.entry || '15m'}}"/></div>
      </div>
      <div class="row" style="margin-top:.45rem">
        ${{paramKeys.map(k => `<div><label>${{k}}</label><input class="st-ip" data-k="${{k}}" value="${{ip[k]}}"/></div>`).join('')}}
      </div>
      <div class="row" style="margin-top:.45rem">
        <div><label class="toggle"><input type="checkbox" class="st-ex-tp" ${{exit.take_profit!==false?'checked':''}}/> TP exit</label></div>
        <div><label class="toggle"><input type="checkbox" class="st-ex-sl" ${{exit.stop_loss!==false?'checked':''}}/> SL exit</label></div>
      </div>
      <div class="stats">
        <div class="stat"><div class="k">Paper signals</div><div class="v">${{paper.signals||0}}</div></div>
        <div class="stat"><div class="k">Paper PnL</div><div class="v">${{Number(paper.realized_pnl_usdt||0).toFixed(2)}}</div></div>
        <div class="stat"><div class="k">Hist win%</div><div class="v">${{((hist.win_rate||0)*100).toFixed(0)}}% (${{hist.trades||0}})</div></div>
      </div>
      <div class="conds" style="margin-top:.5rem">Live: ${{ev.valid===true?'VALID':(ev.valid===false?'invalid':'—')}} · hint ${{ev.score_hint ?? '—'}} · ${{ev.passed_count!=null?(ev.passed_count+'/'+ev.total_conditions):''}}</div>
    </div>`;
  }}).join('');
  document.getElementById('strat-out').textContent = JSON.stringify({{evaluation: evaluation || j.status_evaluation, dedupe}}, null, 2);
}}
async function loadStrategies() {{
  const r = await fetch('/api/admin/strategy/', {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
  const j = await r.json();
  renderStrategies(j, j.status_evaluation);
  return j;
}}
async function evalStrategies() {{
  const r = await fetch('/api/admin/strategy/evaluate', {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
  const j = await r.json();
  renderStrategies({{ strategies: (j.catalog||{{}}).strategies || stratState.strategies, dedupe: (j.catalog||{{}}).dedupe }}, j.evaluation);
}}
async function saveStrategies() {{
  const cards = [...document.querySelectorAll('#strat-cards .strat-card')];
  const strategies = {{}};
  cards.forEach((card, i) => {{
    const base = stratState.strategies[i];
    if (!base) return;
    const ip = {{ ...(base.indicator_parameters||{{}}) }};
    card.querySelectorAll('.st-ip').forEach(inp => {{
      const k = inp.dataset.k;
      const raw = inp.value;
      ip[k] = raw === '' || isNaN(Number(raw)) ? raw : Number(raw);
    }});
    strategies[base.id] = {{
      enabled: card.querySelector('.st-en').checked,
      min_signal_score: Number(card.querySelector('.st-min').value),
      timeframes: {{
        ...(base.timeframes||{{}}),
        direction: card.querySelector('.st-tf-d').value,
        entry: card.querySelector('.st-tf-e').value,
      }},
      risk_reward: {{
        ...(base.risk_reward||{{}}),
        min_rr: Number(card.querySelector('.st-minrr').value),
        stop_loss_pct: Number(card.querySelector('.st-sl').value),
        take_profit_pct: Number(card.querySelector('.st-tp').value),
      }},
      exit_conditions: {{
        ...(base.exit_conditions||{{}}),
        take_profit: card.querySelector('.st-ex-tp').checked,
        stop_loss: card.querySelector('.st-ex-sl').checked,
      }},
      indicator_parameters: ip,
      entry_conditions: base.entry_conditions,
    }};
  }});
  const r = await fetch('/api/admin/strategy/catalog', {{
    method: 'PUT',
    headers: {{ 'X-Admin-Password': adminPwd, 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ strategies }}),
  }});
  const j = await r.json();
  renderStrategies({{ strategies: (j.catalog||{{}}).strategies, dedupe: (j.catalog||{{}}).dedupe }});
  document.getElementById('strat-out').textContent = JSON.stringify(j, null, 2);
}}
document.getElementById('strat-load').onclick = () => loadStrategies();
document.getElementById('strat-eval').onclick = () => evalStrategies();
document.getElementById('strat-save').onclick = () => saveStrategies();
function biasClass(b) {{
  if (!b) return '';
  if (b === 'bullish' || (b.bias === 'bullish')) return 'ok';
  if (b === 'bearish' || (b.bias === 'bearish')) return 'bad';
  return '';
}}
function biasText(b) {{
  if (!b) return '—';
  if (typeof b === 'string') return b;
  return `${{b.bias || '—'}} / ${{b.strength || '—'}}`;
}}
function renderMtf(j) {{
  const a = j.analysis || j;
  const frames = a.timeframes || {{}};
  const conf = a.confluence || {{}};
  const sync = a.sync || {{}};
  const order = ['1h','15m','5m','1m'];
  const purposes = {{'1h':'Main market direction','15m':'Main entry / position analysis','5m':'Short-term timing','1m':'Optional execution timing'}};
  document.getElementById('mtf-meta').innerHTML =
    `<span class="pill">${{j.symbol || '—'}}</span>` +
    `<span class="pill ${{a.ready?'ok':'bad'}}">${{a.ready?'synced':'not ready'}}</span>` +
    `<span class="pill">sync ${{sync.sync_ts_ms || '—'}}</span>` +
    `<span class="pill ${{conf.buy_candidate?'ok':''}}">BUY ${{conf.buy_candidate?'candidate':'no'}}</span>` +
    `<span class="pill ${{conf.veto?'bad':''}}">${{conf.veto?('veto '+ (conf.veto_reason||'')):'no veto'}}</span>`;
  document.getElementById('mtf-frames').innerHTML = order.map(tf => {{
    const f = frames[tf] || {{}};
    const b = f.bias || {{}};
    return `<div class="mtf-card"><div class="tf">${{tf}}</div><div class="purpose">${{purposes[tf]||f.purpose||''}}</div>` +
      `<div class="bias ${{biasClass(b)}}">${{biasText(b)}}</div>` +
      `<div class="sub" style="margin:0.45rem 0 0">candles ${{f.candle_count||0}} · ${{f.ready?'ready':'—'}}</div></div>`;
  }}).join('');
  const ex = conf.example_path || {{}};
  document.getElementById('mtf-metrics').innerHTML = [
    ['Confluence score', conf.score ?? '—'],
    ['Hits', `${{conf.confluence_count ?? 0}} / min ${{conf.min_buy_confluence ?? 4}}`],
    ['Score scale', conf.score_scale ?? 1],
    ['Action', conf.action_candidate || 'hold'],
  ].map(([k,v]) => `<div class="reg-metric"><div class="k">${{k}}</div><div class="v">${{v}}</div></div>`).join('');
  document.getElementById('mtf-example').textContent =
    `Example path: 1h=${{ex['1h']||'—'}} · 15m=${{ex['15m']||'—'}} · 5m=${{ex['5m']||'—'}} · RSI=${{ex.rsi||'—'}} · EMA=${{ex.ema||'—'}} · Reg=${{ex.regression||'—'}} · Vol=${{ex.volume||'—'}}`;
  const cfg = j.config || a.config || {{}};
  if (cfg.min_buy_confluence != null) document.getElementById('mtf-min-conf').value = cfg.min_buy_confluence;
  if (cfg.htf_conflict_score_scale != null) document.getElementById('mtf-scale').value = cfg.htf_conflict_score_scale;
  if (cfg.htf_strong_bearish_blocks_buy != null) document.getElementById('mtf-block-bear').checked = !!cfg.htf_strong_bearish_blocks_buy;
  if (cfg.execution_optional != null) document.getElementById('mtf-1m-opt').checked = !!cfg.execution_optional;
  document.getElementById('mtf-out').textContent = JSON.stringify({{
    section: a.section, sync, confluence: conf, features: a.features,
    checks: conf.checks, direction: a.direction, confirmation: a.confirmation, entry: a.entry,
  }}, null, 2);
}}
async function loadMtf() {{
  const symbol = document.getElementById('mtf-symbol').value.trim() || 'BTC/USDT';
  const r = await fetch(`/api/admin/multi-timeframe/?symbol=${{encodeURIComponent(symbol)}}`, {{
    headers: {{ 'X-Admin-Password': adminPwd }},
  }});
  const j = await r.json();
  if (!j.ok) {{ document.getElementById('mtf-out').textContent = JSON.stringify(j, null, 2); return; }}
  renderMtf(j);
}}
async function saveMtfSettings() {{
  const body = {{
    min_buy_confluence: Number(document.getElementById('mtf-min-conf').value),
    htf_conflict_score_scale: Number(document.getElementById('mtf-scale').value),
    htf_strong_bearish_blocks_buy: document.getElementById('mtf-block-bear').checked,
    execution_optional: document.getElementById('mtf-1m-opt').checked,
  }};
  const r = await fetch('/api/admin/multi-timeframe/settings', {{
    method: 'POST',
    headers: {{ 'X-Admin-Password': adminPwd, 'Content-Type': 'application/json' }},
    body: JSON.stringify(body),
  }});
  const j = await r.json();
  document.getElementById('mtf-out').textContent = JSON.stringify(j, null, 2);
  if (j.ok) await loadMtf();
}}
document.getElementById('mtf-load').onclick = () => loadMtf();
document.getElementById('mtf-save').onclick = () => saveMtfSettings();
function fmtIndVal(v) {{
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  const n = Number(v);
  return Math.abs(n) >= 100 ? n.toFixed(2) : n.toFixed(4);
}}
function shortIndLabel(key) {{
  const map = {{
    ema_fast:'EMA fast', ema_slow:'EMA slow', ema_50:'EMA 50', ema_200:'EMA 200',
    rsi_period:'RSI period', rsi_buy_below:'Buy below', rsi_sell_above:'Sell above',
    macd_fast:'MACD fast', macd_slow:'MACD slow', macd_signal:'Signal',
    bb_period:'BB period', bb_std:'BB std', atr_period:'ATR period',
    adx_period:'ADX period', adx_trend_threshold:'Trend thresh',
    volume_ma:'Vol MA', volume_breakout_ratio:'Breakout x', volume_unusual_ratio:'Unusual x',
    stoch_rsi_period:'Period', stoch_rsi_k:'%K', stoch_rsi_d:'%D',
    supertrend_atr_mult:'ATR mult', sr_lookback:'Lookback',
  }};
  return map[key] || key;
}}
function bindIndicatorCardUi(root) {{
  (root || document).querySelectorAll('.ind-card[data-id]').forEach(card => {{
    const box = card.querySelector('[data-ind-enabled]');
    if (!box) return;
    const sync = () => {{
      const on = box.checked;
      card.classList.toggle('is-off', !on);
      const hint = card.querySelector('[data-ind-hint]');
      if (hint) hint.hidden = on;
    }};
    box.addEventListener('change', sync);
    sync();
  }});
}}
function renderIndicators(j) {{
  lastIndPayload = j;
  const cards = j.indicators || (j.management || {{}}).indicators || [];
  const meta = document.getElementById('ind-meta');
  meta.innerHTML =
    `<span class="pill">${{j.symbol || '—'}}</span>` +
    `<span class="pill">${{j.interval || '—'}}</span>` +
    `<span class="pill">${{(j.config||{{}}).source || 'close'}}</span>` +
    `<span class="pill ${{(j.computed||{{}}).ready ? 'ok' : 'bad'}}">${{(j.computed||{{}}).ready ? 'auto-calc live' : 'not ready'}}</span>` +
    `<span class="pill">signals ${{(j.active_signals||[]).length}}</span>`;
  if (j.config && j.config.source) document.getElementById('ind-source').value = j.config.source;
  if (j.interval) document.getElementById('ind-tf').value = j.interval;
  const grid = document.getElementById('ind-grid');
  grid.innerHTML = cards.map(c => {{
    const params = c.params || {{}};
    const paramKeys = (c.catalog && c.catalog.param_keys) || Object.keys(params);
    const vals = c.current_values || {{}};
    const valTxt = Object.keys(vals).map(k => `${{k}}=${{fmtIndVal(vals[k])}}`).join(' · ') || 'no value';
    const sig = c.signal_conditions || {{}};
    const buyRule = (sig.buy && (sig.buy.rule || JSON.stringify(sig.buy))) || '—';
    const sellRule = (sig.sell && (sig.sell.rule || JSON.stringify(sig.sell))) || '—';
    const family = (c.catalog && c.catalog.family) || c.family || '';
    const optional = !!(c.catalog && (c.catalog.optional || c.catalog.required === false));
    const enabled = c.enabled !== false;
    const pageTf = document.getElementById('ind-tf').value || '15m';
    // Toolbar analysis TF is source of truth in the UI (Save syncs all cards).
    const cardTf = pageTf || c.timeframe || '15m';
    const paramInputs = paramKeys.map(pk =>
      `<div><label title="${{pk}}">${{shortIndLabel(pk)}}</label><input data-ind="${{c.id}}" data-param="${{pk}}" type="number" step="any" value="${{params[pk] ?? ''}}"/></div>`
    ).join('');
    return `<div class="ind-card ${{enabled ? '' : 'is-off'}}" data-id="${{c.id}}">
      <div class="head">
        <div class="name">${{c.name || c.id}}${{optional ? '<span class="badge">optional</span>' : ''}}</div>
        <label class="toggle"><input type="checkbox" data-ind-enabled="${{c.id}}" ${{enabled ? 'checked' : ''}}/> enabled</label>
      </div>
      <div class="vals">${{valTxt}}</div>
      <div class="rules">buy: ${{buyRule}} · sell: ${{sellRule}}</div>
      <div class="hint" data-ind-hint ${{enabled ? 'hidden' : ''}}>Off for signals — settings stay editable; check enabled + Save to activate.</div>
      <div class="row">
        <div><label>Timeframe</label>
          <select data-ind-tf="${{c.id}}">
            ${{['5m','15m','1h','4h'].map(t => `<option value="${{t}}" ${{cardTf===t?'selected':''}}>${{t}}</option>`).join('')}}
          </select>
        </div>
        <div><label>Source</label>
          <select data-ind-src="${{c.id}}">
            ${{['close','open','hl2','hlc3','ohlc4'].map(s => `<option value="${{s}}" ${{(c.source||'close')===s?'selected':''}}>${{s}}</option>`).join('')}}
          </select>
        </div>
      </div>
      <div class="row">
        <div><label>Weight</label><input data-ind-weight="${{c.id}}" type="number" min="0" max="10" step="0.1" value="${{c.weight ?? 1}}"/></div>
        <div><label>Family</label><input value="${{family}}" disabled title="Read-only catalog family"/></div>
      </div>
      ${{paramInputs ? `<div class="row params">${{paramInputs}}</div>` : ''}}
    </div>`;
  }}).join('') || '<div class="sub">No indicators.</div>';
  bindIndicatorCardUi(grid);
  document.getElementById('ind-out').textContent = JSON.stringify({{
    section: j.section,
    features: j.features,
    active_signals: j.active_signals,
    config: j.config,
  }}, null, 2);
}}
async function loadIndicatorHistory() {{
  const sym = document.getElementById('ind-symbol').value || 'BTC/USDT';
  const tf = document.getElementById('ind-tf').value || '15m';
  const r = await fetch(`/api/admin/indicators/history?symbol=${{encodeURIComponent(sym)}}&interval=${{encodeURIComponent(tf)}}&limit=40`, {{
    headers: {{ 'X-Admin-Password': adminPwd }}
  }});
  const j = await r.json();
  const tb = document.querySelector('#ind-hist-table tbody');
  const rows = j.signals || [];
  tb.innerHTML = rows.slice().reverse().map(s => {{
    const t = s.candle_close_ts ? new Date(Number(s.candle_close_ts)*1000).toLocaleString() : '—';
    return `<tr><td>${{t}}</td><td>${{s.indicator_id||''}}</td><td>${{s.kind||''}}</td><td>${{s.code||''}}</td><td>${{s.weight??''}}</td><td>${{s.detail||''}}</td></tr>`;
  }}).join('') || '<tr><td colspan="6">No historical signals yet.</td></tr>';
}}
async function loadIndicatorCompare() {{
  const sym = document.getElementById('ind-symbol').value || 'BTC/USDT';
  const tf = document.getElementById('ind-tf').value || '15m';
  const r = await fetch(`/api/admin/indicators/compare?symbol=${{encodeURIComponent(sym)}}&interval=${{encodeURIComponent(tf)}}`, {{
    headers: {{ 'X-Admin-Password': adminPwd }}
  }});
  const j = await r.json();
  const tb = document.querySelector('#ind-compare-table tbody');
  const rows = j.comparison || [];
  tb.innerHTML = rows.map(c =>
    `<tr><td>${{c.name||c.indicator_id}}</td><td>${{c.total_signals}}</td><td>${{c.buy_signals}}</td><td>${{c.sell_signals}}</td><td>${{c.context_signals}}</td><td>${{Number(c.weighted_score).toFixed(2)}}</td><td>${{c.last_code||'—'}}</td></tr>`
  ).join('') || '<tr><td colspan="7">No comparison data.</td></tr>';
  return j;
}}
let indFormDirty = false;
let indLoadToken = 0;
function markIndDirty() {{
  indFormDirty = true;
  indLoadToken += 1; // invalidate any in-flight auto reload
  const meta = document.getElementById('ind-meta');
  if (meta && !meta.querySelector('[data-ind-unsaved]')) {{
    meta.insertAdjacentHTML('beforeend', '<span class="pill bad" data-ind-unsaved>unsaved — auto-refresh paused</span>');
  }}
}}
function clearIndDirty() {{
  indFormDirty = false;
  document.querySelectorAll('[data-ind-unsaved]').forEach(el => el.remove());
}}
function indicatorsFormBusy() {{
  if (indFormDirty) return true;
  const ae = document.activeElement;
  if (!ae) return false;
  return !!(ae.closest && ae.closest('#view-indicators .ind-card, #view-indicators .top'));
}}
function bindIndDirtyListeners(root) {{
  if (!root || root.dataset.indDirtyBound === '1') return;
  root.dataset.indDirtyBound = '1';
  root.addEventListener('input', markIndDirty, true);
  root.addEventListener('change', markIndDirty, true);
  root.addEventListener('focusin', markIndDirty, true);
}}
async function loadIndicators({{ force = false }} = {{}}) {{
  if (!force && indicatorsFormBusy()) return;
  const token = ++indLoadToken;
  const sym = document.getElementById('ind-symbol').value || 'BTC/USDT';
  const tf = document.getElementById('ind-tf').value || '15m';
  const r = await fetch(`/api/admin/indicators/?symbol=${{encodeURIComponent(sym)}}&interval=${{encodeURIComponent(tf)}}`, {{
    headers: {{ 'X-Admin-Password': adminPwd }}
  }});
  const j = await r.json();
  // Drop late responses if the user started editing while this request was in flight.
  if (!force && (token !== indLoadToken || indicatorsFormBusy())) return;
  if (!j.ok) {{ showView('json'); out.textContent = JSON.stringify(j, null, 2); return; }}
  showView('ind');
  renderIndicators(j);
  clearIndDirty();
  bindIndDirtyListeners(document.getElementById('ind-grid'));
  bindIndDirtyListeners(document.querySelector('#view-indicators .top'));
  await loadIndicatorHistory();
  await loadIndicatorCompare();
}}
async function saveIndicators() {{
  const source = document.getElementById('ind-source').value;
  const active_timeframe = document.getElementById('ind-tf').value;
  const indicators = {{}};
  document.querySelectorAll('.ind-card[data-id]').forEach(card => {{
    const id = card.dataset.id;
    const enabled = card.querySelector(`[data-ind-enabled="${{id}}"]`)?.checked !== false;
    const timeframe = card.querySelector(`[data-ind-tf="${{id}}"]`)?.value || active_timeframe;
    const src = card.querySelector(`[data-ind-src="${{id}}"]`)?.value || source;
    const weight = Number(card.querySelector(`[data-ind-weight="${{id}}"]`)?.value || 1);
    const params = {{}};
    card.querySelectorAll(`[data-ind="${{id}}"][data-param]`).forEach(inp => {{
      const v = inp.value;
      params[inp.dataset.param] = v.includes('.') ? Number(v) : Number(v);
    }});
    indicators[id] = {{ enabled, timeframe, source: src, weight, params }};
  }});
  const body = {{ source, active_timeframe, indicators }};
  // Flatten common params for compute_indicators
  const flat = indicators;
  if (flat.ema?.params) {{ body.ema_fast = flat.ema.params.ema_fast; body.ema_slow = flat.ema.params.ema_slow; }}
  if (flat.rsi?.params) {{
    body.rsi_period = flat.rsi.params.rsi_period;
    body.rsi_buy_below = flat.rsi.params.rsi_buy_below;
    body.rsi_sell_above = flat.rsi.params.rsi_sell_above;
  }}
  if (flat.macd?.params) {{
    body.macd_fast = flat.macd.params.macd_fast;
    body.macd_slow = flat.macd.params.macd_slow;
    body.macd_signal = flat.macd.params.macd_signal;
  }}
  if (flat.bollinger?.params) {{ body.bb_period = flat.bollinger.params.bb_period; body.bb_std = flat.bollinger.params.bb_std; }}
  if (flat.atr?.params) body.atr_period = flat.atr.params.atr_period;
  if (flat.volume?.params) {{
    body.volume_ma = flat.volume.params.volume_ma;
    body.volume_breakout_ratio = flat.volume.params.volume_breakout_ratio;
    body.volume_unusual_ratio = flat.volume.params.volume_unusual_ratio;
  }}
  if (flat.adx?.params) {{
    body.adx_period = flat.adx.params.adx_period;
    body.adx_trend_threshold = flat.adx.params.adx_trend_threshold;
  }}
  if (flat.stoch_rsi?.params) {{
    body.stoch_rsi_period = flat.stoch_rsi.params.stoch_rsi_period;
    body.stoch_rsi_k = flat.stoch_rsi.params.stoch_rsi_k;
    body.stoch_rsi_d = flat.stoch_rsi.params.stoch_rsi_d;
  }}
  if (flat.supertrend?.params) {{
    body.supertrend_atr_mult = flat.supertrend.params.supertrend_atr_mult;
    if (flat.supertrend.params.atr_period != null) body.atr_period = flat.supertrend.params.atr_period;
  }}
  if (flat.support_resistance?.params) body.sr_lookback = flat.support_resistance.params.sr_lookback;
  const r = await fetch('/api/admin/indicators/settings', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json', 'X-Admin-Password': adminPwd }},
    body: JSON.stringify(body),
  }});
  const j = await r.json();
  document.getElementById('ind-out').textContent = JSON.stringify(j, null, 2);
  clearIndDirty();
  await loadIndicators({{ force: true }});
}}
document.getElementById('ind-load').onclick = () => loadIndicators({{ force: true }});
document.getElementById('ind-save').onclick = () => saveIndicators();
document.getElementById('ind-symbol').addEventListener('input', () => {{
  document.getElementById('ind-symbol').dataset.userSet = '1';
  markIndDirty();
}});
document.getElementById('ind-tf').addEventListener('change', markIndDirty);
document.getElementById('ind-source').addEventListener('change', markIndDirty);
document.getElementById('ind-compare').onclick = async () => {{
  const j = await loadIndicatorCompare();
  document.getElementById('ind-out').textContent = JSON.stringify(j, null, 2);
}};
function ensureChart() {{
  const el = document.getElementById('chart-box');
  if (!window.LightweightCharts) {{
    document.getElementById('ch-out').textContent = 'Chart library failed to load. Check /static/lightweight-charts or network CDN.';
    throw new Error('LightweightCharts_missing');
  }}
  if (chartObj) {{ resizeChart(); return chartObj; }}
  const w = Math.max(el.clientWidth || el.offsetWidth || 0, 320);
  chartObj = LightweightCharts.createChart(el, {{
    layout: {{ background: {{ color: '#0b1218' }}, textColor: '#9db0d0' }},
    grid: {{ vertLines: {{ color: '#1c2a38' }}, horzLines: {{ color: '#1c2a38' }} }},
    crosshair: {{ mode: LightweightCharts.CrosshairMode.Normal }},
    rightPriceScale: {{ borderColor: '#243047' }},
    timeScale: {{ borderColor: '#243047', timeVisible: true, secondsVisible: false }},
    width: w,
    height: 520,
  }});
  window.addEventListener('resize', () => resizeChart());
  return chartObj;
}}
function clearOverlays() {{
  overlaySeries.forEach(s => {{ try {{ chartObj.removeSeries(s); }} catch(e){{}} }});
  overlaySeries = [];
}}
function addLine(data, color, title) {{
  if (!data || !data.length) return;
  const s = chartObj.addLineSeries({{ color, lineWidth: 2, title, priceFormat: priceFormatFromSeries(data) }});
  s.setData(data);
  overlaySeries.push(s);
}}
function renderChart(j) {{
  const chart = ensureChart();
  resizeChart();
  clearOverlays();
  if (candleSeries) {{ try {{ chart.removeSeries(candleSeries); }} catch(e){{}} candleSeries = null; }}
  if (volumeSeries) {{ try {{ chart.removeSeries(volumeSeries); }} catch(e){{}} volumeSeries = null; }}
  const type = document.getElementById('ch-type').value || j.chart_type || 'candlestick';
  const pxFmt = priceFormatFromSeries(type === 'line' ? (j.line || []) : (j.candlestick || []));
  if (type === 'line') {{
    candleSeries = chart.addLineSeries({{ color: '#3d8bfd', lineWidth: 2, priceFormat: pxFmt }});
    candleSeries.setData(j.line || []);
  }} else {{
    candleSeries = chart.addCandlestickSeries({{
      upColor: '#2f9e7b', downColor: '#d64545', borderVisible: false,
      wickUpColor: '#2f9e7b', wickDownColor: '#d64545',
      priceFormat: pxFmt,
    }});
    candleSeries.setData(j.candlestick || []);
  }}
  volumeSeries = chart.addHistogramSeries({{ priceFormat: {{ type: 'volume' }}, priceScaleId: '', color: 'rgba(61,139,253,0.4)' }});
  volumeSeries.priceScale().applyOptions({{ scaleMargins: {{ top: 0.8, bottom: 0 }} }});
  volumeSeries.setData(j.volume || []);
  const ind = j.indicators || {{}};
  addLine(ind.ema_9 || ind.ema_fast, '#f0c24b', 'EMA 9');
  addLine(ind.ema_20 || ind.ema_slow, '#c77dff', 'EMA 20');
  addLine(ind.ema_50, '#3d8bfd', 'EMA 50');
  addLine(ind.ema_200, '#d64545', 'EMA 200');
  addLine(ind.bollinger_upper, 'rgba(157,176,208,0.7)', 'BB upper');
  addLine(ind.bollinger_mid, 'rgba(157,176,208,0.45)', 'BB mid');
  addLine(ind.bollinger_lower, 'rgba(157,176,208,0.7)', 'BB lower');
  const reg = (j.regression_channel || {{}}).lines || {{}};
  addLine(reg.channel_upper, '#d64545', 'Upper Channel');
  addLine(reg.regression || reg.middle, '#3d8bfd', 'Middle Trendline');
  addLine(reg.channel_lower, '#2f9e7b', 'Lower Channel');
  const sr = j.support_resistance || {{}};
  const zones = sr.zones || [];
  if (zones.length) {{
    zones.forEach((z) => {{
      candleSeries.createPriceLine({{
        price: z.price, color: z.color || '#2f9e7b', lineWidth: 1, lineStyle: 2,
        axisLabelVisible: true, title: z.title || (z.type || 'Z')
      }});
      if (z.low != null) candleSeries.createPriceLine({{
        price: z.low, color: z.color || '#2f9e7b', lineWidth: 1, lineStyle: 3,
        axisLabelVisible: false, title: ''
      }});
      if (z.high != null) candleSeries.createPriceLine({{
        price: z.high, color: z.color || '#2f9e7b', lineWidth: 1, lineStyle: 3,
        axisLabelVisible: false, title: ''
      }});
    }});
  }} else {{
    (sr.supports || []).forEach((p,i) => {{
      candleSeries.createPriceLine({{ price: p, color: '#2f9e7b', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'S'+ (i+1) }});
    }});
    (sr.resistances || []).forEach((p,i) => {{
      candleSeries.createPriceLine({{ price: p, color: '#d64545', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'R'+ (i+1) }});
    }});
  }}
  (j.price_lines || []).forEach(pl => {{
    candleSeries.createPriceLine({{ price: pl.price, color: pl.color, lineWidth: 2, axisLabelVisible: true, title: pl.title }});
  }});
  const structMarkers = j.structure_markers || [];
  const tradeMarkers = j.trade_markers || [];
  const allMarkers = [...structMarkers, ...tradeMarkers].sort((a,b) => (a.time||0)-(b.time||0));
  if (allMarkers.length) {{
    candleSeries.setMarkers(allMarkers);
  }}
  chart.timeScale().fitContent();
  resizeChart();
  const ms = j.market_structure || sr.market_structure || {{}};
  document.getElementById('ch-meta').innerHTML =
    `<span class="pill">${{j.symbol}}</span><span class="pill">${{j.interval}}</span><span class="pill">closed ${{j.candle_count_closed}}</span>` +
    `<span class="pill">${{ms.trend || sr.structure || '—'}}</span>` +
    `<span class="pill">BOS ${{(ms.bos||[]).length}}</span>` +
    `<span class="pill">CHoCH ${{(ms.choch||[]).length}}</span>` +
    `<span class="pill ${{(j.signal_policy||{{}}).confirmed_from_closed_candles_only?'ok':'warn'}}">signals ${{(j.signal_policy||{{}}).confirmed_from_closed_candles_only?'closed-only':'intrabar'}}</span>`;
  document.getElementById('ch-policy').textContent = (j.signal_policy || {{}}).note || '';
  document.getElementById('ch-out').textContent = JSON.stringify({{
    features: j.features, signal_policy: j.signal_policy, open_position: j.open_position,
    cached: j.cached, forming_candle: j.forming_candle, support_resistance: {{
      supports: sr.supports, resistances: sr.resistances,
      zones: (sr.zones||[]).length, support_zones: (sr.support_zones||[]).length,
      resistance_zones: (sr.resistance_zones||[]).length,
    }},
    market_structure: {{
      trend: ms.trend, bos: (ms.bos||[]).slice(-3), choch: (ms.choch||[]).slice(-3),
      breakouts: ms.breakouts, retests: ms.retests, fake_breakouts: ms.fake_breakouts,
      rules: ms.rules,
    }},
  }}, null, 2);
}}
function renderTfButtons() {{
  document.getElementById('ch-tf').innerHTML = TIMEFRAMES.map(tf =>
    `<button type="button" data-tf="${{tf}}" class="${{tf===activeTf?'active':''}}">${{tf}}</button>`
  ).join('');
}}
async function loadChart() {{
  const box = document.getElementById('chart-box');
  const symbol = document.getElementById('ch-symbol').value.trim() || 'BTC/USDT';
  const chart_type = document.getElementById('ch-type').value;
  const url = `/api/admin/chart-analysis/?symbol=${{encodeURIComponent(symbol)}}&interval=${{activeTf}}&limit=300&chart_type=${{chart_type}}`;
  box.classList.add('loading');
  document.getElementById('ch-out').textContent = 'Loading chart…';
  try {{
    const r = await fetch(url, {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
    const j = await r.json();
    if (!j.ok) {{ document.getElementById('ch-out').textContent = JSON.stringify(j, null, 2); return; }}
    renderChart(j);
  }} catch (err) {{
    document.getElementById('ch-out').textContent = 'Chart load failed: ' + (err && err.message ? err.message : err);
  }} finally {{
    box.classList.remove('loading');
  }}
}}
document.getElementById('ch-tf').addEventListener('click', (e) => {{
  const btn = e.target.closest('button[data-tf]');
  if (!btn) return;
  activeTf = btn.dataset.tf;
  renderTfButtons();
  loadChart();
}});
document.getElementById('ch-load').onclick = () => loadChart();
document.getElementById('ch-type').onchange = () => loadChart();
document.getElementById('ch-symbol').addEventListener('input', () => {{
  document.getElementById('ch-symbol').dataset.userSet = '1';
}});
renderTfButtons();

function ensureRegChart() {{
  const el = document.getElementById('reg-chart-box');
  if (!window.LightweightCharts) {{
    document.getElementById('reg-out').textContent = 'Chart library failed to load.';
    throw new Error('LightweightCharts_missing');
  }}
  if (regChartObj) {{ resizeRegChart(); return regChartObj; }}
  const w = Math.max(el.clientWidth || el.offsetWidth || 0, 320);
  const h0 = Math.max(el.clientHeight || el.offsetHeight || 0, 420);
  regChartObj = LightweightCharts.createChart(el, {{
    layout: {{ background: {{ color: '#0b1218' }}, textColor: '#9db0d0' }},
    grid: {{ vertLines: {{ color: '#1c2a38' }}, horzLines: {{ color: '#1c2a38' }} }},
    crosshair: {{ mode: LightweightCharts.CrosshairMode.Normal }},
    rightPriceScale: {{ borderColor: '#243047' }},
    timeScale: {{ borderColor: '#243047', timeVisible: true, secondsVisible: false }},
    width: w,
    height: h0,
  }});
  window.addEventListener('resize', () => resizeRegChart());
  return regChartObj;
}}
function clearRegOverlays() {{
  regOverlaySeries.forEach(s => {{ try {{ regChartObj.removeSeries(s); }} catch(e){{}} }});
  regOverlaySeries = [];
}}
function fmtNum(v, d) {{
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  return Number(v).toFixed(d);
}}
function renderRegMetrics(p, cfg) {{
  const dist = p.distance_to_regression || {{}};
  const ch = p.regression_channel || p.channel || {{}};
  const ta = p.trend_analysis || {{}};
  const dr = p.drawing_rules || {{}};
  const md = dr.metrics_display || {{}};
  const label = (dr.labels && dr.labels.text) || (p.classification || ta.classification || '—');
  const hist = dr.history || {{}};
  const rows = [
    ['Trend label', label],
    ['Slope norm', fmtNum(md.slope_normalized_bps ?? ta.slope_normalized_bps ?? p.slope_bps_per_bar, 2) + ' bps'],
    ['R² / fit', fmtNum(md.r_squared ?? p.r_squared, 4) + (ta.fit_ok ? ' ✓' : ' ✗')],
    ['Distance', fmtNum(md.distance_bps ?? dist.bps, 1) + ' bps'],
    ['Above baseline', fmtNum(((ta.price_vs_baseline||{{}}).fraction_above)*100, 1) + '%'],
    ['Intercept b₀', fmtNum(p.b0, 4)],
    ['Slope b₁', fmtNum(p.b1, 6)],
    ['±σ channel', fmtNum((cfg||{{}}).upper_deviation ?? ch.upper_deviation, 2) + ' / ' + fmtNum((cfg||{{}}).lower_deviation ?? ch.lower_deviation, 2)],
    ['Breakouts', String((dr.breakout_points || []).length)],
    ['Retests', String((dr.retest_points || []).length)],
    ['Hist signals', String(hist.signal_snapshots || 0)],
    ['No-repaint', (dr.rules && dr.rules.no_repaint_confirmed_signals) ? 'on' : '—'],
  ];
  document.getElementById('reg-metrics').innerHTML = rows.map(([k,v]) =>
    `<div class="reg-metric"><div class="k">${{k}}</div><div class="v">${{v}}</div></div>`
  ).join('');
}}
function fillRegControls(j) {{
  const c = j.admin_controls || j.config || {{}};
  if (c.lookback != null) document.getElementById('reg-lookback').value = c.lookback;
  if (c.source) document.getElementById('reg-source').value = c.source;
  if (c.upper_deviation != null) document.getElementById('reg-upper').value = c.upper_deviation;
  if (c.lower_deviation != null) document.getElementById('reg-lower').value = c.lower_deviation;
  if (c.slope_normalize) document.getElementById('reg-slope-norm').value = c.slope_normalize;
  if (c.min_slope_norm != null) document.getElementById('reg-min-slope').value = c.min_slope_norm;
  if (c.sideways_slope_norm != null) document.getElementById('reg-side-slope').value = c.sideways_slope_norm;
  if (c.min_r_squared != null) document.getElementById('reg-min-r2').value = c.min_r_squared;
  document.getElementById('reg-ch-enabled').checked = c.channel_enabled !== false;
  document.getElementById('reg-show-line').checked = c.show_regression_line !== false;
  document.getElementById('reg-show-ch').checked = c.show_channel !== false;
  document.getElementById('reg-signals').checked = c.signals_enabled !== false;
  document.getElementById('reg-block-bear').checked = c.block_bullish_on_downtrend_regime !== false;
  if (c.active_timeframe) activeRegTf = c.active_timeframe;
}}
function readRegControls() {{
  return {{
    lookback: Number(document.getElementById('reg-lookback').value || 100),
    source: document.getElementById('reg-source').value || 'close',
    upper_deviation: Number(document.getElementById('reg-upper').value || 2),
    lower_deviation: Number(document.getElementById('reg-lower').value || 2),
    channel_enabled: document.getElementById('reg-ch-enabled').checked,
    show_regression_line: document.getElementById('reg-show-line').checked,
    show_channel: document.getElementById('reg-show-ch').checked,
    signals_enabled: document.getElementById('reg-signals').checked,
    active_timeframe: activeRegTf,
    slope_normalize: document.getElementById('reg-slope-norm').value || 'price_bps',
    min_slope_norm: Number(document.getElementById('reg-min-slope').value || 2.0),
    sideways_slope_norm: Number(document.getElementById('reg-side-slope').value || 1.0),
    min_r_squared: Number(document.getElementById('reg-min-r2').value || 0.45),
    block_bullish_on_downtrend_regime: document.getElementById('reg-block-bear').checked,
  }};
}}
async function renderRegressionView(j) {{
  lastRegPayload = j;
  fillRegControls(j);
  renderRegTfButtons();
  const p = j.primary || {{}};
  const box = document.getElementById('reg-chart-box');
  box.classList.add('loading');
  try {{
  const chart = ensureRegChart();
  resizeRegChart();
  clearRegOverlays();
  if (regCandleSeries) {{ try {{ chart.removeSeries(regCandleSeries); }} catch(e){{}} regCandleSeries = null; }}
  const lookback = document.getElementById('reg-lookback').value || 100;
  // Prefer embedded candles from regression payload (avoids second slow chart-analysis call).
  let candles = j.candlestick || (p.candlestick) || [];
  if (!candles.length) {{
    const symbol = document.getElementById('reg-symbol').value.trim() || j.symbol || 'BTC/USDT';
    const cr = await fetch(`/api/admin/chart-analysis/?symbol=${{encodeURIComponent(symbol)}}&interval=${{activeRegTf}}&limit=${{Math.max(120, Number(lookback)+20)}}`, {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
    const cj = await cr.json();
    candles = cj.candlestick || [];
  }}
  const pxFmt = priceFormatFromSeries(candles);
  regCandleSeries = chart.addCandlestickSeries({{
    upColor: '#2f9e7b', downColor: '#d64545', borderVisible: false,
    wickUpColor: '#2f9e7b', wickDownColor: '#d64545',
    priceFormat: pxFmt,
  }});
  regCandleSeries.setData(candles);
  const lines = p.lines || {{}};
  const add = (data, color, title, width) => {{
    if (!data || !data.length) return;
    const s = chart.addLineSeries({{ color, lineWidth: width || 2, title }});
    s.setData(data);
    regOverlaySeries.push(s);
  }};
  // Complete channel: upper / middle / lower (visibility enforced by API lines)
  add(lines.channel_upper, '#d64545', 'Upper Channel', 2);
  add(lines.regression || lines.middle, '#3d8bfd', 'Middle Trendline', 3);
  add(lines.channel_lower, '#2f9e7b', 'Lower Channel', 2);
  // §5.5 non-repainting history markers + live breakout/retest points
  const histMarkers = p.history_markers || j.history_markers || [];
  if (histMarkers.length && regCandleSeries) {{
    regCandleSeries.setMarkers(histMarkers.map(m => ({{
      time: m.time, position: m.position, color: m.color, shape: m.shape, text: m.text
    }})));
  }}
  chart.timeScale().fitContent();
  resizeRegChart();
  renderRegMetrics(p, j.config || j.admin_controls);
  const cls = (p.classification || (p.trend_analysis||{{}}).classification || '—');
  const csMeta = p.channel_signals || j.channel_signals || {{}};
  const dr = p.drawing_rules || j.drawing_rules || {{}};
  const md = dr.metrics_display || {{}};
  const label = (dr.labels && dr.labels.text) || cls;
  const active5 = (csMeta.active_codes || []).join(',') || 'none';
  document.getElementById('reg-meta').innerHTML =
    `<span class="pill">${{j.symbol}}</span><span class="pill">${{activeRegTf}}</span>` +
    `<span class="pill ${{cls==='bullish'?'ok':(cls==='bearish'?'bad':'warn')}}">${{label}}</span>` +
    `<span class="pill">R² ${{fmtNum(md.r_squared ?? p.r_squared, 3)}}</span>` +
    `<span class="pill">slope ${{fmtNum(md.slope_normalized_bps ?? p.slope_bps_per_bar, 2)}} bps</span>` +
    `<span class="pill">dist ${{fmtNum(md.distance_bps, 1)}} bps</span>` +
    `<span class="pill">§5.4 ${{active5}}</span>` +
    `<span class="pill">hist ${{((dr.history||{{}}).signal_snapshots) || 0}}</span>` +
    `<span class="pill">lookback ${{(j.config||{{}}).lookback || lookback}}</span>` +
    `<span class="pill ${{p.ready?'ok':'bad'}}">${{p.ready?'live':'not ready'}}</span>`;
  document.getElementById('reg-formula').textContent =
    (p.formula || 'y_hat = b0 + b1*x') +
    ' · §5.5 rolling window · closed-candle redraw · WebSocket live · confirmed signals never repaint';
  const cs = p.channel_signals || j.channel_signals || {{}};
  document.getElementById('reg-out').textContent = JSON.stringify({{
    section: j.section, sections: j.sections, classification: p.classification,
    primary_only: j.primary_only, candlestick_bars: candles.length,
    drawing_rules: {{
      rules: dr.rules, labels: dr.labels, metrics_display: md,
      breakout_points: dr.breakout_points, retest_points: dr.retest_points,
      history: dr.history, note: dr.note,
    }},
    channel_signals_5_4: {{
      active: cs.active_codes || [],
      buy_candidates: cs.buy_candidates || [],
      exit_candidates: cs.exit_candidates || [],
      breakout_candidates: cs.breakout_candidates || [],
      warnings: cs.warnings || [],
      spot_only: true, never_opens_short: true,
    }},
    history_markers: histMarkers.length,
    admin_controls: j.admin_controls, config: j.config,
  }}, null, 2);
  }} finally {{
    box.classList.remove('loading');
  }}
}}
function renderRegTfButtons() {{
  document.getElementById('reg-tf').innerHTML = REG_TFS.map(tf =>
    `<button type="button" data-rtf="${{tf}}" class="${{tf===activeRegTf?'active':''}}">${{tf}}</button>`
  ).join('');
}}
async function loadRegression() {{
  const symbol = document.getElementById('reg-symbol').value.trim() || 'BTC/USDT';
  const ctrls = readRegControls();
  const qs = new URLSearchParams({{
    symbol,
    interval: activeRegTf,
    lookback: String(ctrls.lookback),
    source: ctrls.source,
    upper_deviation: String(ctrls.upper_deviation),
    lower_deviation: String(ctrls.lower_deviation),
    primary_only: '1',
  }});
  const r = await fetch(`/api/admin/regression/?${{qs}}`, {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
  const j = await r.json();
  if (!j.ok) {{ document.getElementById('reg-out').textContent = JSON.stringify(j, null, 2); return; }}
  // Apply visibility toggles client-side for preview before save
  if (j.primary && j.primary.lines) {{
    if (!ctrls.show_regression_line) {{
      j.primary.lines.regression = [];
      j.primary.lines.middle = [];
    }}
    if (!ctrls.channel_enabled || !ctrls.show_channel) {{
      j.primary.lines.channel_upper = [];
      j.primary.lines.channel_lower = [];
    }}
    j.config = Object.assign({{}}, j.config || {{}}, ctrls);
    j.admin_controls = Object.assign({{}}, j.admin_controls || {{}}, ctrls);
  }}
  await renderRegressionView(j);
}}
async function saveRegressionSettings() {{
  const body = readRegControls();
  const r = await fetch('/api/admin/regression/settings', {{
    method: 'POST',
    headers: {{ 'X-Admin-Password': adminPwd, 'Content-Type': 'application/json' }},
    body: JSON.stringify(body),
  }});
  const j = await r.json();
  if (!j.ok) {{ document.getElementById('reg-out').textContent = JSON.stringify(j, null, 2); return; }}
  await loadRegression();
}}
document.getElementById('reg-tf').addEventListener('click', (e) => {{
  const btn = e.target.closest('button[data-rtf]');
  if (!btn) return;
  activeRegTf = btn.dataset.rtf;
  renderRegTfButtons();
  loadRegression();
}});
document.getElementById('reg-load').onclick = () => loadRegression();
document.getElementById('reg-symbol').addEventListener('input', () => {{
  document.getElementById('reg-symbol').dataset.userSet = '1';
}});
document.getElementById('reg-save').onclick = () => saveRegressionSettings();
renderRegTfButtons();
function fmtScan(v, key) {{
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? 'yes' : 'no';
  if (typeof v === 'number') {{
    if (key.includes('pct') || key === 'spread_pct' || key === 'change_24h_pct') return v.toFixed(3);
    if (key.includes('volume') || key.includes('depth') || key.includes('liquidity')) return v.toLocaleString(undefined,{{maximumFractionDigits:0}});
    if (key.includes('price') || key === 'rsi' || key === 'signal_score') return v.toLocaleString(undefined,{{maximumFractionDigits:4}});
    return String(v);
  }}
  return String(v);
}}
function renderScanner(j) {{
  const rows = j.rows || (j.results || {{}}).rows || [];
  const wl = j.watchlist || (j.config || {{}}).watchlist || [];
  const filters = j.filters || (j.config || {{}}).filters || {{}};
  const cfg = j.config || {{}};
  const mp = j.multi_pair || {{}};
  const cands = (mp.candidates || []).slice(0, 8).map(c => `${{c.symbol}} (${{c.signal_score}})`).join(' · ') || '—';
  document.getElementById('sc-meta').innerHTML =
    `<span class="pill ${{j.scanner_enabled?'ok':'bad'}}">scanner ${{j.scanner_enabled?'on':'off'}}</span>` +
    `<span class="pill ${{(j.multi_pair_enabled ?? cfg.multi_pair_enabled)?'ok':'bad'}}">multi-pair ${{(j.multi_pair_enabled ?? cfg.multi_pair_enabled)?'on':'off'}}</span>` +
    `<span class="pill">universe ${{j.universe_size || rows.length || wl.length}}</span>` +
    `<span class="pill">deep ${{j.deep_scanned ?? '—'}}/${{j.deep_scan_top_n ?? cfg.deep_scan_top_n ?? 40}}</span>` +
    `<span class="pill">tradable ${{rows.filter(r=>r.tradable).length}}</span>` +
    `<span class="pill">signal-ready ${{(mp.signal_watch || []).length}}</span>`;
  document.getElementById('sc-multipair').textContent =
    `Active route: ${{mp.active_symbol || '—'}} · reason: ${{mp.reason || '—'}} · candidates: ${{cands}}`;
  document.getElementById('sc-watch').innerHTML = wl.map(s =>
    `<span class="pill ok">${{s}} <button type="button" data-rm="${{s}}" style="margin-left:.35rem;background:transparent;border:0;color:var(--bad);cursor:pointer">×</button></span>`
  ).join('');
  document.getElementById('sc-filters').innerHTML = FILTER_FIELDS.map(([k,label]) =>
    `<div><label>${{label}}</label><input data-fk="${{k}}" value="${{filters[k] ?? ''}}" /></div>`
  ).join('') + `<div><label>Price Change min |abs| %</label><input data-fk="min_price_change_pct" value="${{filters.min_price_change_pct ?? ''}}" /></div>
    <div><label>Price Change max |abs| %</label><input data-fk="max_price_change_pct" value="${{filters.max_price_change_pct ?? ''}}" /></div>
    <div><label>Market Status = TRADING</label><input data-fk="require_market_status_trading" value="${{filters.require_market_status_trading}}" /></div>
    <div><label>Require Tradable</label><input data-fk="require_tradable" value="${{filters.require_tradable}}" /></div>`;
  document.getElementById('sc-universe-fields').innerHTML =
    `<div><label>Multi-pair enabled</label><input data-uk="multi_pair_enabled" value="${{cfg.multi_pair_enabled ?? true}}" /></div>` +
    `<div><label>Universe sync enabled</label><input data-uk="universe_sync_enabled" value="${{cfg.universe_sync_enabled ?? true}}" /></div>` +
    `<div><label>Max universe pairs (0=ALL)</label><input data-uk="max_universe_pairs" value="${{cfg.max_universe_pairs ?? 0}}" /></div>` +
    `<div><label>Min universe quote vol (0=none)</label><input data-uk="min_universe_quote_volume" value="${{cfg.min_universe_quote_volume ?? 0}}" /></div>` +
    `<div><label>Deep-scan top N</label><input data-uk="deep_scan_top_n" value="${{cfg.deep_scan_top_n ?? 40}}" /></div>` +
    `<div><label>Pin default majors</label><input data-uk="pin_default_watchlist" value="${{cfg.pin_default_watchlist ?? true}}" /></div>` +
    `<div><label>Min scanner score to route</label><input data-uk="min_scanner_score_for_route" value="${{cfg.min_scanner_score_for_route ?? 80}}" /></div>` +
    `<div><label>Max entry 24h change %</label><input data-uk="max_entry_change_24h_pct" value="${{cfg.max_entry_change_24h_pct ?? 12}}" /></div>` +
    `<div><label>Max scan 24h change % (visibility)</label><input data-uk="max_scan_change_24h_pct" value="${{cfg.max_scan_change_24h_pct ?? 28}}" /></div>`;
  document.getElementById('sc-head').innerHTML = '<tr>' + SCAN_COLS.map(c=>`<th>${{c[1]}}</th>`).join('') + '</tr>';
  document.getElementById('sc-body').innerHTML = rows.map(r =>
    `<tr class="${{r.passed_filters===false?'fail':''}}">` + SCAN_COLS.map(([k]) => `<td>${{fmtScan(r[k], k)}}</td>`).join('') + '</tr>'
  ).join('') || '<tr><td colspan="15">No scan results yet — click Scan now</td></tr>';
}}
async function scannerPost(path, body) {{
  const r = await fetch(path, {{
    method:'POST',
    headers:{{'X-Admin-Password': adminPwd, 'Content-Type':'application/json'}},
    body: body ? JSON.stringify(body) : undefined,
  }});
  const j = await r.json();
  document.getElementById('sc-out').textContent = JSON.stringify(j, null, 2);
  return j;
}}
document.getElementById('sc-add').onclick = async () => {{
  const symbol = document.getElementById('sc-symbol').value.trim();
  if (!symbol) return;
  await scannerPost('/api/admin/market-scanner/watchlist/add', {{symbol}});
  document.getElementById('sc-symbol').value = '';
  load('/api/admin/market-scanner/');
}};
document.getElementById('sc-watch').addEventListener('click', async (e) => {{
  const btn = e.target.closest('button[data-rm]');
  if (!btn) return;
  await scannerPost('/api/admin/market-scanner/watchlist/remove', {{symbol: btn.dataset.rm}});
  load('/api/admin/market-scanner/');
}});
document.getElementById('sc-scan').onclick = async () => {{
  document.getElementById('sc-out').textContent = 'Scanning…';
  const j = await scannerPost('/api/admin/market-scanner/scan');
  if (j.rows) renderScanner(j);
  else load('/api/admin/market-scanner/');
}};
document.getElementById('sc-universe').onclick = async () => {{
  document.getElementById('sc-out').textContent = 'Syncing liquid USDT universe…';
  await scannerPost('/api/admin/market-scanner/universe/sync');
  load('/api/admin/market-scanner/');
}};
document.getElementById('sc-save-filters').onclick = async () => {{
  const body = {{}};
  document.querySelectorAll('#sc-filters [data-fk]').forEach(el => {{
    const k = el.dataset.fk;
    let v = el.value.trim();
    if (v === '') return;
    if (v === 'true' || v === 'false') v = (v === 'true');
    else if (!Number.isNaN(Number(v))) v = Number(v);
    body[k] = v;
  }});
  await scannerPost('/api/admin/market-scanner/filters', body);
  load('/api/admin/market-scanner/');
}};
document.getElementById('sc-save-universe').onclick = async () => {{
  const body = {{}};
  document.querySelectorAll('#sc-universe-fields [data-uk]').forEach(el => {{
    const k = el.dataset.uk;
    let v = el.value.trim();
    if (v === '') return;
    if (v === 'true' || v === 'false') v = (v === 'true');
    else if (!Number.isNaN(Number(v))) v = Number(v);
    body[k] = v;
  }});
  await scannerPost('/api/admin/market-scanner/universe', body);
  load('/api/admin/market-scanner/');
}};
function exchangeCredInputsBusy() {{
  const key = document.getElementById('ex-key');
  const secret = document.getElementById('ex-secret');
  const name = document.getElementById('ex-name');
  const active = document.activeElement;
  if (active === key || active === secret || active === name) return true;
  if ((key && key.value.trim()) || (secret && secret.value)) return true;
  return false;
}}
function renderExchange(j, {{ clearCredInputs = false }} = {{}}) {{
  const s = j.settings || j.view || j;
  const rows = [
    ['API Name', s.api_name || j.api_name || '—'],
    ['API Key', s.api_key_hint || j.api_key_hint || (s.api_key_present ? '****' : 'not set')],
    ['API Secret', s.api_secret_present ? '•••••••• (hidden)' : 'not set'],
    ['Connection Status', s.connection_status || j.connection_status || '—'],
    ['Last Successful Connection', s.last_successful_connection ? new Date(Number(s.last_successful_connection)*1000).toLocaleString() : '—'],
    ['Permission Status', s.permission_status || j.permission_status || '—'],
    ['IP Restriction Status', s.ip_restriction_status || j.ip_restriction_status || '—'],
    ['Last API Error', s.last_api_error || j.last_api_error || 'none'],
  ];
  document.getElementById('ex-status').innerHTML = rows.map(([label, val]) =>
    `<div class="status-row"><div><div class="name">${{label}}</div><div class="detail">${{val}}</div></div><span class="badge ${{String(val).includes('connected')||String(val).includes('ok')?'ok':(String(val).includes('error')?'error':'info')}}">status</span></div>`
  ).join('');
  document.getElementById('ex-meta').innerHTML =
    `<span class="pill">withdraw forbidden</span><span class="pill ${{j.live_orders_allowed?'bad':'ok'}}">live ${{j.live_orders_allowed?'ON':'gated'}}</span>`;
  const nameEl = document.getElementById('ex-name');
  const keyEl = document.getElementById('ex-key');
  const secretEl = document.getElementById('ex-secret');
  // Do not overwrite what the user is typing / pasting (auto-refresh used to wipe these).
  if (s.api_name && nameEl && !nameEl.value.trim() && document.activeElement !== nameEl) {{
    nameEl.value = s.api_name;
  }}
  if (keyEl) {{
    keyEl.placeholder = s.api_key_hint ? ('Stored ' + s.api_key_hint + ' — paste to replace') : 'Paste key';
  }}
  if (clearCredInputs) {{
    if (secretEl) secretEl.value = '';
    if (keyEl) keyEl.value = '';
  }}
  document.getElementById('ex-actions').innerHTML = EX_ACTIONS.map(a =>
    `<button type="button" class="ctrl-btn ${{a.warn?'warn':''}}" data-ex="${{a.id}}"><span class="t">${{a.title}}</span><span class="d">${{a.detail}}</span></button>`
  ).join('');
}}
async function postExchange(actionId) {{
  const a = EX_ACTIONS.find(x => x.id === actionId);
  if (!a) return;
  let body = null;
  let method = 'POST';
  if (a.needsCreds) {{
    const api_key = document.getElementById('ex-key').value.trim();
    const api_secret = document.getElementById('ex-secret').value;
    const api_name = document.getElementById('ex-name').value.trim() || 'Binance Spot';
    if (!api_key || !api_secret) {{ alert('API Key and API Secret are required for this action'); return; }}
    body = JSON.stringify({{ api_name, api_key, api_secret }});
  }}
  const headers = {{
    ...(body ? {{ 'Content-Type': 'application/json' }} : {{}}),
  }};
  // Credential write / disconnect are high-risk and require explicit confirm header.
  if (actionId === 'connect' || actionId === 'disconnect' || actionId === 'rotate') {{
    headers['X-Confirm-High-Risk'] = 'CONFIRM';
  }}
  const r = await fetch(a.path, {{ method, headers, body }});
  let j = {{}};
  try {{ j = await r.json(); }} catch {{ j = {{ ok: false, detail: 'invalid_json' }}; }}
  document.getElementById('ex-out').textContent = JSON.stringify(j, null, 2);
  const storedOk = r.ok && j && (j.view?.api_key_present || j.action === 'disconnect_api' || j.ok === true);
  const authBlocked = r.status === 401 || r.status === 403;
  if (authBlocked) {{
    alert(j.detail === 'confirmation_required'
      ? 'High-risk confirmation failed — try Connect again.'
      : ('Request blocked: ' + (j.detail || r.status)));
    return; // keep pasted key/secret
  }}
  if (a.needsCreds && storedOk) {{
    // Clear from DOM only after credentials were accepted/stored.
    renderExchange(j.view ? {{ ...j, settings: j.view }} : j, {{ clearCredInputs: true }});
  }} else if (j.view || j.settings) {{
    renderExchange(j.view ? {{ ...j, settings: j.view }} : j, {{ clearCredInputs: false }});
  }} else if (!a.needsCreds) {{
    load('/api/admin/exchange-api/');
  }}
  if (a.needsCreds && !storedOk) {{
    const err = j.last_api_error || j.error || j.detail || 'connect_failed';
    alert('Could not verify API credentials: ' + err + '\\nKey/secret were kept in the form so you can fix and retry.');
  }}
}}
document.getElementById('ex-actions').addEventListener('click', (e) => {{
  const btn = e.target.closest('button[data-ex]');
  if (!btn) return;
  const id = btn.dataset.ex;
  if (id === 'connect' && !confirm('Save encrypted API credentials and verify connection?')) return;
  if (id === 'disconnect' && !confirm('Disconnect and wipe stored API credentials?')) return;
  if (id === 'rotate' && !confirm('Rotate credentials? Old secret will be replaced.')) return;
  postExchange(id);
}});
function renderControls(j) {{
  const c = (j.controls || {{}});
  const gate = j.live_gate || {{}};
  const mt = String(j.market_type || '').toLowerCase();
  const isFutures = ['futures','usdtm','perp','perpetual','fapi'].includes(mt);
  const liveAllowed = !!gate.live_orders_allowed;
  const flags = [
    ['scanner', c.scanner_enabled],
    ['strategies', c.master_enabled],
    ['signals', c.signal_strategy_enabled],
    ['paper', c.paper_trading_enabled],
    ['auto', c.auto_execute_enabled],
    ['live', c.live_strategy_enabled],
    ['paused', c.trading_paused],
    ['kill', c.kill_switch_active],
    ['policy', c.emergency_policy],
    ['mode', j.execution_mode || '—'],
    ['pending', j.pending_orders_open],
  ];
  document.getElementById('ctrl-flags').innerHTML = flags.map(([k,v]) =>
    `<span class="pill ${{v === true ? 'ok' : (v === false || k==='kill' && v ? 'bad' : '')}}">${{k}}=${{v}}</span>`
  ).join('');
  document.getElementById('ctrl-meta').innerHTML =
    `<span class="pill">bot ${{j.bot_attached ? 'attached' : 'detached'}}</span>` +
    `<span class="pill ${{c.kill_switch_active ? 'bad' : 'ok'}}">kill ${{c.kill_switch_active ? 'ON' : 'off'}}</span>` +
    `<span class="pill ${{liveAllowed ? 'ok' : 'bad'}}">binance live ${{liveAllowed ? 'unlocked' : 'locked'}}</span>`;
  if (c.emergency_policy) document.getElementById('policy').value = c.emergency_policy;

  const toggles = [
    {{
      id: 'scanner',
      title: 'Scanner',
      sub: 'Market pair scan',
      on: !!c.scanner_enabled,
      onAction: 'start_scanner',
      offAction: 'stop_scanner',
    }},
    {{
      id: 'strategies',
      title: 'Strategies',
      sub: 'Master strategy engine',
      on: !!c.master_enabled,
      onAction: 'enable_strategies',
      offAction: 'disable_strategies',
    }},
    {{
      id: 'signals',
      title: 'Signal Generation',
      sub: 'Allow new signal scores',
      on: !!c.signal_strategy_enabled,
      onAction: 'enable_signal_generation',
      offAction: 'disable_signal_generation',
    }},
    {{
      id: 'paper',
      title: 'Paper / Simulation',
      sub: 'Local sim fills (not Binance)',
      on: !!c.paper_trading_enabled,
      onAction: 'enable_paper_trading',
      offAction: 'disable_paper_trading',
    }},
    {{
      id: 'auto',
      title: 'Auto Execute',
      sub: 'Place orders when signal passes',
      on: !!c.auto_execute_enabled && !c.trading_paused,
      onAction: 'enable_auto_execute',
      offAction: 'disable_auto_execute',
    }},
    {{
      id: 'live',
      title: 'Live Binance Orders',
      sub: liveAllowed
        ? 'Env unlocked — real exchange orders'
        : ('Locked: ' + (gate.reason || 'LIVE_TRADING_ENABLED=false')),
      on: !!c.live_strategy_enabled && liveAllowed,
      onAction: 'enable_live_strategy',
      offAction: 'disable_live_strategy',
      locked: !liveAllowed,
    }},
  ];
  const visibleToggles = isFutures ? toggles.filter(t => t.id !== 'paper') : toggles;
  document.getElementById('ctrl-toggles').innerHTML = visibleToggles.map(t => `
    <div class="sw-card ${{t.locked ? 'locked' : ''}}">
      <div>
        <div class="sw-title">${{t.title}}</div>
        <div class="sw-sub">${{t.sub}}</div>
        <div class="sw-state ${{t.on ? 'on' : 'off'}}">${{t.on ? 'ON' : 'OFF'}}${{t.locked ? ' · locked' : ''}}</div>
      </div>
      <label class="switch" title="${{t.locked ? 'Unlock LIVE_TRADING_ENABLED in server env first' : ''}}">
        <input type="checkbox" data-sw="${{t.id}}" data-on="${{t.onAction}}" data-off="${{t.offAction}}" ${{t.on?'checked':''}} ${{t.locked?'disabled':''}}/>
        <span class="slider"></span>
      </label>
    </div>`).join('');

  const visibleControls = isFutures
    ? CONTROLS.filter(b => !['enable_paper_trading','disable_paper_trading','close_simulated_positions'].includes(b.action))
    : CONTROLS;
  document.getElementById('ctrl-grid').innerHTML = visibleControls.map(b =>
    `<button type="button" class="ctrl-btn ${{b.danger ? 'danger' : (b.warn ? 'warn' : '')}}" data-action="${{b.action}}"><span class="t">${{b.title}}</span><span class="d">${{b.detail}}</span></button>`
  ).join('');
}}
async function postControl(action, policy) {{
  const body = {{ action, reason: 'admin_ui' }};
  if (policy) body.policy = policy;
  const r = await fetch('/api/admin/trading-control/', {{
    method: 'POST',
    headers: {{ 'X-Admin-Password': adminPwd, 'Content-Type': 'application/json' }},
    body: JSON.stringify(body),
  }});
  const j = await r.json();
  document.getElementById('ctrl-out').textContent = JSON.stringify(j, null, 2);
  if (j.ok === false && j.error) {{
    alert('Control failed: ' + j.error);
  }}
  if (j.state) renderControls(j.state);
  else if (j.ok) load('/api/admin/trading-control/');
  return j;
}}
document.getElementById('ctrl-toggles').addEventListener('change', async (e) => {{
  const input = e.target.closest('input[data-sw]');
  if (!input || input.disabled) return;
  const wantOn = input.checked;
  const action = wantOn ? input.dataset.on : input.dataset.off;
  if (action === 'enable_live_strategy') {{
    if (!confirm('Enable Live Binance strategy flag? Real orders still need LIVE_TRADING_ENABLED unlock.')) {{
      input.checked = !wantOn;
      return;
    }}
  }}
  if (action === 'disable_paper_trading' && !confirm('Turn OFF paper/simulation trading?')) {{
    input.checked = !wantOn;
    return;
  }}
  const j = await postControl(action);
  if (j && j.ok === false) input.checked = !wantOn;
}});
document.getElementById('ctrl-grid').addEventListener('click', (e) => {{
  const btn = e.target.closest('button[data-action]');
  if (!btn) return;
  const action = btn.dataset.action;
  if (action === 'emergency_kill_switch') {{
    if (!confirm('Activate Emergency Kill Switch? New entries stop immediately. Position handling follows the selected emergency policy (default does NOT liquidate all positions).')) return;
    postControl(action, document.getElementById('policy').value);
    return;
  }}
  if (action === 'close_simulated_positions' && !confirm('Close simulated/paper position if open? Live mode is refused.')) return;
  if (action === 'enable_live_strategy' && !confirm('Enable Live Binance strategy flag? Real orders still need LIVE_TRADING_ENABLED unlock.')) return;
  postControl(action);
}});
document.getElementById('set-policy').onclick = () => postControl('set_emergency_policy', document.getElementById('policy').value);
async function load(path) {{
  active = path;
  pathEl.textContent = path;
  const isDash = path.includes('/dashboard');
  const isCtrl = path.includes('/trading-control');
  const isEx = path.includes('/exchange-api');
  const isScan = path.includes('/market-scanner');
  const isChart = path.includes('/chart-analysis');
  const isInd = path.includes('/indicators');
  const isReg = path.includes('/regression') && !path.includes('multi-timeframe');
  const isMtf = path.includes('/multi-timeframe');
  const isStrat = path.includes('/strategy');
  const isSig = path.includes('/signal-management');
  const isTrades = path.includes('/trades') && !path.includes('trade-placement');
  const isPerf = path.includes('/performance');
  if (isDash) showView('dash');
  else if (isCtrl) showView('ctrl');
  else if (isEx) showView('ex');
  else if (isScan) showView('scan');
  else if (isChart) showView('chart');
  else if (isInd) showView('ind');
  else if (isReg) showView('reg');
  else if (isMtf) showView('mtf');
  else if (isStrat) showView('strat');
  else if (isSig) showView('sig');
  else if (isTrades) showView('trades');
  else if (isPerf) showView('perf');
  else {{
    showView('json');
    title.textContent = 'Loading…';
    pathEl.textContent = path;
    document.getElementById('gen-metrics').innerHTML = '';
    document.getElementById('gen-rows').innerHTML = '<div class="sub">Loading module…</div>';
    document.getElementById('gen-lists').innerHTML = '';
    out.textContent = '';
  }}
  if (isChart) {{
    const st = await fetch('/api/status', {{ headers: {{ 'X-Admin-Password': adminPwd }} }}).then(r=>r.json()).catch(()=>({{}}));
    const sym = ((st.status||{{}}).symbol) || 'BTC/USDT';
    const chSym = document.getElementById('ch-symbol');
    if (!chSym.dataset.userSet || !chSym.value.trim()) chSym.value = sym;
    await loadChart();
    return;
  }}
  if (isInd) {{
    if (indicatorsFormBusy()) return;
    const st = await fetch('/api/status', {{ headers: {{ 'X-Admin-Password': adminPwd }} }}).then(r=>r.json()).catch(()=>({{}}));
    const sym = ((st.status||{{}}).primary_symbol) || ((st.status||{{}}).symbol) || 'BTC/USDT';
    const indSym = document.getElementById('ind-symbol');
    if (!indSym.dataset.userSet && !indSym.value.trim()) indSym.value = sym;
    await loadIndicators();
    return;
  }}
  if (isReg) {{
    const st = await fetch('/api/status', {{ headers: {{ 'X-Admin-Password': adminPwd }} }}).then(r=>r.json()).catch(()=>({{}}));
    const sym = ((st.status||{{}}).symbol) || 'BTC/USDT';
    const regSym = document.getElementById('reg-symbol');
    if (!regSym.dataset.userSet || !regSym.value.trim()) regSym.value = sym;
    const lb = (((st.status||{{}}).analysis||{{}}).regression||{{}}).config;
    if (lb && lb.lookback) document.getElementById('reg-lookback').value = lb.lookback;
    await loadRegression();
    return;
  }}
  if (isMtf) {{
    const st = await fetch('/api/status', {{ headers: {{ 'X-Admin-Password': adminPwd }} }}).then(r=>r.json()).catch(()=>({{}}));
    const sym = ((st.status||{{}}).symbol) || 'BTC/USDT';
    const mtfSym = document.getElementById('mtf-symbol');
    if (!mtfSym.value.trim()) mtfSym.value = sym;
    await loadMtf();
    return;
  }}
  if (isStrat) {{
    await loadStrategies();
    return;
  }}
  if (isSig) {{
    await loadSignalMgmt();
    return;
  }}
  if (isTrades) {{
    await loadTrades();
    return;
  }}
  if (isPerf) {{
    const rPerf = await fetch(path, {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
    const jPerf = await rPerf.json().catch(() => null);
    if (jPerf && jPerf.ok) {{
      renderPerformancePage(jPerf);
      return;
    }}
    renderGenericModule(jPerf || {{ ok:false, title:'Performance', note:'Failed to load performance' }}, path);
    return;
  }}
  const r = await fetch(path, {{ headers: {{ 'X-Admin-Password': adminPwd }} }});
  const text = await r.text();
  let j = null;
  try {{ j = JSON.parse(text); }} catch {{}}
  if (isDash && j && j.ok) {{
    renderOverview(j);
  }} else if (isCtrl && j && j.ok) {{
    renderControls(j);
    document.getElementById('ctrl-out').textContent = JSON.stringify(j, null, 2);
  }} else if (isEx && j && j.ok) {{
    renderExchange(j);
    document.getElementById('ex-out').textContent = JSON.stringify(j, null, 2);
  }} else if (isScan && j && j.ok) {{
    renderScanner(j);
    document.getElementById('sc-out').textContent = JSON.stringify({{watchlist:j.watchlist, scanned_at:j.scanned_at, filters:j.filters}}, null, 2);
  }} else if (!isDash && !isCtrl && !isEx && !isScan && !isChart && !isInd && !isReg && !isMtf && !isStrat && !isSig && !isTrades && !isPerf) {{
    renderGenericModule(j || {{ ok:false, title:'Module', note: text.slice(0, 400) }}, path);
  }} else {{
    // Dedicated view failed to render payload — fall back to structured generic UI.
    renderGenericModule(j || {{ ok:false, title:'Module error', note: text.slice(0, 400) }}, path);
  }}
}}
function schedule() {{
  if (timer) clearInterval(timer);
  if (autoOn) timer = setInterval(() => {{
    // Don't interrupt API key/secret paste or Connect on the exchange form.
    if (String(active).includes('/exchange-api') && exchangeCredInputsBusy()) return;
    // Don't wipe Indicator Management edits mid-type / unsaved.
    if (String(active).includes('/indicators') && indicatorsFormBusy()) return;
    load(active);
  }}, 5000);
}}
document.getElementById('sig-body').addEventListener('click', (e) => {{
  const tr = e.target.closest('tr[data-sid]');
  if (!tr) return;
  selectSignal(tr.dataset.sid);
}});
document.getElementById('sig-refresh').onclick = () => loadSignalMgmt();
document.getElementById('sig-status-filter').onchange = () => loadSignalMgmt();
document.getElementById('sig-cancel').onclick = () => sigChange('cancel');
document.getElementById('sig-expire').onclick = () => sigChange('expire');
document.getElementById('sig-annotate').onclick = () => sigChange('annotate');
document.getElementById('tm-tabs').addEventListener('click', (e) => {{
  const btn = e.target.closest('button[data-bucket]');
  if (!btn) return;
  tmState.bucket = btn.dataset.bucket;
  tmState.selected = null;
  document.querySelectorAll('#tm-tabs button').forEach(b => b.classList.toggle('active', b === btn));
  renderTradesBucket();
  document.getElementById('tm-cancel').disabled = true;
  document.getElementById('tm-detail-summary').textContent = 'Select a row for details.';
  document.getElementById('tm-detail-out').textContent = '—';
}});
document.getElementById('tm-body').addEventListener('click', (e) => {{
  const tr = e.target.closest('tr[data-tid]');
  if (!tr) return;
  selectTrade(tr.dataset.tid);
}});
document.getElementById('tm-cancel').onclick = () => tmAction('cancel_pending_entry');
document.getElementById('tm-pause').onclick = () => tmAction('pause_new_entries');
document.getElementById('tm-exit').onclick = () => {{
  if (!confirm('Request simulated exit for open position? Live mode is refused.')) return;
  tmAction('request_simulated_exit');
}};
document.getElementById('tm-chart').onclick = () => tmAction('view_chart');
document.getElementById('tm-signal').onclick = () => tmAction('view_signal_snapshot');
document.getElementById('tm-export').onclick = () => tmAction('export_trade_history', {{ export_format: 'csv' }});
document.getElementById('nav').addEventListener('click', (e) => {{
  const btn = e.target.closest('button[data-path]');
  if (!btn) return;
  document.querySelectorAll('nav button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  title.textContent = btn.textContent;
  load(btn.dataset.path);
}});
document.getElementById('load').onclick = () => load(active);
document.getElementById('auto').onclick = () => {{
  autoOn = !autoOn;
  document.getElementById('auto').textContent = 'Poll: ' + (autoOn ? 'on' : 'off');
  schedule();
}};
document.getElementById('logout').onclick = () => doLogout();
document.getElementById('login-form').addEventListener('submit', doLogin);

async function showLoginGate(me) {{
  document.body.classList.add('gated');
  document.getElementById('login-gate').hidden = false;
  document.getElementById('app-shell').hidden = true;
  if (timer) clearInterval(timer);
  disconnectAdminWs();
  const totpOn = !!(me && me.totp_enabled);
  document.getElementById('totp-wrap').hidden = !totpOn;
  document.getElementById('login-err').textContent = '';
  document.getElementById('login-password').focus();
}}

async function enterApp(me) {{
  document.body.classList.remove('gated');
  document.getElementById('login-gate').hidden = true;
  document.getElementById('app-shell').hidden = false;
  document.getElementById('auth-role').textContent = 'role: ' + (me.role || 'admin');
  document.getElementById('auto').textContent = 'Poll: ' + (autoOn ? 'on' : 'off');
  csrfToken = me.csrf_token || '';
  refreshHealth();
  // Health REST is fallback only; WebSocket carries live status.
  if (!healthTimer) healthTimer = setInterval(refreshHealth, 30000);
  if (!sessionRefreshTimer) sessionRefreshTimer = setInterval(refreshSessionKeepalive, 5 * 60 * 1000);
  connectAdminWs();
  document.querySelector('nav button')?.classList.add('active');
  await load(active);
  schedule();
}}

async function doLogin(e) {{
  e.preventDefault();
  const err = document.getElementById('login-err');
  err.textContent = '';
  const password = document.getElementById('login-password').value;
  const totp = document.getElementById('login-totp').value.trim();
  const btn = document.getElementById('login-submit');
  btn.disabled = true;
  try {{
    const r = await fetch('/api/login', {{
      method: 'POST',
      credentials: 'include',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ password, totp: totp || null }}),
    }});
    const j = await r.json().catch(() => ({{}}));
    if (!r.ok || !j.ok) {{
      err.textContent = j.detail === 'totp_required_or_invalid'
        ? 'Authenticator code required or invalid'
        : 'Invalid password';
      return;
    }}
    document.getElementById('login-password').value = '';
    document.getElementById('login-totp').value = '';
    await enterApp(j);
  }} catch (ex) {{
    err.textContent = 'Login failed — check connection';
  }} finally {{
    btn.disabled = false;
  }}
}}

async function doLogout() {{
  await fetch('/api/logout', {{ method: 'POST', credentials: 'include' }}).catch(() => null);
  csrfToken = '';
  await showLoginGate({{ totp_enabled: false }});
  // refresh totp flag
  const me = await fetch('/api/me', {{ credentials: 'include' }}).then(r => r.json()).catch(() => ({{}}));
  await showLoginGate(me);
}}

async function boot() {{
  // Always send cookies on admin API calls (session login).
  const _fetch = window.fetch.bind(window);
  window.fetch = async (input, init = {{}}) => {{
    const next = {{ ...init, credentials: init.credentials || 'include' }};
    const headers = new Headers(init.headers || {{}});
    if (csrfToken && !headers.has('X-CSRF-Token')) headers.set('X-CSRF-Token', csrfToken);
    // Prefer session cookie; only send password header if still set (API/tools).
    if (adminPwd && !headers.has('X-Admin-Password')) headers.set('X-Admin-Password', adminPwd);
    next.headers = headers;
    const resp = await _fetch(input, next);
    // Session died (deploy wipe / expiry) → show login once instead of silent 401 noise.
    try {{
      const url = String(input || '');
      if (resp.status === 401 && url.includes('/api/admin/')) {{
        ensureSessionOrLogin();
      }}
    }} catch (e) {{}}
    return resp;
  }};

  const me = await fetch('/api/me', {{ credentials: 'include' }}).then(r => r.json()).catch(() => ({{ authenticated: false }}));
  if (me && me.authenticated) {{
    await enterApp(me);
  }} else {{
    await showLoginGate(me || {{}});
  }}
}}
boot();
</script>
</div>
</body></html>"""
