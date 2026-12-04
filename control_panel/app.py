"""FastAPI control panel for Binance Spot Grid bot."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth
from . import balances
from . import docker_ops
from . import env_file
from . import markets


app = FastAPI(title="Trading Bot Control Panel", docs_url=None, redoc_url=None)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class EnvUpdate(BaseModel):
    PAPER: str | None = None
    SYMBOL: str | None = None
    GRID_LOWER: str | None = None
    GRID_UPPER: str | None = None
    ORDER_SIZE: str | None = None
    MAX_POSITION: str | None = None
    KILL_SWITCH: str | None = None
    PAPER_START_PRICE: str | None = None
    confirm_live: bool = False
    restart: bool = Field(default=True)


class KillSwitchBody(BaseModel):
    enabled: bool
    restart: bool = True


class StartPairBody(BaseModel):
    symbol: str
    GRID_LOWER: str | None = None
    GRID_UPPER: str | None = None
    ORDER_SIZE: str | None = None
    MAX_POSITION: str | None = None
    auto_grid: bool = Field(
        default=True,
        description="If true and grid bounds omitted, set ±10% around last price",
    )


class ApiKeysBody(BaseModel):
    api_key: str
    api_secret: str
    restart: bool = False


class ModeBody(BaseModel):
    paper: bool
    confirm_live: bool = False
    restart: bool = True


def _require_live_allowed(path: Path, *, confirm_live: bool) -> None:
    """Live mode only when keys exist and user explicitly confirms."""
    status = env_file.secrets_status(path)
    if not status["keys_ready"]:
        raise HTTPException(
            status_code=400,
            detail="Save Binance API key + secret before enabling live trading.",
        )
    if not confirm_live:
        raise HTTPException(
            status_code=400,
            detail="confirm_live required — live trading uses real funds (spot only; no withdraw).",
        )


def _attach_live_balances(data: dict[str, Any]) -> None:
    """When live + keys present, attach free spot balances (never secrets)."""
    if (data.get("mode") or "").lower() != "live":
        data["live_balances"] = None
        return
    path = docker_ops.env_path()
    full = env_file.read_env(path)
    key = full.get("BINANCE_API_KEY", "").strip()
    secret = full.get("BINANCE_API_SECRET", "").strip()
    if not key or not secret:
        data["live_balances"] = {"error": "API keys not configured"}
        return
    try:
        raw = balances.fetch_spot_balances(key, secret)
        symbol = str(data.get("symbol") or full.get("SYMBOL") or "BTC/USDT")
        summary = balances.available_for_symbol(raw, symbol)
        data["live_balances"] = summary
    except (ValueError, RuntimeError) as exc:
        data["live_balances"] = {"error": str(exc)}


def _read_status() -> dict[str, Any]:
    path = docker_ops.status_path()
    if not path.exists():
        return {
            "available": False,
            "error": f"status file missing: {path}",
            "container_running": docker_ops.container_running(),
            "is_paper": True,
            "live_balances": None,
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "available": False,
            "error": str(exc),
            "container_running": docker_ops.container_running(),
            "is_paper": True,
            "live_balances": None,
        }
    data["available"] = True
    data["status_path"] = str(path)
    data["container_running"] = docker_ops.container_running()
    data["server_time"] = time.time()
    is_paper = (data.get("mode") or "paper").lower() != "live"
    data["is_paper"] = is_paper
    data["orders_label"] = "Paper orders (simulated)" if is_paper else "Open orders"
    data["equity_label"] = "Paper equity (simulated)" if is_paper else "Equity"
    data["simulation_note"] = (
        "PAPER mode: open orders and equity are local simulations — not real Binance orders or balances."
        if is_paper
        else None
    )
    _attach_live_balances(data)
    return data


@app.get("/", response_class=HTMLResponse)
@app.get("/login", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    # HTML is public; JS gates on /api/me. API routes remain protected.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.post("/api/login")
async def api_login(password: str = Form(...)) -> Response:
    if not auth.password_matches(password):
        raise HTTPException(status_code=401, detail="Invalid password")
    token = auth.create_session()
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        auth.COOKIE_NAME,
        token,
        httponly=True,
        samesite="lax",
        max_age=auth.SESSION_TTL_SEC,
        path="/",
    )
    return resp


@app.post("/api/logout")
async def api_logout(request: Request) -> Response:
    auth.revoke_session(request.cookies.get(auth.COOKIE_NAME))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE_NAME, path="/")
    return resp


@app.get("/api/me")
async def api_me(request: Request) -> dict[str, Any]:
    ok = auth.session_valid(request.cookies.get(auth.COOKIE_NAME))
    return {"authenticated": ok}


@app.get("/api/status")
async def api_status(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    return _read_status()


@app.get("/api/env")
async def api_env_get(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    path = docker_ops.env_path()
    full = env_file.read_env(path)
    values = env_file.read_safe_env(path)
    if "SYMBOL" not in values and full.get("SYMBOL"):
        values["SYMBOL"] = full["SYMBOL"]
    return {
        "path": str(path),
        "values": values,
        "secrets": env_file.secrets_status(path),
    }


@app.get("/api/keys")
async def api_keys_get(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    # Masked status only — never returns raw secrets.
    return env_file.secrets_status(docker_ops.env_path())


@app.post("/api/keys")
async def api_keys_save(
    body: ApiKeysBody,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    path = docker_ops.env_path()
    try:
        env_file.update_env(
            path,
            {
                "BINANCE_API_KEY": body.api_key.strip(),
                "BINANCE_API_SECRET": body.api_secret.strip(),
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    restart_result = None
    if body.restart:
        restart_result = docker_ops.restart_bot()
    return {
        "ok": True,
        "secrets": env_file.secrets_status(path),
        "restart": (
            {
                "ok": restart_result.ok,
                "stdout": restart_result.stdout,
                "stderr": restart_result.stderr,
            }
            if restart_result
            else None
        ),
    }


@app.delete("/api/keys")
async def api_keys_clear(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    path = docker_ops.env_path()
    # Force paper when clearing keys
    env_file.update_env(path, {"PAPER": "true"})
    secrets = env_file.clear_api_keys(path)
    restart_result = docker_ops.restart_bot()
    return {
        "ok": True,
        "secrets": secrets,
        "values": env_file.read_safe_env(path),
        "restart": {
            "ok": restart_result.ok,
            "stdout": restart_result.stdout,
            "stderr": restart_result.stderr,
        },
    }


@app.post("/api/mode")
async def api_mode(
    body: ModeBody,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    path = docker_ops.env_path()
    if not body.paper:
        _require_live_allowed(path, confirm_live=body.confirm_live)
    values = env_file.update_env(path, {"PAPER": "true" if body.paper else "false"})
    restart_result = None
    if body.restart:
        restart_result = docker_ops.restart_bot()
    return {
        "ok": True,
        "values": values,
        "secrets": env_file.secrets_status(path),
        "restart": (
            {
                "ok": restart_result.ok,
                "stdout": restart_result.stdout,
                "stderr": restart_result.stderr,
            }
            if restart_result
            else None
        ),
        "container_running": docker_ops.container_running(),
        "warning": None
        if body.paper
        else "LIVE mode — real spot funds at risk. Ensure API key has no withdraw permission.",
    }


@app.get("/api/markets")
async def api_markets(
    q: str = "",
    quote: str = "",
    limit: int = 80,
    refresh: bool = False,
    trading_only: bool = False,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    try:
        pairs = markets.list_spot_pairs(force=refresh, trading_only=trading_only)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"Binance markets unavailable: {exc}") from exc

    query = q.strip().upper().replace("-", "/").replace("_", "/")
    quote_f = quote.strip().upper()
    filtered: list[dict[str, Any]] = []
    for p in pairs:
        if quote_f and p["quote"] != quote_f:
            continue
        if query:
            hay = f"{p['symbol']} {p['binance']} {p['base']} {p['quote']}"
            if query.replace("/", "") not in hay.replace("/", ""):
                continue
        filtered.append(p)
        if len(filtered) >= max(1, min(limit, 200)):
            break
    return {"count": len(filtered), "total": len(pairs), "pairs": filtered}


@app.get("/api/ticker")
async def api_ticker(
    symbol: str,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    try:
        sym = markets.normalize_ccxt_symbol(symbol)
        price = markets.fetch_last_price(sym)
        lower, upper = markets.suggest_grid(price)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "symbol": sym,
        "price": price,
        "suggest_lower": lower,
        "suggest_upper": upper,
    }


@app.post("/api/bot/start-pair")
async def api_bot_start_pair(
    body: StartPairBody,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    """Switch SYMBOL (+ optional grid knobs), keep PAPER as-is (default true), restart bot."""
    try:
        sym = markets.normalize_ccxt_symbol(body.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    path = docker_ops.env_path()
    current = env_file.read_env(path)
    paper_now = (current.get("PAPER") or "true").lower() in {"true", "1", "yes", "on"}

    pair_meta = markets.find_pair(sym)
    if not markets.pair_exists(sym, require_trading=not paper_now):
        if not paper_now:
            raise HTTPException(
                status_code=400,
                detail=f"{sym} is not an active Binance spot TRADING market (cannot start live).",
            )
        raise HTTPException(status_code=400, detail=f"Unknown Binance spot pair: {sym}")

    if not paper_now and pair_meta and not pair_meta.get("tradable"):
        raise HTTPException(
            status_code=400,
            detail=f"{sym} status is {pair_meta.get('status')} — switch to paper or pick a TRADING pair.",
        )

    try:
        price = markets.fetch_last_price(sym)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"ticker unavailable: {exc}") from exc

    updates: dict[str, str] = {"SYMBOL": sym}
    if "PAPER" not in current:
        updates["PAPER"] = "true"

    if body.ORDER_SIZE:
        updates["ORDER_SIZE"] = body.ORDER_SIZE
    elif price < 1:
        # Cheap alts need larger base size than BTC defaults
        updates["ORDER_SIZE"] = "50" if price < 0.05 else "1"

    order_size = float(updates.get("ORDER_SIZE") or body.ORDER_SIZE or current.get("ORDER_SIZE") or "0.0001")
    if body.MAX_POSITION:
        updates["MAX_POSITION"] = body.MAX_POSITION
    else:
        # Allow at least a few filled levels of inventory
        updates["MAX_POSITION"] = str(max(order_size * 5, float(current.get("MAX_POSITION") or 0) or order_size))

    if body.GRID_LOWER and body.GRID_UPPER:
        updates["GRID_LOWER"] = body.GRID_LOWER
        updates["GRID_UPPER"] = body.GRID_UPPER
    elif body.auto_grid:
        lower, upper = markets.suggest_grid(price)
        updates["GRID_LOWER"] = str(lower)
        updates["GRID_UPPER"] = str(upper)

    if paper_now or updates.get("PAPER") == "true":
        updates["PAPER_START_PRICE"] = str(price)

    try:
        values = env_file.update_env(path, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    restart_result = docker_ops.restart_bot()
    note = None
    if pair_meta and not pair_meta.get("tradable"):
        note = (
            f"{sym} is {pair_meta.get('status')} on Binance spot — paper simulation only "
            "(not live-tradable)."
        )
    return {
        "ok": restart_result.ok,
        "symbol": sym,
        "price": price,
        "values": values,
        "stdout": restart_result.stdout,
        "stderr": restart_result.stderr,
        "container_running": docker_ops.container_running(),
        "paper": paper_now,
        "market_status": (pair_meta or {}).get("status"),
        "tradable": bool((pair_meta or {}).get("tradable", paper_now)),
        "note": note,
    }


@app.post("/api/bot/start")
async def api_bot_start(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    result = docker_ops.start_bot()
    return {
        "ok": result.ok,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "container_running": docker_ops.container_running(),
    }


@app.post("/api/bot/stop")
async def api_bot_stop(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    result = docker_ops.stop_bot()
    return {
        "ok": result.ok,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "container_running": docker_ops.container_running(),
    }


@app.post("/api/bot/restart")
async def api_bot_restart(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    result = docker_ops.restart_bot()
    return {
        "ok": result.ok,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "container_running": docker_ops.container_running(),
    }


@app.post("/api/kill-switch")
async def api_kill_switch(
    body: KillSwitchBody,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    path = docker_ops.env_path()
    values = env_file.update_env(path, {"KILL_SWITCH": "true" if body.enabled else "false"})
    restart_result = None
    if body.restart:
        restart_result = docker_ops.restart_bot()
    return {
        "ok": True,
        "values": values,
        "restart": (
            {
                "ok": restart_result.ok,
                "stdout": restart_result.stdout,
                "stderr": restart_result.stderr,
            }
            if restart_result
            else None
        ),
        "container_running": docker_ops.container_running(),
    }


@app.post("/api/env")
async def api_env_update(
    body: EnvUpdate,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    updates = {
        k: v
        for k, v in body.model_dump().items()
        if k not in {"restart", "confirm_live"} and v is not None and str(v).strip() != ""
    }
    if not updates:
        raise HTTPException(status_code=400, detail="No env updates provided")

    path = docker_ops.env_path()
    if updates.get("PAPER", "").lower() in {"false", "0", "no", "off"}:
        _require_live_allowed(path, confirm_live=body.confirm_live)

    try:
        values = env_file.update_env(path, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    restart_result = None
    if body.restart:
        restart_result = docker_ops.restart_bot()
    return {
        "ok": True,
        "values": values,
        "secrets": env_file.secrets_status(path),
        "restart": (
            {
                "ok": restart_result.ok,
                "stdout": restart_result.stdout,
                "stderr": restart_result.stderr,
            }
            if restart_result
            else None
        ),
        "container_running": docker_ops.container_running(),
    }

