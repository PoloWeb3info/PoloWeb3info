"""Minimal admin API for PRD §1 — health + authenticated status."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse

from spot_ta_bot.status_io import read_status

STATUS_PATH = os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
PASSWORD = os.getenv("ADMIN_PASSWORD") or os.getenv("CONTROL_PANEL_PASSWORD") or "change-me"

app = FastAPI(title="Spot TA Bot Admin", version="0.1.0-prd1")


def _authorized(password: str | None) -> bool:
    return bool(password) and password == PASSWORD


@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    return """<!doctype html>
<html><head><meta charset="utf-8"><title>Spot TA Bot Admin</title>
<style>
 body{font-family:ui-sans-serif,system-ui;background:#0b1220;color:#e8eefc;margin:0;padding:2rem}
 .card{max-width:720px;margin:auto;padding:1.5rem;border:1px solid #243047;border-radius:12px;background:#121a2b}
 h1{margin:0 0 .5rem;font-size:1.4rem} p{opacity:.85;line-height:1.5}
 code{background:#1a2438;padding:.1rem .35rem;border-radius:4px}
 a{color:#8ec5ff}
</style></head>
<body><div class="card">
<h1>Professional Binance Spot Trading Bot</h1>
<p>PRD §1 scaffold — centralized admin. Full controls arrive in later steps.</p>
<p>Public: <a href="/api/health">/api/health</a> · Secure: <code>GET /api/status</code> with header <code>X-Admin-Password</code></p>
</div></body></html>"""


@app.get("/api/health")
async def health() -> dict[str, Any]:
    st = read_status(STATUS_PATH)
    return {
        "ok": True,
        "prd_section": 1,
        "running": bool(st.get("running")),
        "trading_mode": st.get("trading_mode") or "unknown",
        "market_type": st.get("market_type") or "unknown",
        "spot_only": st.get("spot_only", True),
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt"),
        "status_path": STATUS_PATH,
        "status_present": Path(STATUS_PATH).is_file(),
    }


@app.get("/api/status")
async def status(x_admin_password: str | None = Header(default=None)) -> dict[str, Any]:
    if not _authorized(x_admin_password):
        raise HTTPException(status_code=401, detail="Authentication required")
    st = read_status(STATUS_PATH)
    if not st:
        return {"ok": False, "detail": "status_not_ready", "prd_section": 1}
    return {"ok": True, "prd_section": 1, "status": st}
