"""FastAPI dashboard for the simple trend bot."""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from trend_bot import __version__
from trend_bot.engine import Engine
from trend_bot.logos import LogoStore

ROOT = Path(os.getenv("TREND_BOT_ROOT") or Path.cwd())
DATA = Path(os.getenv("TREND_BOT_DATA") or (ROOT / "data" / "trend_bot"))
STATIC = Path(__file__).resolve().parent / "static"
DATA.mkdir(parents=True, exist_ok=True)

ADMIN_USER = (os.getenv("BOT_ADMIN_USERNAME") or "admin").strip()
ADMIN_PASS = (os.getenv("BOT_ADMIN_PASSWORD") or "changeme").strip()
HOST = (os.getenv("DASHBOARD_HOST") or "127.0.0.1").strip()
PORT = int(os.getenv("DASHBOARD_PORT") or "8080")

engine = Engine(DATA)
logos = LogoStore(DATA / "logos")
SESSION_FILE = DATA / "sessions.json"
WIDGET_KEY_FILE = DATA / "widget_key.txt"
sessions: dict[str, str] = {}
if SESSION_FILE.exists():
    try:
        sessions.update(json.loads(SESSION_FILE.read_text(encoding="utf-8")))
    except Exception:
        sessions = {}


def _widget_key() -> str:
    if WIDGET_KEY_FILE.exists():
        key = WIDGET_KEY_FILE.read_text(encoding="utf-8").strip()
        if len(key) >= 16:
            return key
    key = secrets.token_urlsafe(24)
    WIDGET_KEY_FILE.write_text(key, encoding="utf-8")
    WIDGET_KEY_FILE.chmod(0o600)
    return key


def _save_sessions() -> None:
    tmp = SESSION_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sessions), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(SESSION_FILE)

app = FastAPI(title="Trend Bot", version=__version__)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


def _token(request: Request) -> str:
    return (
        request.headers.get("X-Session-Token")
        or request.cookies.get("tb_session")
        or ""
    )


def _authed(request: Request) -> bool:
    tok = _token(request)
    return bool(tok) and tok in sessions


@app.on_event("startup")
def _startup() -> None:
    log = logging.getLogger("trend_bot")
    log.setLevel(logging.INFO)
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
        log.propagate = False
    engine.start()


@app.on_event("shutdown")
def _shutdown() -> None:
    engine.stop()


@app.middleware("http")
async def _auth_gate(request: Request, call_next):
    path = request.url.path
    open_paths = (
        path.startswith("/static")
        or path.startswith("/api/logo/")
        or path in {"/", "/widget", "/widget.html", "/manifest.webmanifest", "/positions-widget.apk", "/api/health", "/api/login", "/api/widget", "/api/widget/close"}
    )
    if open_paths or _authed(request):
        return await call_next(request)
    return JSONResponse({"ok": False, "error": "login required"}, status_code=401)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/widget")
@app.get("/widget.html")
def widget() -> FileResponse:
    return FileResponse(STATIC / "widget.html")


@app.get("/manifest.webmanifest")
def manifest() -> FileResponse:
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/positions-widget.apk")
def widget_apk() -> FileResponse:
    return FileResponse(STATIC / "positions-widget.apk", media_type="application/vnd.android.package-archive", filename="positions-widget.apk")


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "service": "trend-bot",
        "product": "Trend Bot",
        "version": __version__,
        "paper_mode": False,
        "live_orders_enabled": bool(engine.keys.public()["configured"] and engine.book.ready()),
        "strategy": "Closed aligned 4h inside-bar breakout, both sides. Retest in the zone after 60s and before 30m. Fixed stop 0.95% behind the mother edge. Target 4R from the fill. Max 2 issued plans per Dhaka day.",
        "rr_target": 4.0,
    }


@app.post("/api/login")
async def login(request: Request) -> JSONResponse:
    body = await request.json()
    user = str(body.get("username") or "")
    password = str(body.get("password") or "")
    user_ok = len(user) == len(ADMIN_USER) and hmac.compare_digest(user, ADMIN_USER)
    pass_ok = len(password) == len(ADMIN_PASS) and hmac.compare_digest(password, ADMIN_PASS)
    if not (user_ok and pass_ok):
        return JSONResponse({"ok": False, "error": "Invalid login"}, status_code=401)
    tok = secrets.token_hex(24)
    sessions[tok] = user
    _save_sessions()
    resp = JSONResponse({"ok": True, "token": tok})
    resp.set_cookie("tb_session", tok, httponly=True, samesite="lax", max_age=28800)
    return resp


@app.post("/api/logout")
def logout(request: Request) -> JSONResponse:
    tok = _token(request)
    sessions.pop(tok, None)
    _save_sessions()
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("tb_session")
    return resp


@app.get("/api/state")
def state() -> dict:
    return engine.state()


@app.get("/api/widget-link")
def widget_link() -> dict:
    return {"ok": True, "key": _widget_key(), "path": "/api/widget"}


@app.get("/api/widget")
def widget_feed(key: str = "") -> JSONResponse:
    expected = _widget_key()
    if not key or len(key) != len(expected) or not hmac.compare_digest(key, expected):
        return JSONResponse({"ok": False, "error": "widget key required"}, status_code=401)
    if engine.book.ready():
        try:
            engine.refresh_marks()
        except Exception as exc:
            engine.last_error = str(exc)
    snap = engine.book.snapshot()
    with engine.lock:
        holds = {row.get("symbol"): row.get("hold") or "" for row in engine.signals}
    positions = []
    for pos in snap.get("open") or []:
        positions.append(
            {
                "symbol": pos.get("symbol"),
                "side": pos.get("side"),
                "entry": pos.get("entry"),
                "mark": pos.get("mark"),
                "stop": pos.get("stop"),
                "take": pos.get("take"),
                "pnl": pos.get("unrealized"),
                "hold": holds.get(pos.get("symbol")) or "HOLD",
            }
        )
    history = []
    for trade in reversed(list(snap.get("closed") or [])):
        history.append(
            {
                "symbol": trade.get("symbol"),
                "side": trade.get("side"),
                "pnl": trade.get("pnl"),
                "why": trade.get("why") or "",
                "closed_at": trade.get("closed_at") or 0,
            }
        )
        if len(history) >= 8:
            break
    return JSONResponse(
        {
            "ok": True,
            "updated": int(time.time()),
            "open": len(positions),
            "pnl": snap.get("unrealized") or 0,
            "positions": positions,
            "history": history,
        }
    )


@app.post("/api/widget/close")
async def widget_close(request: Request, key: str = "") -> JSONResponse:
    expected = _widget_key()
    if not key or len(key) != len(expected) or not hmac.compare_digest(key, expected):
        return JSONResponse({"ok": False, "error": "widget key required"}, status_code=401)
    body = await request.json()
    symbol = str(body.get("symbol") or "").upper()
    if not symbol:
        return JSONResponse({"ok": False, "error": "symbol required"}, status_code=400)
    rec = engine.book.close_symbol(symbol, "MANUAL")
    return JSONResponse({"ok": bool(rec), "symbol": symbol})


@app.get("/api/logo/{asset}")
def logo(asset: str) -> Response:
    data, mime = logos.get(asset)
    return Response(content=data, media_type=mime, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/chart")
def chart(symbol: str = "BTCUSDT", interval: str = "4h") -> dict:
    symbol = (symbol or "BTCUSDT").upper()
    engine.selected = symbol
    return engine.chart(symbol, interval)


@app.post("/api/scan")
def scan_now() -> dict:
    try:
        engine.scan()
    except Exception as exc:
        engine.last_error = str(exc)
    return engine.state()


@app.post("/api/close")
async def close_pos(request: Request) -> dict:
    body = await request.json()
    symbol = str(body.get("symbol") or "").upper()
    rec = engine.book.close_symbol(symbol, "MANUAL")
    return {"ok": bool(rec), "trade": rec, "state": engine.state()}


@app.get("/api/keys")
def keys_status() -> dict:
    return {"ok": True, **engine.keys.public(), "live_orders": engine.book.ready()}


@app.post("/api/keys")
async def keys_save(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        result = engine.save_keys(str(body.get("api_key") or ""), str(body.get("api_secret") or ""))
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse(result)


@app.post("/api/keys/clear")
def keys_clear() -> dict:
    return engine.clear_keys()


@app.post("/api/two-hour-settings")
async def two_hour_settings(request: Request) -> JSONResponse:
    body = await request.json()
    saved = engine.book.save_two_hour_settings(
        bool(body.get("two_hour_trade")),
        str(body.get("daily_limit_mode") or "separate"),
        body.get("two_hour_limits") if isinstance(body.get("two_hour_limits"), dict) else {},
        None if "return_unfilled_slot" not in body else bool(body.get("return_unfilled_slot")),
    )
    engine.two_hour.limits = engine.book.two_hour_limits()
    return JSONResponse({"ok": True, **saved, "state": engine.state()})


def main() -> None:
    import uvicorn

    uvicorn.run("trend_bot.app:app", host=HOST, port=PORT, reload=False)


if __name__ == "__main__":
    main()
