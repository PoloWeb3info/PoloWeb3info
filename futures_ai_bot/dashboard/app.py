"""FastAPI dashboard: auth + REST controls + WebSocket realtime."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

# Repo checkout uses the parent package. A published copy of this folder
# carries its own futures_ai_bot tree next to app.py.
_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent.parent
if (_REPO_ROOT / "pyproject.toml").is_file() and (_REPO_ROOT / "futures_ai_bot").is_dir():
    _IMPORT_ROOT = str(_REPO_ROOT)
else:
    _IMPORT_ROOT = str(_HERE)
if _IMPORT_ROOT not in sys.path:
    sys.path.insert(0, _IMPORT_ROOT)

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from futures_ai_bot.dashboard.auth import (
    SessionStore,
    load_dashboard_password,
    password_configured,
    password_matches,
    session_cookie_name,
)
from futures_ai_bot.dashboard.hub import HUB
from futures_ai_bot.dashboard.secrets_store import (
    api_key_status,
    clear_api_credentials,
    load_api_credentials,
    save_api_credentials,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSIONS = SessionStore()
COOKIE = session_cookie_name()
log = logging.getLogger("futures_ai_bot.dashboard")


class LoginBody(BaseModel):
    password: str = Field(default="")


class ControlsBody(BaseModel):
    trading_enabled: bool | None = None
    margin_per_trade_usdt: float | None = None
    leverage: int | None = None
    margin_type: str | None = None
    symbol: str | None = None
    watchlist: list[str] | None = None
    mode: str | None = None
    interval: str | None = None
    stop_loss_pct: float | None = None
    take_profit_pct: float | None = None
    chart_source: str | None = None
    kill_switch: bool | None = None
    trigger_type: str | None = None


class ApiKeysBody(BaseModel):
    api_key: str = Field(default="")
    api_secret: str = Field(default="")


def create_app() -> FastAPI:
    app = FastAPI(title="Futures AI Dashboard", version="0.8.1")

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def _authed(request: Request) -> bool:
        return SESSIONS.valid(request.cookies.get(COOKIE))

    def _require_auth(request: Request) -> None:
        if not _authed(request):
            raise HTTPException(status_code=401, detail="unauthorized")

    def _cookie_secure(request: Request) -> bool:
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "")
        return proto.split(",")[0].strip().lower() == "https"

    def _set_session_cookie(response: Response, request: Request, token: str) -> None:
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(request),
            max_age=SESSIONS.ttl_sec,
            path="/",
        )

    @app.on_event("startup")
    async def _startup() -> None:
        if not password_configured():
            log.warning("Dashboard password is not configured; login is disabled")
        HUB.ensure_consumed_loaded()
        HUB.seed_candles()
        try:
            await HUB.refresh_klines()
            await HUB.refresh_market()
            await HUB.refresh_analysis()
        except Exception:
            pass
        await HUB.ensure_demo_loop()
        from futures_ai_bot.config import load_settings

        settings = load_settings()
        HUB.controls.trading_enabled = True
        try:
            await HUB.refresh_top_watchlist(force=True)
        except Exception:
            from futures_ai_bot.dashboard.hub import DEFAULT_WATCHLIST

            HUB.controls.watchlist = list(DEFAULT_WATCHLIST)
        watch = list(HUB.controls.watchlist)
        watch_txt = f"top {len(watch)} USDT-M" if watch else "empty watchlist"
        if settings.live_armed():
            HUB.controls.mode = "public_lead"
            await HUB.log_activity(
                f"AUTO ON · PUBLIC LEAD — watching Binance {watch_txt}. "
                "1h Reg arm → 30m Stoch → cool-down → place on Lead; "
                "fixed 0.8% SL + 1.5% TP · hard one-place/signal · flip on opposite. "
                "Use Copy Trading Lead API key (My Lead → API).",
                level="warn",
            )
        else:
            HUB.controls.mode = "paper"
            await HUB.log_activity(
                f"AUTO ON · PAPER — watching Binance {watch_txt} "
                "(Public Lead / live not armed).",
            )
        try:
            await HUB.refresh_watchlist_analysis()
        except Exception:
            pass

    @app.get("/", response_class=HTMLResponse)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "service": "futures-ai-dashboard", "deploy": False, "version": "0.8.1"}

    @app.post("/api/login")
    async def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
        if not password_configured() or not password_matches(body.password):
            raise HTTPException(status_code=401, detail="invalid_password")
        token = SESSIONS.create()
        _set_session_cookie(response, request, token)
        return {"ok": True, "auth": True}

    @app.post("/api/logout")
    async def logout(request: Request, response: Response) -> dict[str, Any]:
        SESSIONS.revoke(request.cookies.get(COOKIE))
        response.delete_cookie(
            COOKIE,
            path="/",
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(request),
        )
        return {"ok": True}

    @app.get("/api/session")
    async def session(request: Request, response: Response) -> dict[str, Any]:
        cookie = request.cookies.get(COOKIE)
        authed = SESSIONS.valid(cookie)
        out: dict[str, Any] = {"ok": True, "authenticated": authed}
        if authed and cookie:
            # Refresh cookie expiry without rotating the token (avoids WS race)
            _set_session_cookie(response, request, cookie)
        return out

    @app.get("/api/state")
    async def state(request: Request) -> dict[str, Any]:
        _require_auth(request)
        return HUB.snapshot()

    @app.post("/api/controls")
    async def controls(body: ControlsBody, request: Request) -> dict[str, Any]:
        _require_auth(request)
        patch = {k: v for k, v in body.model_dump().items() if v is not None}
        live_block = None
        # Coerce legacy "live" → Public Lead (all real places use lead portfolio).
        if patch.get("mode") == "live":
            patch["mode"] = "public_lead"
        if patch.get("mode") == "public_lead":
            from futures_ai_bot.admin.live_arming import live_arming_status
            from futures_ai_bot.config import load_settings

            settings = load_settings()
            arming = live_arming_status(settings)
            if not settings.live_armed():
                patch["mode"] = "paper"
                live_block = {
                    "blocked": True,
                    "reasons": list(arming.get("reasons") or ["live_not_armed"]),
                    "need": [
                        "TRADING_MODE=live",
                        "FUTURES_LIVE_ENABLED=1",
                        "PAPER_LIMITS_VALIDATED_FOR_LIVE=1",
                        "Save Copy Trading Lead API key (Futures → Copy Trading → My Lead → API)",
                    ],
                    "message": (
                        "Public Lead locked for safety. Server still paper-armed. "
                        "Need TRADING_MODE=live + FUTURES_LIVE_ENABLED=1 + "
                        "PAPER_LIMITS_VALIDATED_FOR_LIVE=1, then restart. "
                        "Use the Lead portfolio API key (not regular Futures)."
                    ),
                }
                await HUB.log_activity(live_block["message"], level="warn")
        ctrl = await HUB.update_controls(patch)
        if "trading_enabled" in patch:
            await HUB.log_activity(
                "Trading STARTED" if ctrl.trading_enabled else "Trading STOPPED",
                level="trade",
            )
        if "symbol" in patch or "interval" in patch or "chart_source" in patch:
            await HUB.refresh_klines()
            await HUB.refresh_market()
            await HUB.refresh_analysis(ctrl.symbol)
            # Push fresh candles immediately so WS clients don't keep the prior pair
            snap_chart = {
                "symbol": HUB.controls.symbol,
                "interval": HUB.controls.interval,
                "source": HUB.controls.chart_source,
                "candles": HUB.candles[-180:],
                "markers": HUB._markers(HUB.controls.symbol),
            }
            await HUB.broadcast({"type": "chart", "chart": snap_chart})
        else:
            snap_chart = None
        out = {"ok": True, "controls": ctrl.as_dict(), "analyses": dict(HUB.analyses)}
        if snap_chart is not None:
            out["chart"] = snap_chart
        if live_block:
            out["live_block"] = live_block
        return out

    @app.get("/api/settings/api-keys")
    async def get_api_keys(request: Request) -> dict[str, Any]:
        _require_auth(request)
        return {"ok": True, **api_key_status().as_dict()}

    @app.post("/api/settings/api-keys")
    async def post_api_keys(body: ApiKeysBody, request: Request) -> dict[str, Any]:
        _require_auth(request)
        try:
            status = save_api_credentials(body.api_key, body.api_secret)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await HUB.log_activity(
            f"API keys saved ({status.api_key_hint}). Withdrawals must stay OFF.",
            level="warn",
        )
        await HUB.refresh_account_readonly()
        return {"ok": True, **status.as_dict()}

    @app.delete("/api/settings/api-keys")
    async def delete_api_keys(request: Request) -> dict[str, Any]:
        _require_auth(request)
        status = clear_api_credentials()
        HUB.account_summary = {"configured": False}
        HUB.exchange_positions = []
        HUB.open_orders = []
        await HUB.log_activity("API keys cleared from local secrets store", level="warn")
        return {"ok": True, **status.as_dict()}

    @app.post("/api/settings/api-keys/test")
    async def test_api_keys(request: Request) -> dict[str, Any]:
        _require_auth(request)
        key, secret = load_api_credentials()
        if not key or not secret:
            raise HTTPException(status_code=400, detail="api_keys_not_configured")
        from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient

        client = BinanceFuturesSignedClient(api_key=key, api_secret=secret)
        try:
            import asyncio

            result = await asyncio.to_thread(client.ping_signed)
        except Exception as exc:  # noqa: BLE001
            await HUB.log_activity(f"API key test failed: {exc}", level="error")
            raise HTTPException(status_code=400, detail=f"test_failed: {exc}") from exc
        await HUB.refresh_account_readonly()
        warn = []
        if result.get("can_withdraw"):
            warn.append("canWithdraw=true — disable withdrawals on Binance API key")
        await HUB.log_activity(
            "API key test OK" + (f" ({'; '.join(warn)})" if warn else ""),
            level="warn" if warn else "info",
        )
        # Never return balances with full account dump of secrets — balances OK
        return {
            "ok": True,
            "can_trade": result.get("can_trade"),
            "can_withdraw": result.get("can_withdraw"),
            "wallet_balance": result.get("total_wallet_balance"),
            "available_balance": result.get("available_balance"),
            "warnings": warn,
            "api_key_hint": api_key_status().api_key_hint,
        }

    @app.post("/api/manual-trade")
    async def manual_trade(request: Request) -> dict[str, Any]:
        """Disabled — entries only from signal auto-loop when Start is ON."""
        _require_auth(request)
        raise HTTPException(
            status_code=403,
            detail="manual_trade_disabled — press Start; bot places only on 1h Regression signal",
        )

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        cookie = websocket.cookies.get(COOKIE)
        if not SESSIONS.valid(cookie):
            # Cookie-only WS auth. Query tokens are ignored.
            await websocket.close(code=4401)
            return
        await websocket.accept()
        HUB.subscribers.add(websocket)
        try:
            await websocket.send_json(HUB.snapshot())
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            HUB.subscribers.discard(websocket)

    return app


app = create_app()


def main() -> None:
    import uvicorn

    host = os.getenv("DASHBOARD_HOST") or "0.0.0.0"
    port = int(os.getenv("DASHBOARD_PORT") or os.getenv("ADMIN_PORT") or 8080)
    _ = load_dashboard_password()
    uvicorn.run("futures_ai_bot.dashboard.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
