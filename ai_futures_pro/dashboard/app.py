"""AI Futures Pro command center — greenfield FastAPI app."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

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
app = FastAPI(title="AI Expert Futures Trading System", version="0.1.1")
STATIC = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


class LoginBody(BaseModel):
    username: str
    password: str


class SelectBody(BaseModel):
    symbol: str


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
        "version": "0.1.2",
        "paper_mode": settings.paper_mode,
        "trading_enabled": settings.trading_enabled,
        "legacy": False,
        "architecture": "clean",
        "db_namespace": settings.db_namespace,
        "app_root": str(settings.app_root),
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
