"""Admin panel live WebSocket hub — push updates instead of page auto-refresh."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from spot_ta_bot.admin.deps import PASSWORD, SESSION_COOKIE, current_status
from spot_ta_bot.modules.security_failure.auth import get_session, timing_safe_password_check


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


ADMIN_WS_ENABLED = _env_bool("ADMIN_WS_ENABLED", True)
ADMIN_WS_PATH = (os.getenv("ADMIN_WS_PATH") or "/ws/admin").strip() or "/ws/admin"
ADMIN_PUBLIC_WS_URL = (os.getenv("ADMIN_PUBLIC_WS_URL") or "").strip()
ADMIN_WS_PUSH_SEC = max(1.0, float(os.getenv("ADMIN_WS_PUSH_SEC") or 3.0))


def live_config_for_ui() -> dict[str, Any]:
    return {
        "ws_enabled": ADMIN_WS_ENABLED,
        "ws_path": ADMIN_WS_PATH,
        "ws_public_url": ADMIN_PUBLIC_WS_URL or None,
        "ws_push_sec": ADMIN_WS_PUSH_SEC,
        "auto_refresh_default": False,
        "note": "WebSocket push replaces full-page auto-refresh; charts refresh on closed-candle events or Recompute.",
    }


class AdminWsHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._last_candle_key: str | None = None

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def accept(self, ws: WebSocket) -> None:
        await ws.accept()

    async def register(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    def authenticate(self, ws: WebSocket, payload: dict[str, Any] | None = None) -> bool:
        """Accept session cookie or password in first auth message / query."""
        cookie = ws.cookies.get(SESSION_COOKIE)
        if get_session(cookie) is not None:
            return True
        q = ws.query_params
        token = q.get("session") or q.get("token")
        if token and get_session(token) is not None:
            return True
        pwd = (payload or {}).get("password") or q.get("password")
        if pwd and timing_safe_password_check(str(pwd), PASSWORD):
            return True
        return False

    def status_snapshot(self) -> dict[str, Any]:
        st = current_status()
        capital = st.get("capital") or {}
        overview = st.get("account_overview") or {}
        analysis = st.get("analysis") or {}
        reg = analysis.get("regression") or {}
        signal = st.get("signal") or {}
        multi = st.get("multi_pair") or {}
        return {
            "type": "status",
            "ts": time.time(),
            "running": bool(st.get("running")),
            "trading_mode": st.get("trading_mode"),
            "symbol": st.get("symbol") or st.get("primary_symbol"),
            "equity_usdt": capital.get("equity_usdt") or overview.get("current_equity_usdt"),
            "available_balance_usdt": overview.get("available_balance_usdt"),
            "active_positions": overview.get("active_positions"),
            "allow_trade": bool(st.get("allow_trade")),
            "signal_action": signal.get("action") or (signal.get("decision") or {}).get("action"),
            "signal_score": signal.get("score") or (signal.get("decision") or {}).get("score"),
            "multi_pair_reason": multi.get("reason"),
            "regression": {
                "classification": reg.get("classification") or (reg.get("trend_analysis") or {}).get("classification"),
                "trend": reg.get("trend"),
                "r_squared": reg.get("r_squared"),
                "ready": reg.get("ready"),
                "channel_signals": (reg.get("channel_signals") or {}).get("active_codes")
                or (reg.get("channel_signals") or {}).get("buy_candidates"),
            },
            "clients": self.client_count,
        }

    def _candle_event(self, snap: dict[str, Any]) -> dict[str, Any] | None:
        st = current_status()
        kline = st.get("kline") or st.get("last_closed_candle") or {}
        key = f"{snap.get('symbol')}|{kline.get('interval') or st.get('kline_interval')}|{kline.get('ts') or kline.get('close_time') or st.get('last_closed_ts')}"
        if key and key != self._last_candle_key and (kline or st.get("last_closed_ts")):
            prev = self._last_candle_key
            self._last_candle_key = key
            if prev is not None:
                return {
                    "type": "refresh",
                    "soft": True,
                    "event": "candle_closed",
                    "symbol": snap.get("symbol"),
                    "ts": time.time(),
                }
        return None

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        async with self._lock:
            clients = list(self._clients)
        for ws in clients:
            try:
                if ws.client_state != WebSocketState.CONNECTED:
                    dead.append(ws)
                    continue
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            await self.disconnect(ws)

    async def push_loop(self) -> None:
        while True:
            try:
                if self.client_count:
                    snap = self.status_snapshot()
                    await self.broadcast(snap)
                    evt = self._candle_event(snap)
                    if evt:
                        await self.broadcast(evt)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(ADMIN_WS_PUSH_SEC)

    def ensure_push_loop(self) -> None:
        if not ADMIN_WS_ENABLED:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._task is None or self._task.done():
            self._task = loop.create_task(self.push_loop(), name="admin-ws-push")


hub = AdminWsHub()


async def admin_ws_endpoint(websocket: WebSocket) -> None:
    if not ADMIN_WS_ENABLED:
        await websocket.close(code=1008)
        return
    # Accept the socket first, but only register for broadcasts after auth succeeds.
    await hub.accept(websocket)
    authenticated = hub.authenticate(websocket, None)
    try:
        if not authenticated:
            try:
                first = await asyncio.wait_for(websocket.receive_json(), timeout=8.0)
            except Exception:  # noqa: BLE001
                await websocket.send_json({"type": "error", "detail": "auth_required"})
                await websocket.close(code=1008)
                return
            if not isinstance(first, dict) or first.get("type") != "auth" or not hub.authenticate(websocket, first):
                await websocket.send_json({"type": "error", "detail": "invalid_password"})
                await websocket.close(code=1008)
                return
            authenticated = True
        await hub.register(websocket)
        hub.ensure_push_loop()
        await websocket.send_json({"type": "hello", "ok": True, "config": live_config_for_ui()})
        await websocket.send_json(hub.status_snapshot())
        while True:
            msg = await websocket.receive_json()
            if not isinstance(msg, dict):
                continue
            mtype = msg.get("type")
            if mtype in {"ping", "heartbeat"}:
                await websocket.send_json({"type": "pong", "ts": time.time()})
            elif mtype == "subscribe":
                await websocket.send_json({"type": "subscribed", "channels": msg.get("channels") or ["status"]})
            elif mtype == "auth":
                await websocket.send_json({"type": "hello", "ok": True, "config": live_config_for_ui()})
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        await hub.disconnect(websocket)
