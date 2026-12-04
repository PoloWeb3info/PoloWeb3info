"""FastAPI control panel for Binance Spot Grid bot."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth
from . import docker_ops
from . import env_file


app = FastAPI(title="Trading Bot Control Panel", docs_url=None, redoc_url=None)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class EnvUpdate(BaseModel):
    PAPER: str | None = None
    GRID_LOWER: str | None = None
    GRID_UPPER: str | None = None
    ORDER_SIZE: str | None = None
    KILL_SWITCH: str | None = None
    restart: bool = Field(default=True)


class KillSwitchBody(BaseModel):
    enabled: bool
    restart: bool = True


def _read_status() -> dict[str, Any]:
    path = docker_ops.status_path()
    if not path.exists():
        return {
            "available": False,
            "error": f"status file missing: {path}",
            "container_running": docker_ops.container_running(),
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "available": False,
            "error": str(exc),
            "container_running": docker_ops.container_running(),
        }
    data["available"] = True
    data["status_path"] = str(path)
    data["container_running"] = docker_ops.container_running()
    data["server_time"] = time.time()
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
    return {"path": str(path), "values": env_file.read_safe_env(path)}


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
        if k != "restart" and v is not None and str(v).strip() != ""
    }
    if not updates:
        raise HTTPException(status_code=400, detail="No env updates provided")

    # Soft safety: refuse enabling live trading from the panel by default.
    if updates.get("PAPER", "").lower() in {"false", "0", "no", "off"}:
        allow_live = os.getenv("ALLOW_LIVE_FROM_PANEL", "false").lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if not allow_live:
            raise HTTPException(
                status_code=400,
                detail="Refusing PAPER=false from panel (keep paper mode). Set ALLOW_LIVE_FROM_PANEL=true to override.",
            )

    path = docker_ops.env_path()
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
