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
from trend_bot.logo_feed import LogoFeed
from trend_bot.logos import LogoStore
from trend_bot.page_feed import PageFeed
from trend_bot.signal_board import SignalBoard

ROOT = Path(os.getenv("TREND_BOT_ROOT") or Path.cwd())
DATA = Path(os.getenv("TREND_BOT_DATA") or (ROOT / "data" / "trend_bot"))
STATIC = Path(__file__).resolve().parent / "static"
DATA.mkdir(parents=True, exist_ok=True)

ADMIN_USER = (os.getenv("BOT_ADMIN_USERNAME") or "admin").strip()
ADMIN_PASS = (os.getenv("BOT_ADMIN_PASSWORD") or "changeme").strip()
HOST = (os.getenv("DASHBOARD_HOST") or "127.0.0.1").strip()
PORT = int(os.getenv("DASHBOARD_PORT") or "8080")

engine = Engine(DATA)
logos = LogoFeed(LogoStore(DATA / "logos"))
board = SignalBoard(engine, DATA / "signal_board.json")
page = PageFeed(engine, board)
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
    board.start()
    page.start()


@app.on_event("shutdown")
def _shutdown() -> None:
    page.stop()
    board.stop()
    engine.stop()


@app.middleware("http")
async def _auth_gate(request: Request, call_next):
    path = request.url.path
    open_paths = (
        path.startswith("/static")
        or path.startswith("/api/logo/")
        or path in {"/", "/favicon.ico", "/widget", "/widget.html", "/manifest.webmanifest", "/positions-widget.apk", "/api/health", "/api/login", "/api/widget", "/api/widget/close"}
    )
    if open_paths or _authed(request):
        response = await call_next(request)
        if path.startswith("/static") and request.query_params.get("v") and response.status_code == 200:
            # The file name carries its version, so a returning page needs no request for it.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
    return JSONResponse({"ok": False, "error": "login required"}, status_code=401)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(STATIC / "icon-192.png")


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
        "strategy": "Volume spike signals are display only. Orders from this signal stay off.",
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
    return board.add_to_state(engine.state())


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
    data, mime, keep = logos.get(asset)
    return Response(content=data, media_type=mime, headers={"Cache-Control": f"public, max-age={keep}"})


def _fast(payload: dict) -> Response:
    """Plain JSON. FastAPI's own encoder walks every value and is slow on candle lists."""
    return Response(json.dumps(payload, separators=(",", ":"), ensure_ascii=False), media_type="application/json")


@app.get("/api/boot")
def boot(interval: str = "4h", symbol: str = "") -> Response:
    """The first page load in one request: the live state and one coin's chart."""
    live = page.live()
    chart = None
    if symbol:
        try:
            chart = page.chart(symbol.upper(), interval)
        except Exception:
            pass  # The remembered coin may be delisted.
    if not chart or not chart["bars"]:
        chart = page.chart(page.first_symbol(), interval)
    engine.selected = chart["symbol"]
    return _fast({"live": live, "chart": chart})


@app.get("/api/live")
def live(since: int = 0, epoch: str = "", symbol: str = "", interval: str = "4h", bar: int = 0) -> Response:
    """What changed since the page's last poll, plus the newest candles of its chart."""
    payload = page.live(since, epoch)
    if symbol:
        payload["chart"] = page.tail(symbol.upper(), interval, bar)
    return _fast(payload)


@app.get("/api/bars")
def bars(symbol: str, interval: str = "4h", before: int = 0) -> Response:
    symbol = symbol.upper()
    if before:
        return _fast(page.older_bars(symbol, interval, before))
    engine.selected = symbol
    return _fast(page.chart(symbol, interval))


@app.get("/api/chart")
def chart(symbol: str = "BTCUSDT", interval: str = "4h") -> dict:
    symbol = (symbol or "BTCUSDT").upper()
    engine.selected = symbol
    try:
        return board.add_to_chart(engine.chart(symbol, interval))
    except Exception as exc:
        engine.last_error = f"{symbol}: {exc}"
        return {"symbol": symbol, "interval": interval, "bars": [], "position": None, "price": 0, "error": str(exc)}


@app.post("/api/scan")
def scan_now() -> dict:
    try:
        engine.scan()
    except Exception as exc:
        engine.last_error = str(exc)
    return board.add_to_state(engine.state())


@app.post("/api/close")
async def close_pos(request: Request) -> dict:
    body = await request.json()
    symbol = str(body.get("symbol") or "").upper()
    rec = engine.book.close_symbol(symbol, "MANUAL")
    return {"ok": bool(rec), "trade": rec, "state": board.add_to_state(engine.state())}


@app.post("/api/trade-settings")
async def trade_settings(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        saved = engine.save_trade_settings(body if isinstance(body, dict) else {})
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, **saved})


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


def main() -> None:
    import uvicorn

    uvicorn.run("trend_bot.app:app", host=HOST, port=PORT, reload=False)


if __name__ == "__main__":
    main()
