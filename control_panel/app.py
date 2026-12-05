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

from . import account_api
from . import alpha_markets
from . import auth
from . import docker_ops
from . import env_file
from . import markets
from . import orderbook
from . import trade_ledger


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
    MAX_DAILY_LOSS_USDT: str | None = None
    MAX_OPEN_ORDERS: str | None = None
    KILL_SWITCH: str | None = None
    PAPER_START_PRICE: str | None = None
    PAPER_BASE_BALANCE: str | None = None
    PAPER_QUOTE_BALANCE: str | None = None
    STRATEGY: str | None = None
    MARKET_SOURCE: str | None = None
    VOLUME_GEN: str | None = None
    VOLUME_GEN_MAX_SPREAD_PCT: str | None = None
    VOLUME_GEN_MIN_INTERVAL_SEC: str | None = None
    VOLUME_GEN_SIDE_MODE: str | None = None
    VOLUME_GEN_ORDER_SIZE: str | None = None
    POLL_INTERVAL_SEC: str | None = None
    MM_ORDER_SIZE: str | None = None
    MM_MAX_INVENTORY: str | None = None
    MM_MAKER_FEE: str | None = None
    MM_MIN_EDGE: str | None = None
    MM_QUOTE_LEVELS: str | None = None
    confirm_live: bool = False
    restart: bool = Field(default=True)


class VolumeGenBody(BaseModel):
    enabled: bool
    max_spread_pct: float = Field(default=0.001, gt=0, le=1.0)
    min_interval_sec: float = Field(default=15.0, ge=1.0, le=3600.0)
    side_mode: str = Field(default="alternate")
    order_size: str | None = None
    market_source: str | None = None
    symbol: str | None = None
    acknowledge_risk: bool = False
    restart: bool = True


class KillSwitchBody(BaseModel):
    enabled: bool
    restart: bool = True


class StartPairBody(BaseModel):
    symbol: str
    source: str = Field(default="spot", description="spot | alpha")
    GRID_LOWER: str | None = None
    GRID_UPPER: str | None = None
    ORDER_SIZE: str | None = None
    MAX_POSITION: str | None = None
    strategy: str | None = Field(default="market_maker")
    confirm_live: bool = False
    auto_grid: bool = Field(
        default=True,
        description="If true and grid bounds omitted, set ±2% around last price",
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


def _api_keys() -> tuple[str, str]:
    path = docker_ops.env_path()
    full = env_file.read_env(path)
    return full.get("BINANCE_API_KEY", "").strip(), full.get("BINANCE_API_SECRET", "").strip()


def _attach_live_balances(data: dict[str, Any]) -> None:
    """When API keys are saved, attach real free spot balances (even in paper for visibility)."""
    key, secret = _api_keys()
    if not key or not secret:
        data["live_balances"] = None
        data["api_balance_available"] = False
        data["exchange_open_orders"] = []
        data["exchange_open_orders_error"] = None
        return
    path = docker_ops.env_path()
    full = env_file.read_env(path)
    symbol = str(data.get("symbol") or full.get("SYMBOL") or "BTC/USDT")
    try:
        raw = account_api.fetch_spot_balances(key, secret)
        summary = account_api.available_for_symbol(raw, symbol)
        summary["from_api"] = True
        data["live_balances"] = summary
        data["api_balance_available"] = True
    except (ValueError, RuntimeError) as exc:
        data["live_balances"] = {"error": str(exc), "from_api": True}
        data["api_balance_available"] = False
    try:
        # Multi-pair smart grid: pull open orders for every active slot
        symbols: list[str] = []
        sg = data.get("smart_grid") or {}
        for row in sg.get("pairs") or []:
            sym = str((row or {}).get("symbol") or "").strip()
            if sym and sym not in symbols:
                symbols.append(sym)
        if symbol and symbol not in symbols:
            symbols.insert(0, symbol)
        if not symbols:
            symbols = [symbol]
        orders: list[dict[str, Any]] = []
        for sym in symbols[:8]:
            try:
                orders.extend(account_api.fetch_open_orders(key, secret, sym))
            except (ValueError, RuntimeError):
                continue
        orders.sort(key=lambda o: o.get("ts") or 0, reverse=True)
        data["exchange_open_orders"] = orders
        data["exchange_open_orders_count"] = len(orders)
        data["exchange_open_orders_symbols"] = symbols
        data["exchange_open_orders_error"] = None
        if not data.get("is_paper"):
            data["open_orders"] = len(orders)
    except (ValueError, RuntimeError) as exc:
        data["exchange_open_orders"] = []
        data["exchange_open_orders_count"] = 0
        data["exchange_open_orders_error"] = str(exc)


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
        "PAPER mode: open orders and equity are local simulations — not real Binance orders."
        if is_paper
        else None
    )
    _attach_live_balances(data)
    # Enrich last trade / fees from ledger if status file is stale
    try:
        ledger = trade_ledger.list_trades(docker_ops.trades_path(), limit=50)
        summary = ledger.get("summary") or {}
        if not data.get("last_trade"):
            data["last_trade"] = summary.get("last_trade")
        data.setdefault("trade_summary", summary)
        data.setdefault("recent_trades", ledger.get("trades") or [])
        data.setdefault("fees_usdt", float(summary.get("fees_total") or 0.0))
        data.setdefault("trade_count", int(summary.get("count") or 0))
    except OSError:
        pass
    # Session PnL = equity − start (panel was stuck at 0 from unused risk.realized)
    start = float(data.get("starting_equity_usdt") or 0.0)
    equity = float(data.get("equity_usdt") or data.get("equity") or 0.0)
    if start > 0:
        data["session_pnl_usdt"] = equity - start
    mom = data.get("momentum") or {}
    if mom.get("realized_pnl") is not None:
        data["realized_pnl_usdt"] = float(mom.get("realized_pnl") or 0.0)
    data.setdefault("equity_label", "Equity" if not is_paper else "Paper equity (simulated)")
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


@app.get("/api/orders")
async def api_orders(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    """Live open orders from Binance for the configured SYMBOL."""
    path = docker_ops.env_path()
    full = env_file.read_env(path)
    key, secret = _api_keys()
    symbol = str(full.get("SYMBOL") or "BTC/USDT")
    if not key or not secret:
        return {
            "ok": False,
            "keys_ready": False,
            "symbol": symbol,
            "orders": [],
            "count": 0,
            "detail": "Save Binance API keys to load open orders.",
        }
    try:
        orders = account_api.fetch_open_orders(key, secret, symbol)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "ok": True,
        "keys_ready": True,
        "symbol": symbol,
        "orders": orders,
        "count": len(orders),
    }


@app.get("/api/account")
async def api_account(_: None = Depends(auth.require_auth)) -> dict[str, Any]:
    """Real spot free balances when API keys are configured."""
    path = docker_ops.env_path()
    full = env_file.read_env(path)
    key, secret = _api_keys()
    symbol = str(full.get("SYMBOL") or "BTC/USDT")
    if not key or not secret:
        return {
            "ok": False,
            "keys_ready": False,
            "symbol": symbol,
            "detail": "Save Binance API keys to load available balance.",
        }
    try:
        raw = account_api.fetch_spot_balances(key, secret)
        summary = account_api.available_for_symbol(raw, symbol)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "keys_ready": True, "from_api": True, **summary}


@app.get("/api/trades")
async def api_trades(
    limit: int = 80,
    source: str = "auto",
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    """Trade history: local bot ledger and/or Binance myTrades when keys present.

    source=auto → live mode + keys uses Binance; otherwise local ledger.
    source=local|binance|both force the source.
    """
    path = docker_ops.env_path()
    full = env_file.read_env(path)
    # Prefer live bot primary symbol from status (hot multi may differ from .env SYMBOL)
    paper = (full.get("PAPER") or "true").lower() in {"true", "1", "yes", "on"}
    key, secret = _api_keys()
    keys_ready = bool(key and secret)
    src = (source or "auto").strip().lower()
    lim = max(1, min(int(limit), 200))

    # Resolve multi-pair symbols from status.json
    trade_symbols: list[str] = []
    try:
        st_path = docker_ops.status_path()
        if st_path.exists():
            st = json.loads(st_path.read_text(encoding="utf-8"))
            primary = str(st.get("symbol") or "").strip()
            if primary:
                trade_symbols.append(primary)
            for row in (st.get("smart_grid") or {}).get("pairs") or []:
                sym = str((row or {}).get("symbol") or "").strip()
                if sym and sym not in trade_symbols:
                    trade_symbols.append(sym)
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    symbol = trade_symbols[0] if trade_symbols else str(full.get("SYMBOL") or "BTC/USDT")
    if symbol not in trade_symbols:
        trade_symbols.insert(0, symbol)
    # Always include env SYMBOL so older XPL fills still show when requested
    env_sym = str(full.get("SYMBOL") or "").strip()
    if env_sym and env_sym not in trade_symbols:
        trade_symbols.append(env_sym)

    local = trade_ledger.list_trades(docker_ops.trades_path(), limit=lim)
    binance_trades: list[dict[str, Any]] = []
    binance_error = None
    want_binance_peek = keys_ready and src in {"auto", "both", "binance"}

    if want_binance_peek:
        try:
            per = max(20, lim // max(1, len(trade_symbols[:5])))
            merged: list[dict[str, Any]] = []
            for sym in trade_symbols[:5]:
                try:
                    merged.extend(
                        account_api.fetch_my_trades(key, secret, sym, limit=per)
                    )
                except (ValueError, RuntimeError):
                    continue
            merged.sort(key=lambda t: float(t.get("ts") or 0), reverse=True)
            binance_trades = merged[:lim]
        except (ValueError, RuntimeError) as exc:
            binance_error = str(exc)

    if src == "binance":
        trades = binance_trades
        primary = "binance"
    elif src == "local":
        trades = local.get("trades") or []
        primary = "local"
    elif src == "both":
        trades = sorted(
            [*(local.get("trades") or []), *binance_trades],
            key=lambda t: float(t.get("ts") or 0),
            reverse=True,
        )[:lim]
        primary = "both"
    else:
        # auto: live → binance if available else local; paper → local (binance as api_trades)
        if not paper and binance_trades:
            trades = binance_trades
            primary = "binance"
        else:
            trades = local.get("trades") or []
            primary = "local"

    return {
        "ok": True,
        "primary": primary,
        "symbol": symbol,
        "symbols": trade_symbols[:8],
        "is_paper": paper,
        "keys_ready": keys_ready,
        "count": len(trades),
        "trades": trades,
        "last_trade": trades[0] if trades else None,
        "summary": trade_ledger.summarize(trades),
        "local": local,
        "api_trades": binance_trades,
        "api_error": binance_error,
        "labels": {
            "local": "Bot ledger (paper/sim fills)" if paper else "Bot ledger",
            "binance": "Binance myTrades (API)",
        },
    }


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
    current = env_file.read_env(path)
    if not body.paper:
        _require_live_allowed(path, confirm_live=body.confirm_live)
        if (current.get("MARKET_SOURCE") or "").strip().lower() == "alpha":
            raise HTTPException(
                status_code=400,
                detail=(
                    "Cannot enable LIVE while MARKET_SOURCE=alpha. "
                    "Official Binance Alpha API is market-data only — API keys cannot place Alpha venue orders. "
                    "Stay in paper on Alpha, or switch to a Spot pair for live."
                ),
            )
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
    source: str = "spot",
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    """source=spot → exchangeInfo pairs; source=alpha → Binance Alpha program token list."""
    src = (source or "spot").strip().lower()
    query = q.strip().upper().replace("-", "/").replace("_", "/")
    quote_f = quote.strip().upper()
    lim = max(1, min(limit, 200))

    if src == "alpha":
        try:
            tokens = alpha_markets.list_alpha_tokens(force=refresh, include_offline=False)
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        filtered: list[dict[str, Any]] = []
        for p in tokens:
            if quote_f and p["quote"] != quote_f:
                continue
            if query:
                hay = (
                    f"{p['symbol']} {p['name']} {p['alpha_id']} {p['alpha_trade_symbol']} "
                    f"{p['base']} {p.get('cex_coin_name') or ''} {p.get('chain') or ''}"
                )
                if query.replace("/", "") not in hay.upper().replace("/", ""):
                    continue
            filtered.append(p)
            if len(filtered) >= lim:
                break
        return {
            "source": "alpha",
            "count": len(filtered),
            "total": len(tokens),
            "pairs": filtered,
            "note": (
                "Binance Alpha program tokens (live fetch). Paper uses Alpha prices. "
                "Live Alpha-venue trading (ALPHA_<id>USDT) is not supported by this spot grid bot yet; "
                "live only if the token later lists on regular spot."
            ),
        }

    try:
        pairs = markets.list_spot_pairs(force=refresh, trading_only=trading_only)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"Binance markets unavailable: {exc}") from exc

    filtered = []
    for p in pairs:
        if quote_f and p["quote"] != quote_f:
            continue
        if query:
            hay = f"{p['symbol']} {p['binance']} {p['base']} {p['quote']}"
            if query.replace("/", "") not in hay.replace("/", ""):
                continue
        filtered.append(p)
        if len(filtered) >= lim:
            break
    return {"source": "spot", "count": len(filtered), "total": len(pairs), "pairs": filtered}


@app.get("/api/orderbook")
async def api_orderbook(
    symbol: str,
    source: str = "spot",
    limit: int = 20,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    """Live bids/asks for the right-side monitor (spot depth or Alpha fullDepth)."""
    try:
        book = orderbook.fetch_orderbook(symbol, source=source, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    max_spread = 0.001
    book["within_volume_gen_spread"] = orderbook.spread_within_limit(book, max_spread)
    book["volume_gen_max_spread_pct"] = max_spread
    return book


@app.post("/api/bot/volume-gen")
async def api_volume_gen(
    body: VolumeGenBody,
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    """Enable/disable tight-spread volume helper. Paper by default; live needs keys+confirm elsewhere."""
    path = docker_ops.env_path()
    current = env_file.read_env(path)
    paper_now = (current.get("PAPER") or "true").lower() in {"true", "1", "yes", "on"}

    side = (body.side_mode or "alternate").strip().lower()
    if side not in {"buy", "sell", "alternate"}:
        raise HTTPException(status_code=400, detail="side_mode must be buy, sell, or alternate")

    if body.enabled and not body.acknowledge_risk:
        raise HTTPException(
            status_code=400,
            detail=(
                "acknowledge_risk required — volume generation can violate exchange ToS if abused. "
                "Fee-only round-trip: when spread ≤ limit and the same size is on best bid AND ask, "
                "buy+sell near-instantly against the book. Residual risk: partial fills, latency, "
                "tiny spread loss."
            ),
        )

    market_source = (body.market_source or current.get("MARKET_SOURCE") or "spot").strip().lower()
    symbol = (body.symbol or current.get("SYMBOL") or "").strip()
    forced_paper = False
    warning_extra = None

    if body.enabled and market_source == "alpha" and not paper_now:
        # Official Alpha API cannot place orders with API keys — force paper.
        forced_paper = True
        paper_now = True
        warning_extra = (
            "Forced PAPER for Alpha volume-gen: live Alpha venue orders are not "
            "available via API keys (market-data only)."
        )

    if body.enabled and not paper_now:
        status = env_file.secrets_status(path)
        if not status["keys_ready"]:
            raise HTTPException(
                status_code=400,
                detail="Live volume-gen requires API keys. Switch to paper or save keys first.",
            )

    updates: dict[str, str] = {
        "STRATEGY": "volume_gen" if body.enabled else "grid",
        "VOLUME_GEN": "true" if body.enabled else "false",
        "VOLUME_GEN_MAX_SPREAD_PCT": str(body.max_spread_pct),
        "VOLUME_GEN_MIN_INTERVAL_SEC": str(body.min_interval_sec),
        "VOLUME_GEN_SIDE_MODE": side,
        "POLL_INTERVAL_SEC": "3" if body.enabled else current.get("POLL_INTERVAL_SEC", "5"),
    }
    if body.order_size:
        updates["VOLUME_GEN_ORDER_SIZE"] = body.order_size
        updates["ORDER_SIZE"] = body.order_size
    if body.market_source:
        updates["MARKET_SOURCE"] = market_source
    if body.symbol:
        updates["SYMBOL"] = symbol
    if forced_paper:
        updates["PAPER"] = "true"
    elif "PAPER" not in current:
        updates["PAPER"] = "true"

    try:
        values = env_file.update_env(path, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    restart_result = docker_ops.restart_bot() if body.restart else None
    return {
        "ok": True,
        "enabled": body.enabled,
        "paper": paper_now,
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
        "warning": (
            (
                warning_extra + " "
                if warning_extra
                else ""
            )
            + "Volume generator is opt-in fee-only round-trip: requires spread ≤ "
            f"{body.max_spread_pct}% and the same size on best bid+ask, then buy+sell "
            "near-instantly (external liquidity). Rate-limited. Residual: partial fills / latency. "
            "Paper simulates both legs; live uses real funds. Do not abuse for wash-looking volume."
        ),
    }


@app.get("/api/ticker")
async def api_ticker(
    symbol: str,
    source: str = "spot",
    _: None = Depends(auth.require_auth),
) -> dict[str, Any]:
    src = (source or "spot").strip().lower()
    try:
        if src == "alpha":
            tok = alpha_markets.find_alpha_token(symbol)
            if not tok:
                raise ValueError(f"Unknown Alpha token: {symbol}")
            try:
                price = alpha_markets.fetch_alpha_ticker_price(tok["alpha_trade_symbol"])
            except RuntimeError:
                price = float(tok["price"] or 0)
            if price <= 0:
                raise RuntimeError("Alpha price unavailable")
            lower, upper = markets.suggest_grid(price)
            return {
                "source": "alpha",
                "symbol": tok["symbol"],
                "alpha_id": tok["alpha_id"],
                "alpha_trade_symbol": tok["alpha_trade_symbol"],
                "name": tok["name"],
                "price": price,
                "suggest_lower": lower,
                "suggest_upper": upper,
                "listing_cex": tok["listing_cex"],
            }
        sym = markets.normalize_ccxt_symbol(symbol)
        price = markets.fetch_last_price(sym)
        lower, upper = markets.suggest_grid(price)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "source": "spot",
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
    path = docker_ops.env_path()
    current = env_file.read_env(path)
    paper_now = (current.get("PAPER") or "true").lower() in {"true", "1", "yes", "on"}
    src = (body.source or "spot").strip().lower()
    note = None
    forced_paper = False
    effective_source = src
    pair_meta: dict[str, Any] | None = None
    alpha_meta: dict[str, Any] | None = None

    if src == "alpha":
        alpha_meta = alpha_markets.find_alpha_token(body.symbol)
        if not alpha_meta:
            raise HTTPException(status_code=400, detail=f"Unknown Binance Alpha token: {body.symbol}")
        if alpha_meta.get("offline"):
            raise HTTPException(status_code=400, detail=f"{alpha_meta['symbol']} is offline on Alpha")
        # Live Alpha venue not available via API keys (official Alpha API = market data only).
        # Graduated tokens can trade live on Spot; otherwise force paper.
        if not paper_now:
            cex = alpha_meta.get("cex_coin_name") or ""
            if alpha_meta.get("listing_cex") and cex and markets.pair_exists(
                f"{cex}/USDT", require_trading=True
            ):
                sym = f"{cex}/USDT"
                try:
                    price = markets.fetch_last_price(sym)
                except RuntimeError as exc:
                    raise HTTPException(status_code=502, detail=str(exc)) from exc
                note = f"Graduated Alpha token — using spot {sym}"
                effective_source = "spot"
            else:
                forced_paper = True
                paper_now = True
                sym = alpha_meta["symbol"]
                try:
                    price = alpha_markets.fetch_alpha_ticker_price(alpha_meta["alpha_trade_symbol"])
                except RuntimeError:
                    price = float(alpha_meta.get("price") or 0)
                if price <= 0:
                    raise HTTPException(status_code=502, detail="Alpha price unavailable")
                note = (
                    f"Forced PAPER on Alpha {alpha_meta['name']} "
                    f"({alpha_meta['alpha_id']} / {alpha_meta['alpha_trade_symbol']}). "
                    "Live Alpha venue orders are not available via API keys — "
                    "official Alpha API is market-data only."
                )
        else:
            sym = alpha_meta["symbol"]
            try:
                price = alpha_markets.fetch_alpha_ticker_price(alpha_meta["alpha_trade_symbol"])
            except RuntimeError:
                price = float(alpha_meta.get("price") or 0)
            if price <= 0:
                raise HTTPException(status_code=502, detail="Alpha price unavailable")
            note = (
                f"Paper on Binance Alpha token {alpha_meta['name']} "
                f"({alpha_meta['alpha_id']} / {alpha_meta['alpha_trade_symbol']}). "
                "Not live Alpha-venue orders."
            )
    else:
        try:
            sym = markets.normalize_ccxt_symbol(body.symbol)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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

        if pair_meta and not pair_meta.get("tradable"):
            note = (
                f"{sym} is {pair_meta.get('status')} on Binance spot — paper simulation only "
                "(not live-tradable)."
            )

    updates: dict[str, str] = {
        "SYMBOL": sym,
        "MARKET_SOURCE": "alpha" if effective_source == "alpha" else "spot",
    }
    want_mm = (body.strategy or "market_maker").strip().lower() in {
        "market_maker",
        "mm",
        "as",
    }
    if forced_paper:
        updates["PAPER"] = "true"
    elif src == "spot" and want_mm:
        # Live-first MM path for tradable spot
        if not paper_now or body.confirm_live:
            _require_live_allowed(path, confirm_live=True)
            updates["PAPER"] = "false"
            updates["STRATEGY"] = "market_maker"
            updates["VOLUME_GEN"] = "false"
        else:
            updates["PAPER"] = "true"
    elif "PAPER" not in current:
        updates["PAPER"] = "false" if want_mm and src == "spot" else "true"

    if body.ORDER_SIZE:
        updates["ORDER_SIZE"] = body.ORDER_SIZE
        updates["MM_ORDER_SIZE"] = body.ORDER_SIZE
    elif price < 1:
        # ~$45–50 top-of-book notional; bot scales buys to ~95% free quote
        notional_target = 48.0
        sz = max(5.0 / price, notional_target / price)
        updates["ORDER_SIZE"] = str(int(sz)) if sz >= 10 else f"{sz:.4f}"
        updates["MM_ORDER_SIZE"] = updates["ORDER_SIZE"]
        updates["MM_QUOTE_LEVELS"] = updates.get("MM_QUOTE_LEVELS") or "3"
    elif src == "alpha":
        updates["ORDER_SIZE"] = "10"

    order_size = float(
        updates.get("ORDER_SIZE") or body.ORDER_SIZE or current.get("ORDER_SIZE") or "0.0001"
    )
    if body.MAX_POSITION:
        updates["MAX_POSITION"] = body.MAX_POSITION
        updates["MM_MAX_INVENTORY"] = body.MAX_POSITION
    else:
        # Allow nearly full book in base (~95% of ~100 USDT equity)
        max_inv = max(order_size * 3, (95.0 / price) if price > 0 else order_size * 3)
        updates["MAX_POSITION"] = str(int(max_inv))
        updates["MM_MAX_INVENTORY"] = updates["MAX_POSITION"]

    if body.GRID_LOWER and body.GRID_UPPER:
        updates["GRID_LOWER"] = body.GRID_LOWER
        updates["GRID_UPPER"] = body.GRID_UPPER
    elif body.auto_grid:
        lower, upper = markets.suggest_grid(price)
        updates["GRID_LOWER"] = str(lower)
        updates["GRID_UPPER"] = str(upper)

    if updates.get("PAPER") == "true" or (
        paper_now and updates.get("PAPER") != "false"
    ):
        updates["PAPER_START_PRICE"] = str(price)
        if src == "alpha":
            cur_q = (current.get("PAPER_QUOTE_BALANCE") or "").strip()
            if cur_q in {"", "1000"}:
                updates["PAPER_QUOTE_BALANCE"] = "100"

    try:
        values = env_file.update_env(path, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    restart_result = docker_ops.restart_bot()
    paper_out = (values.get("PAPER") or ("true" if paper_now else "false")).lower() in {
        "true",
        "1",
        "yes",
        "on",
    }
    return {
        "ok": restart_result.ok,
        "source": effective_source,
        "symbol": sym,
        "price": price,
        "values": values,
        "stdout": restart_result.stdout,
        "stderr": restart_result.stderr,
        "container_running": docker_ops.container_running(),
        "paper": paper_out,
        "market_status": (pair_meta or alpha_meta or {}).get("status"),
        "alpha_id": (alpha_meta or {}).get("alpha_id"),
        "alpha_trade_symbol": (alpha_meta or {}).get("alpha_trade_symbol"),
        "tradable": bool((pair_meta or {}).get("tradable")) if src == "spot" else False,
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

