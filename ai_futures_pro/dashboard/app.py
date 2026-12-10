"""AI Futures Pro command center — Phase 8 Admin API (FastAPI)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware

from ai_futures_pro import __version__
from ai_futures_pro.config.settings import load_settings
from ai_futures_pro.dashboard.hub import Hub
from ai_futures_pro.security.api_security import client_ip_from_headers
from ai_futures_pro.security.auth import AUTH_FEATURES, AuthSessions
from ai_futures_pro.security.redact import install_redacting_filter, sanitize_mapping
from ai_futures_pro.architecture.free_only import FREE_ONLY_POLICY, FREE_STACK
from ai_futures_pro.launch.production import LAUNCH_STAGES
from ai_futures_pro.testing.center import TESTING_SUITES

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
hub = Hub(settings)
install_redacting_filter(logging.getLogger())


def _auth_audit(kind: str, payload: dict) -> None:
    try:
        hub.core.audit.log_action(kind, sanitize_mapping(payload))
    except Exception:  # noqa: BLE001
        pass


auth = AuthSessions(
    settings.admin_username,
    settings.admin_password,
    settings.session_secret,
    data_dir=settings.data_dir,
    password_hash=settings.admin_password_hash or None,
    ttl_sec=settings.session_ttl_sec,
    max_attempts=settings.login_max_attempts,
    window_sec=settings.login_window_sec,
    lockout_sec=settings.login_lockout_sec,
    env_path=settings.app_root / ".env",
    audit_fn=_auth_audit,
)
app = FastAPI(title="AI Expert Futures Trading System", version=__version__)
STATIC = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


class ApiSecurityMiddleware(BaseHTTPMiddleware):
    """Step 8.2 — IP whitelist + HTTPS enforcement (+ HSTS when HTTPS)."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path or ""
        # Static assets + health stay reachable for probes
        open_paths = path.startswith("/static") or path in {"/", "/api/health"}
        ip = client_ip_from_headers(
            client_host=request.client.host if request.client else None,
            x_forwarded_for=request.headers.get("x-forwarded-for"),
            x_real_ip=request.headers.get("x-real-ip"),
            trust_proxy=hub.core.api_security.trust_proxy,
        )
        if not open_paths:
            ip_check = hub.core.api_security.check_ip(ip)
            if not ip_check.get("ok"):
                return JSONResponse(
                    {"ok": False, "error": "ip_not_whitelisted", "step": "8.2"},
                    status_code=403,
                )
            https_check = hub.core.api_security.check_https(
                scheme=request.url.scheme,
                x_forwarded_proto=request.headers.get("x-forwarded-proto"),
                client_ip=ip,
            )
            if not https_check.get("ok"):
                return JSONResponse(
                    {"ok": False, "error": "https_required", "step": "8.2"},
                    status_code=403,
                )
        response = await call_next(request)
        proto = (
            request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
        ).split(",")[0].strip().lower()
        if proto in {"https", "wss"}:
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


app.add_middleware(ApiSecurityMiddleware)


class LoginBody(BaseModel):
    username: str
    password: str
    totp_code: str | None = None


class Login2FABody(BaseModel):
    pending_2fa_token: str
    totp_code: str


class ChangePasswordBody(BaseModel):
    current_password: str
    new_password: str


class TotpCodeBody(BaseModel):
    totp_code: str


class Disable2FABody(BaseModel):
    password: str
    totp_code: str


class SelectBody(BaseModel):
    symbol: str


class PartialCloseBody(BaseModel):
    position_id: str
    qty: float | None = None
    pct: float | None = None


class ModifySlTpBody(BaseModel):
    position_id: str
    stop: float | None = None
    take_profits: list[dict] | None = None


class PositionIdBody(BaseModel):
    position_id: str


class StrategyToggleBody(BaseModel):
    strategy_id: str
    enabled: bool


class StrategyValidationBody(BaseModel):
    strategy_id: str
    stage: str | None = None
    evidence_pack: dict | None = None
    paper_metrics: dict | None = None
    backtest_metrics: dict | None = None
    oos_metrics: dict | None = None
    walk_forward: dict | None = None
    live_eligible: bool | None = None


class RiskLimitsBody(BaseModel):
    maximum_risk_per_trade_pct: float | None = None
    maximum_daily_loss_pct: float | None = None
    maximum_open_positions: int | None = None
    maximum_concurrent_exposure_pct: float | None = None
    maximum_leverage: float | None = None
    maximum_spread_bps: float | None = None
    maximum_slippage_bps: float | None = None
    maximum_consecutive_losses: int | None = None
    daily_trading_limit: int | None = None
    emergency_stop: bool | None = None
    reset_runtime_counters: bool | None = None


class BoolFlagBody(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None
    active: bool | None = None


def _token(authorization: str | None, x_token: str | None) -> str | None:
    if x_token:
        return x_token
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return None


def _client_ip(request: Request) -> str:
    return client_ip_from_headers(
        client_host=request.client.host if request.client else None,
        x_forwarded_for=request.headers.get("x-forwarded-for"),
        x_real_ip=request.headers.get("x-real-ip"),
        trust_proxy=hub.core.api_security.trust_proxy,
    ) or "unknown"


def _require(authorization: str | None = None, x_session_token: str | None = None) -> str:
    """Authentication only (read APIs)."""
    tok = _token(authorization, x_session_token)
    if not auth.valid(tok):
        raise HTTPException(status_code=401, detail="unauthorized")
    return tok or ""


def _require_admin(
    authorization: str | None = None, x_session_token: str | None = None
) -> str:
    """Authentication + Authorization for Admin API mutating routes (Step 8.2)."""
    tok = _token(authorization, x_session_token)
    gate = hub.core.api_security.authorize_admin(
        authenticated=auth.valid(tok),
        role=auth.role_of(tok),
    )
    if not gate.get("ok"):
        code = 401 if gate.get("reason") == "authentication_required" else 403
        raise HTTPException(status_code=code, detail=gate.get("reason") or "forbidden")
    return tok or ""


def _safe_json(payload: dict) -> JSONResponse:
    return JSONResponse(sanitize_mapping(payload))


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
        "version": __version__,
        "phase": 8,
        "paper_mode": settings.paper_mode,
        "trading_enabled": settings.trading_enabled,
        "legacy": False,
        "architecture": "phase8_security_testing_launch_free_live",
        "step": "8.6",
        "live_armed": settings.live_armed,
        "user_live_yes": settings.user_live_yes,
        "live_orders_enabled": settings.live_orders_enabled,
        "watchlist_size": settings.watchlist_size,
        "steps": [
            "3.1",
            "3.2",
            "3.3",
            "3.4",
            "3.5",
            "4.1",
            "4.2",
            "4.3",
            "4.4",
            "5",
            "5.1",
            "5.2",
            "5.3",
            "5.4",
            "6",
            "6.1",
            "6.2",
            "6.3",
            "6.4",
            "6.5",
            "6.6",
            "7",
            "7.1",
            "7.2",
            "7.3",
            "7.4",
            "7.5",
            "7.6",
            "8",
            "8.1",
            "8.2",
            "8.3",
            "8.4",
            "8.5",
            "8.6",
        ],
        "free_only": True,
        "zero_paid_subscription": True,
        "auth": {
            "features": list(AUTH_FEATURES),
            "hash_alg": "argon2id",
            "session_ttl_sec": settings.session_ttl_sec,
            "authorization": True,
        },
        "api_security": {
            "encrypted_at_rest": True,
            "secret_never_in_browser": True,
            "withdrawal_disabled": True,
            "https_mandatory": True,
            "https_enforced": settings.require_https,
            "ip_whitelist_enabled": hub.core.api_security.ip_whitelist_enabled,
        },
        "websocket_reliability": {
            "features": 8,
            "trading_allowed": hub.core.ws_reliability.trading_allowed(),
            "connected": hub.core.ws_reliability.health().get("connected"),
            "rule": "no_new_trades_on_stale_ws_price_or_position_data",
        },
        "testing": {
            "suites": list(TESTING_SUITES),
            "controlled_live_allowed": settings.controlled_live_test_allowed,
            "live_order_placed": False,
        },
        "production_launch": {
            "stage": hub.core.launch.stage,
            "live_trading_initially": False,
            "stages": list(LAUNCH_STAGES),
        },
        "free_architecture": {
            "step": "8.6",
            "zero_paid_subscription": True,
            "policy_rules": len(FREE_ONLY_POLICY),
            "stack_services": len(FREE_STACK),
            "rule": "skip_trade_on_missing_free_data_never_fake",
        },
        "risk_per_trade_pct": settings.risk_per_trade_pct,
        "schedule_policy": "candle_close_event_interval",
        "db_namespace": settings.db_namespace,
        "app_root": str(settings.app_root),
        "storage": {
            "database_url_set": bool(settings.database_url),
            "redis_url_set": bool(settings.redis_url),
            "default_db": "sqlite_unless_DATABASE_URL",
            "default_cache": "memory_unless_REDIS_URL",
        },
    }


@app.post("/api/login")
def login(body: LoginBody, request: Request) -> dict:
    """Step 8.1 — Argon2id + rate limit + optional TOTP."""
    result = auth.login(
        body.username,
        body.password,
        totp_code=body.totp_code,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if result.get("ok"):
        return result
    err = result.get("error") or "bad_credentials"
    if err == "login_rate_limited":
        raise HTTPException(
            status_code=429,
            detail=result,
            headers={"Retry-After": str(result.get("retry_after_sec") or 60)},
        )
    if err == "requires_2fa":
        return result
    raise HTTPException(status_code=401, detail=result)


@app.post("/api/login/2fa")
def login_2fa(body: Login2FABody, request: Request) -> dict:
    result = auth.complete_2fa(
        body.pending_2fa_token,
        body.totp_code,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if result.get("ok"):
        return result
    raise HTTPException(status_code=401, detail=result)


@app.post("/api/logout")
def logout(
    request: Request,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    tok = _token(authorization, x_session_token)
    return auth.logout(tok, ip=_client_ip(request))


@app.get("/api/auth/security")
def auth_security(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.1 — Admin Authentication status."""
    _require(authorization, x_session_token)
    return JSONResponse(auth.snapshot())


@app.get("/api/auth/login-history")
def auth_login_history(
    limit: int = Query(default=50, ge=1, le=500),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return {
        "ok": True,
        "step": "8.1",
        "entries": auth.history.recent(limit),
    }


@app.post("/api/auth/change-password")
def auth_change_password(
    body: ChangePasswordBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    result = auth.change_password(
        current_password=body.current_password,
        new_password=body.new_password,
        actor=settings.admin_username,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@app.post("/api/auth/2fa/setup")
def auth_2fa_setup(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    return auth.setup_2fa()


@app.post("/api/auth/2fa/enable")
def auth_2fa_enable(
    body: TotpCodeBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    result = auth.enable_2fa(body.totp_code)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@app.post("/api/auth/2fa/disable")
def auth_2fa_disable(
    body: Disable2FABody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    result = auth.disable_2fa(password=body.password, code=body.totp_code)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@app.get("/api/state")
def state(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    _require(authorization, x_session_token)
    st = hub.state()
    st["admin_authentication"] = auth.snapshot()
    st["api_security"] = hub.api_security_snapshot()
    st["websocket_reliability"] = hub.websocket_reliability()
    st["testing"] = hub.testing_snapshot()
    st["production_launch"] = hub.production_launch_snapshot()
    st["free_architecture"] = hub.free_architecture_snapshot()
    return _safe_json(st)


class LaunchStageBody(BaseModel):
    target: str


@app.get("/api/launch")
def launch_status(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.5 — Production Launch sequence + $300 conservative profile."""
    _require(authorization, x_session_token)
    return _safe_json({"ok": True, **hub.production_launch_snapshot()})


@app.get("/api/architecture/free")
def free_architecture(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.6 — Free / Zero Paid Subscription Architecture policy."""
    _require(authorization, x_session_token)
    return _safe_json({"ok": True, **hub.free_architecture_snapshot()})


@app.get("/api/live/status")
def live_status_api(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    _require(authorization, x_session_token)
    return _safe_json(hub.live_status())


@app.post("/api/live/test")
def live_test_api(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Signed Binance connectivity + listenKey + Pusher ping. Does not place orders."""
    _require_admin(authorization, x_session_token)
    return _safe_json(hub.run_live_connectivity_test())


@app.post("/api/live/yes")
def live_yes_api(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Record explicit admin yes for live trading."""
    _require_admin(authorization, x_session_token)
    return _safe_json({"ok": True, **hub.confirm_live_yes()})


@app.get("/api/signals")
def signals_api(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    _require(authorization, x_session_token)
    return _safe_json(hub.signal_board())


@app.post("/api/launch/stage")
def launch_advance(
    body: LaunchStageBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Advance launch stage. Live Pilot/Production require explicit user yes."""
    _require_admin(authorization, x_session_token)
    result = hub.advance_launch_stage(body.target)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return _safe_json(result)


@app.post("/api/launch/conservative-risk")
def launch_conservative_risk(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Re-apply $300 conservative risk limits (admin)."""
    _require_admin(authorization, x_session_token)
    return _safe_json({"ok": True, "step": "8.5", **hub.reapply_conservative_risk()})


class TestingRunBody(BaseModel):
    suite: str | None = None


@app.get("/api/testing")
def testing_status(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.4 — Testing Center status / last run."""
    _require(authorization, x_session_token)
    return _safe_json({"ok": True, "step": "8.4", **hub.testing_snapshot()})


@app.post("/api/testing/run")
def testing_run(
    body: TestingRunBody | None = None,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.4 — run all suites or one suite. Never places live orders without yes."""
    _require_admin(authorization, x_session_token)
    suite = (body.suite if body else None) or None
    if suite and suite not in TESTING_SUITES:
        raise HTTPException(status_code=400, detail={"error": "unknown_suite", "suites": list(TESTING_SUITES)})
    return _safe_json(hub.run_testing(suite=suite))


class WsEventBody(BaseModel):
    event_id: str
    seq: int | None = None
    stream: str = "public"
    payload: dict | None = None


@app.get("/api/ws/reliability")
def ws_reliability(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.3 — WebSocket Reliability health + controls snapshot."""
    _require(authorization, x_session_token)
    return _safe_json({"ok": True, "step": "8.3", **hub.websocket_reliability()})


@app.post("/api/ws/reconcile")
def ws_reconcile(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.3 — REST snapshot reconciliation + account state recovery."""
    _require_admin(authorization, x_session_token)
    return _safe_json({"ok": True, "step": "8.3", **hub.ws_rest_reconcile(trigger="manual_api")})


@app.post("/api/ws/reconnect")
def ws_reconnect(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.3 — force automatic reconnection path + recover."""
    _require_admin(authorization, x_session_token)
    return _safe_json(hub.ws_force_reconnect())


@app.post("/api/ws/event")
def ws_event(
    body: WsEventBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.3 — ingest stream event (dedupe + gap detection)."""
    _require_admin(authorization, x_session_token)
    result = hub.ws_ingest_event(
        event_id=body.event_id,
        seq=body.seq,
        stream=body.stream,
        payload=body.payload,
    )
    return _safe_json({"step": "8.3", **result})


@app.get("/api/security/api")
def api_security_status(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.2 — API Security checklist (no secrets in payload)."""
    _require(authorization, x_session_token)
    return _safe_json({"ok": True, "step": "8.2", **hub.api_security_snapshot()})


class PrivateStreamAuthBody(BaseModel):
    stream_name: str
    signed: bool = False
    listen_key_present: bool = False


@app.post("/api/security/ws-auth")
def api_security_ws_auth(
    body: PrivateStreamAuthBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.2 — Private WebSocket stream authentication gate."""
    tok = _token(authorization, x_session_token)
    session_ok = auth.valid(tok)
    result = hub.authorize_private_stream(
        session_ok=session_ok,
        stream_name=body.stream_name,
        signed=body.signed,
        listen_key_present=body.listen_key_present,
    )
    status = 200 if result.get("ok") else 401
    return JSONResponse({"ok": bool(result.get("ok")), "step": "8.2", **result}, status_code=status)


@app.post("/api/security/withdraw-check")
def api_security_withdraw_check(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 8.2 — prove withdrawals are blocked."""
    _require_admin(authorization, x_session_token)
    try:
        hub.core.api_security.block_withdrawal(action="withdraw")
    except PermissionError as exc:
        return _safe_json(
            {
                "ok": True,
                "step": "8.2",
                "withdrawal_disabled": True,
                "blocked": True,
                "error": str(exc),
            }
        )
    return _safe_json({"ok": False, "step": "8.2", "withdrawal_disabled": False})


@app.get("/api/control-center")
def control_center(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Phase 7 first-page Control Center KPIs — nothing important hidden."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.control_center(force_api_ping=True))


@app.get("/api/analysis")
def analysis_page(
    symbol: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.2 — advanced AI Analysis Page for selected coin.

    Default refresh=false serves the cached candle analysis (fast). Pass
    refresh=true only when the UI needs a forced recomputation.
    """
    _require(authorization, x_session_token)
    return JSONResponse(hub.ai_analysis_page(symbol, refresh=refresh))


@app.get("/api/live-trading")
def live_trading(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.3 — Live Trading Page (paper open positions)."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.live_trading_page())


@app.post("/api/live-trading/close")
def live_trading_close(
    body: PositionIdBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    return hub.manual_close_position(body.position_id)


@app.post("/api/live-trading/partial-close")
def live_trading_partial_close(
    body: PartialCloseBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    return hub.partial_close_position(body.position_id, qty=body.qty, pct=body.pct)


@app.post("/api/live-trading/modify-sl-tp")
def live_trading_modify_sl_tp(
    body: ModifySlTpBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    return hub.modify_position_sl_tp(
        body.position_id, stop=body.stop, take_profits=body.take_profits
    )


@app.get("/api/strategies")
def strategies(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.4 — Strategy Management table + backtest slots."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.strategy_management())


@app.post("/api/strategies/toggle")
def strategies_toggle(
    body: StrategyToggleBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    return hub.set_strategy_enabled(body.strategy_id, body.enabled)


@app.post("/api/strategies/validation")
def strategies_validation(
    body: StrategyValidationBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    """Upgrade 7 — submit Historical/OOS/WF/Paper evidence (admin)."""
    _require_admin(authorization, x_session_token)
    return hub.set_strategy_validation(
        body.strategy_id,
        evidence_pack=body.evidence_pack,
        stage=body.stage,
        paper_metrics=body.paper_metrics,
        backtest_metrics=body.backtest_metrics,
        oos_metrics=body.oos_metrics,
        walk_forward=body.walk_forward,
        live_eligible=body.live_eligible,
    )


@app.get("/api/risk-controls")
def risk_controls(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.5 — Risk Control Center + Emergency Control Center."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.risk_control_center())


@app.post("/api/risk-controls/limits")
def risk_controls_limits(
    body: RiskLimitsBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return hub.update_risk_limits(patch)


@app.post("/api/risk-controls/bot-trading")
def risk_controls_bot_trading(
    body: BoolFlagBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    if body.enabled is None:
        raise HTTPException(status_code=400, detail="enabled_required")
    return hub.set_bot_trading(body.enabled)


@app.post("/api/risk-controls/emergency-pause")
def risk_controls_emergency_pause(
    body: BoolFlagBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    """Pause/resume new entries only — never cancels protective orders."""
    _require_admin(authorization, x_session_token)
    if body.paused is None:
        raise HTTPException(status_code=400, detail="paused_required")
    return hub.set_emergency_pause(body.paused)


@app.post("/api/risk-controls/emergency-stop")
def risk_controls_emergency_stop(
    body: BoolFlagBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    if body.active is None:
        raise HTTPException(status_code=400, detail="active_required")
    return hub.set_emergency_stop(body.active)


@app.get("/api/trade-history")
def trade_history(
    limit: int = Query(default=50, ge=1, le=500),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Step 7.6 — Trade History & Performance."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.trade_history_performance(limit=limit))


@app.get("/api/gate-intelligence")
def gate_intelligence(
    limit: int = Query(default=40, ge=1, le=200),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> JSONResponse:
    """Upgrade 6 — Gate Intelligence PASS/FAIL log + effectiveness."""
    _require(authorization, x_session_token)
    return JSONResponse(hub.gate_intelligence_snapshot(limit=limit))


@app.get("/api/architecture")
def architecture(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    st = hub.state()
    return {
        "ok": True,
        "phase": st.get("phase") or 8,
        "version": st.get("version"),
        "step": "8.1",
        "steps": [
            "3.1",
            "3.2",
            "3.3",
            "3.4",
            "3.5",
            "4.1",
            "4.2",
            "4.3",
            "4.4",
            "5",
            "5.1",
            "5.2",
            "5.3",
            "5.4",
            "6",
            "6.1",
            "6.2",
            "6.3",
            "6.4",
            "6.5",
            "6.6",
            "7",
            "7.1",
            "7.2",
            "7.3",
            "7.4",
            "7.5",
            "7.6",
            "8",
            "8.1",
        ],
        "components": st.get("architecture_map"),
        "ai_scanner": {
            "two_pass": True,
            "market_wide": True,
            "filters": 10,
            "top_n": "5-10",
            "selects_trade_coins": True,
            "idle_days_valid": True,
            "rule": "market_wide_ten_filters_then_top_5_10",
        },
        "ai_scoring": {
            "engine": "ai_scoring_model_v1",
            "weight_type": "engineering_initial",
            "not_profitability_proven": True,
            "trainable": True,
            "weights": {
                "market_structure": 20,
                "price_action_candle": 15,
                "trend_momentum": 15,
                "liquidity_analysis": 15,
                "futures_intelligence": 15,
                "volume_order_flow": 10,
                "volatility_risk": 10,
            },
            "total": 100,
            "rule": "engineering_weights_pending_oos_training",
        },
        "trade_decision": {
            "engine": "ai_trade_decision_v1",
            "thresholds": {
                "strong_setup": "85-100",
                "qualified_setup": "70-84.9",
                "entry_rule": "score_gte_70_place",
                "exit_rule": "sl_tp_protective_only_no_score_fade_close",
                "watch_wait": "60-69.9",
                "no_trade": "<60",
            },
            "threshold_type": "initial_pending_backtest",
            "rule": "classification_thresholds_pending_backtest",
        },
        "ai_models": {
            "engine": "ai_model_stack_v1",
            "types": ["rule_based", "machine_learning", "ensemble"],
            "rule": "score_is_not_win_probability",
            "calibration": "historical_bucket_hit_rate",
            "note": "Calibrated P requires historical outcomes — raw model P ≠ win probability",
        },
        "position_sizing": {
            "step": "6.1",
            "engine": "position_sizing_v1",
            "risk_per_trade_pct": st.get("risk_per_trade_pct"),
            "capital": st.get("capital"),
            "schedule": st.get("position_sizing"),
            "leverage_increases_risk": False,
            "rule": "size_from_stop_loss_risk_budget",
            "paper_default_pct": 0.5,
        },
        "multi_entry": {
            "step": "6.2",
            "engine": "multi_entry_engine_v1",
            "allocations": {"E1": "40%", "E2": "35%", "E3": "25%"},
            "fills_guaranteed": False,
            "rule": "recalc_remaining_risk_before_each_entry",
        },
        "multi_tp": {
            "step": "6.3",
            "engine": "multi_tp_engine_v1",
            "allocations": {"TP1": "30%", "TP2": "30%", "TP3": "25%", "TP4": "15%"},
            "on_tp1_hit": [
                "partial_position_close",
                "realized_pnl_update",
                "remaining_position_risk_recalculate",
                "stop_loss_adjust",
            ],
            "rule": "partial_close_pnl_recalc_sl_adjust",
        },
        "stop_loss_management": {
            "step": "6.4",
            "engine": "stop_loss_manager_v1",
            "rules": [
                "initial_structural_sl",
                "atr_based_sl_validation",
                "exchange_side_protective_stop",
                "break_even_adjustment",
                "trailing_stop",
                "emergency_exit",
            ],
            "order_sync_required": True,
            "rule": "multi_rule_sl_with_order_sync",
            "note": "Multi-SL = management rules; single synced protective order prevents double-close",
        },
        "execution_safety": {
            "step": "6.5",
            "engine": "trade_execution_safety_v1",
            "checks": [
                "available_margin",
                "position_mode",
                "leverage",
                "tick_size",
                "lot_size",
                "minimum_notional",
                "slippage",
                "existing_position",
                "existing_orders",
            ],
            "confirmation_required": True,
            "assumed_success": False,
            "rule": "preflight_all_checks_then_await_exchange_confirmation",
        },
        "position_recovery": {
            "step": "6.6",
            "engine": "position_recovery_v1",
            "actions": [
                "reload_open_positions",
                "sync_existing_orders",
                "detect_missing_protective_orders",
                "duplicate_order_prevention",
                "state_recovery",
                "temporary_new_trade_block",
            ],
            "snapshot": st.get("position_recovery"),
            "new_trades_allowed": st.get("new_trades_allowed"),
            "rule": "exchange_positions_orders_are_source_of_truth",
        },
        "admin_control_center": {
            "step": "7.1",
            "engine": "admin_control_center_v1",
            "endpoint": "/api/control-center",
            "fields": [
                "total_account_balance",
                "available_balance",
                "used_margin",
                "unrealized_pnl",
                "realized_pnl",
                "daily_profit_loss",
                "weekly_profit_loss",
                "monthly_profit_loss",
                "active_positions",
                "open_orders",
                "ai_scanner_status",
                "websocket_status",
                "exchange_api_status",
                "current_risk_status",
            ],
            "snapshot": st.get("control_center"),
            "hidden_from_admin": False,
            "rule": "analysis_engine_decisions_never_hidden_from_admin",
        },
        "ai_analysis_page": {
            "step": "7.2",
            "engine": "ai_analysis_page_v1",
            "endpoint": "/api/analysis",
            "sections": [
                "header",
                "multi_timeframe",
                "analysis_findings",
                "candle_inspector",
                "market_structure_viewer",
                "futures_intelligence",
                "ai_explanation",
            ],
            "snapshot": st.get("ai_analysis"),
            "model_probability_live_prediction": False,
            "disclaimer": "Model Probability is illustrative — not a live prediction",
            "rule": "advanced_analysis_page_per_selected_coin",
        },
        "live_trading_page": {
            "step": "7.3",
            "engine": "live_trading_page_v1",
            "endpoint": "/api/live-trading",
            "actions": [
                "POST /api/live-trading/close",
                "POST /api/live-trading/partial-close",
                "POST /api/live-trading/modify-sl-tp",
            ],
            "fields": [
                "entry_average_price",
                "mark_price",
                "liquidation_price",
                "current_pnl",
                "current_sl",
                "active_tp",
                "remaining_quantity",
                "leverage",
                "margin_used",
            ],
            "snapshot": st.get("live_trading"),
            "paper_mode": True,
            "rule": "mark_price_closes_only_never_invent_fills",
        },
        "strategy_management": {
            "step": "7.4",
            "engine": "strategy_management_v1",
            "endpoint": "/api/strategies",
            "actions": [
                "POST /api/strategies/toggle",
                "POST /api/strategies/validation",
            ],
            "validation_engine": "strategy_validation_engine_v1",
            "live_rule": "live_only_if_full_proof_pack_beats_baseline",
            "strategies": [
                "Trend Following",
                "Liquidity Sweep",
                "Breakout",
                "Mean Reversion",
                "Momentum",
                "Counter-Trend",
            ],
            "snapshot": st.get("strategy_management"),
            "backtest_per_strategy": True,
            "profitability_promised": False,
            "rule": "disabled_strategies_do_not_authorize_new_trades",
        },
        "risk_control_center": {
            "step": "7.5",
            "engine": "risk_control_center_v1",
            "endpoint": "/api/risk-controls",
            "actions": [
                "POST /api/risk-controls/limits",
                "POST /api/risk-controls/bot-trading",
                "POST /api/risk-controls/emergency-pause",
                "POST /api/risk-controls/emergency-stop",
            ],
            "fields": [
                "maximum_risk_per_trade",
                "maximum_daily_loss",
                "maximum_open_positions",
                "maximum_concurrent_exposure",
                "maximum_leverage",
                "maximum_spread",
                "maximum_slippage",
                "maximum_consecutive_losses",
                "daily_trading_limit",
                "emergency_stop",
            ],
            "emergency_control_center": {
                "bot_trading": "Enabled / Disabled",
                "new_order_placement": "Can Pause",
                "existing_position_protection": "Always Protected",
                "emergency_close": "Admin Controlled",
            },
            "snapshot": st.get("risk_control_center"),
            "rule": "emergency_pause_never_cancels_protective_orders",
        },
        "trade_history_performance": {
            "step": "7.6",
            "engine": "trade_history_performance_v1",
            "endpoint": "/api/trade-history",
            "fields": [
                "signal_generation_time",
                "analysis_snapshot",
                "entry_reason",
                "entry_price",
                "sl_tp_levels",
                "exit_price",
                "fees",
                "funding",
                "slippage",
                "realized_pnl",
                "strategy_name",
                "ai_model_version",
                "trade_outcome",
                "loss_analysis",
                "outcome_learning",
            ],
            "metrics": [
                "net_profit",
                "profit_factor",
                "expectancy",
                "maximum_drawdown",
                "win_rate",
                "average_win",
                "average_loss",
                "sharpe_ratio",
                "sortino_ratio",
                "consecutive_wins_losses",
                "strategy_wise_performance",
            ],
            "loss_analysis_engine": "loss_analysis_engine_v1",
            "trade_outcome_learning": "trade_outcome_learning_v1",
            "auto_mutation_allowed": False,
            "mutation_rule": "new_versions_require_backtest_and_paper_first",
            "strategy_performance_priority": [
                "net_profit",
                "profit_factor",
                "expectancy",
                "maximum_drawdown",
            ],
            "snapshot": st.get("trade_history"),
            "profitability_promised": False,
            "rule": "history_supports_strategy_keep_or_disable_decisions",
        },
        "admin_authentication": {
            "step": "8.1",
            "engine": "admin_auth_v1",
            "endpoint": "/api/auth/security",
            "features": list(AUTH_FEATURES),
            "actions": [
                "POST /api/login",
                "POST /api/login/2fa",
                "POST /api/logout",
                "POST /api/auth/change-password",
                "POST /api/auth/2fa/setup",
                "POST /api/auth/2fa/enable",
                "POST /api/auth/2fa/disable",
                "GET /api/auth/login-history",
            ],
            "snapshot": st.get("admin_authentication") or auth.snapshot(),
            "rule": "password_change_syncs_env_hash_and_clears_plaintext",
        },
        "api_security": {
            "step": "8.2",
            "engine": "api_security_v1",
            "endpoint": "/api/security/api",
            "requirements": [
                "api_key_encrypted_at_rest",
                "api_secret_never_exposed_to_browser",
                "withdrawal_disabled",
                "futures_permission_only_required",
                "ip_whitelist_if_supported",
                "https_mandatory",
                "websocket_private_stream_authentication",
                "logs_no_secret_leakage",
                "database_restricted_access",
                "admin_api_authentication_authorization",
            ],
            "actions": [
                "GET /api/security/api",
                "POST /api/security/ws-auth",
                "POST /api/security/withdraw-check",
            ],
            "snapshot": st.get("api_security") or hub.api_security_snapshot(),
            "rule": "secrets_are_fernet_encrypted_redacted_from_browser_and_logs",
        },
        "websocket_reliability": {
            "step": "8.3",
            "engine": "websocket_reliability_v1",
            "endpoint": "/api/ws/reliability",
            "controls": [
                "automatic_reconnection",
                "heartbeat",
                "sequence_gap_detection",
                "duplicate_event_filtering",
                "rest_snapshot_reconciliation",
                "private_order_stream",
                "account_state_recovery",
                "connection_health_monitoring",
            ],
            "actions": [
                "GET /api/ws/reliability",
                "POST /api/ws/reconcile",
                "POST /api/ws/reconnect",
                "POST /api/ws/event",
                "POST /api/recovery/ws-disconnect",
            ],
            "snapshot": st.get("websocket_reliability") or hub.websocket_reliability(),
            "rule": "no_new_trades_on_stale_ws_price_or_position_data",
        },
        "testing": {
            "step": "8.4",
            "engine": "testing_center_v1",
            "endpoint": "/api/testing",
            "suites": list(TESTING_SUITES),
            "actions": ["GET /api/testing", "POST /api/testing/run"],
            "snapshot": st.get("testing") or hub.testing_snapshot(),
            "rule": "controlled_live_requires_explicit_yes_no_auto_live_orders",
        },
        "production_launch": {
            "step": "8.5",
            "engine": "production_launch_v1",
            "endpoint": "/api/launch",
            "sequence": list(LAUNCH_STAGES),
            "actions": [
                "GET /api/launch",
                "POST /api/launch/stage",
                "POST /api/launch/conservative-risk",
            ],
            "snapshot": st.get("production_launch") or hub.production_launch_snapshot(),
            "rule": "live_disabled_until_user_yes_conservative_300_not_profit_guarantee",
        },
        "free_architecture": {
            "step": "8.6",
            "engine": "free_only_architecture_v1",
            "endpoint": "/api/architecture/free",
            "zero_paid_subscription": True,
            "policy": dict(FREE_ONLY_POLICY),
            "stack": dict(FREE_STACK),
            "actions": ["GET /api/architecture/free"],
            "snapshot": st.get("free_architecture") or hub.free_architecture_snapshot(),
            "rule": "skip_trade_on_missing_free_data_never_fake",
            "allowed_market_costs": ["exchange_trading_fee", "funding_fee"],
        },
        "schedule": st.get("schedule"),
        "storage": st.get("storage"),
        "tech": {
            "python": True,
            "fastapi": True,
            "postgresql": "optional_self_hosted_free",
            "sqlite_default": True,
            "redis": "optional_self_hosted_free",
            "websocket": "binance_free_reliability_v1",
            "admin_ui": "self_hosted_fastapi_static",
            "binance": "free_public_api",
            "coinglass": "optional_free_or_unused_never_paid",
            "tradingview": "own_indicator_implementation",
            "ai": "local_open_source_no_paid_api",
            "paid_subscription": False,
        },
        "futures_data_collection": {
            "fields": [
                "Open Interest",
                "OI Change",
                "Funding Rate",
                "Long/Short Ratio",
                "Liquidation Data",
                "Taker Buy/Sell",
                "CVD",
                "Order Book",
                "Basis",
            ],
            "rule": "interval_or_select_never_every_tick",
        },
        "special_signals": {
            "combinations": [
                "Price ↑ + OI ↑ → trend support",
                "Price ↑ + OI ↓ → short covering",
                "Price ↓ + OI ↑ → new shorts",
                "Price ↓ + OI ↓ → long liquidation/closing",
                "Funding very positive → long crowding risk",
                "Funding very negative → short crowding risk",
            ],
            "rule": "special_signals_are_context_not_entry",
        },
        "liquidation_heatmap": {
            "identifies": [
                "upside_liquidity_zone",
                "downside_liquidity_zone",
                "sweep_probability",
                "reversal_confirmation_after_sweep",
            ],
            "rule": "heatmap_estimated_not_real_liq_book",
            "disclaimer": "CoinGlass/modelled heatmap ≠ full real exchange liquidation order book",
        },
        "data_quality": {
            "tracks": [
                "last_updated_time",
                "api_availability",
                "data_delay",
                "missing_data_detection",
                "source_reliability",
                "fallback_provider",
            ],
            "rule": "missing_critical_futures_data_cancels_signal",
            "fill_missing_with_estimates": False,
        },
        "candle_analysis": {
            "anatomy_fields": [
                "open",
                "high",
                "low",
                "close",
                "body",
                "upper_wick",
                "lower_wick",
                "range",
                "volume",
            ],
            "patterns": [
                "Bullish Engulfing",
                "Bearish Engulfing",
                "Hammer",
                "Shooting Star",
                "Pin Bar",
                "Doji",
                "Inside Bar",
                "Outside Bar",
                "Morning Star",
                "Evening Star",
                "Marubozu",
            ],
            "context_required": ["location_zone", "volume", "higher_timeframe"],
            "rule": "pattern_alone_never_places",
        },
        "market_structure": {
            "detects": [
                "HH",
                "HL",
                "LH",
                "LL",
                "BOS",
                "CHoCH",
                "Trend Continuation",
                "Trend Reversal",
                "Range Market",
                "Consolidation",
            ],
            "filters": ["swing_high_low", "atr_swing_filter", "atr_break_buffer"],
            "rule": "noise_filtered_atr_structure",
        },
        "smart_money": {
            "detects": [
                "Buy-side Liquidity",
                "Sell-side Liquidity",
                "Equal Highs",
                "Equal Lows",
                "Liquidity Sweep",
                "Order Block",
                "Fair Value Gap",
                "Imbalance",
                "Supply Zone",
                "Demand Zone",
                "Premium/Discount Zone",
            ],
            "rules": [
                "level_touch_alone_never_places",
                "liquidity_sweep_requires_structure_confirmation",
            ],
        },
        "technical_indicators": {
            "set": [
                "EMA 9",
                "EMA 21",
                "EMA 50",
                "EMA 200",
                "RSI 14",
                "MACD",
                "ATR 14",
                "VWAP",
                "Bollinger Bands",
                "ADX",
                "Stochastic RSI",
                "Volume MA",
            ],
            "feature_selection": True,
            "correlation_analysis": True,
            "rule": "correlated_indicators_count_once_per_family",
        },
        "multi_timeframe": {
            "hierarchy": [
                "1D Macro Trend",
                "4H Primary Structure",
                "1H Setup Confirmation",
                "15M Entry Confirmation",
                "5M Execution Timing",
            ],
            "risk_classes": [
                "standard",
                "reduced_size",
                "counter_trend_elevated",
            ],
            "rule": "counter_trend_gets_separate_risk_class",
        },
        "resource_rule": "Calculations run on candle close, event triggers, and configured intervals — not every tick.",
    }


@app.get("/api/audit")
def audit(
    limit: int = Query(default=50, ge=1, le=200),
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require(authorization, x_session_token)
    return {"ok": True, **hub.audit_history(limit)}


@app.post("/api/select")
def select(
    body: SelectBody,
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    hub.select(body.symbol.upper())
    return {"ok": True, "selected": body.symbol.upper()}


@app.post("/api/scan")
def scan_now(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    try:
        last = hub.refresh_scan()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            {"ok": False, "error": f"{type(exc).__name__}: {exc}", "assumed_success": False},
            status_code=200,
        )
    # Slim pairs only — avoid full /api/state rebuild on every Scan click
    board = hub.signal_board()
    return {
        "ok": True,
        "last_scan": last,
        "watchlist": board.get("watchlist") or [],
        "trade_candidates": board.get("trade_candidates") or [],
        "signal_board": board,
        "assumed_success": False,
    }


@app.post("/api/paper/place")
def paper_place(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    return hub.paper_place_selected()


@app.post("/api/recovery/run")
def recovery_run(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    _require_admin(authorization, x_session_token)
    return hub.run_position_recovery(trigger="manual_api")


@app.post("/api/recovery/ws-disconnect")
def recovery_ws_disconnect(
    authorization: str | None = Header(default=None),
    x_session_token: str | None = Header(default=None),
) -> dict:
    """Simulate / handle websocket disconnect → block trades + recover."""
    _require_admin(authorization, x_session_token)
    return hub.notify_websocket_disconnect()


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
