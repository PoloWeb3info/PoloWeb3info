"""Admin panel live WebSocket hub — push updates instead of page auto-refresh.

Reads push settings from ENV (ADMIN_WS_* preferred; PUSHER_* aliases supported
for the same values users add to .env.ta).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from spot_ta_bot.admin.deps import PASSWORD, SESSION_COOKIE, current_status
from spot_ta_bot.admin.pusher_fanout import pusher_config, trigger_event_async
from spot_ta_bot.modules.security_failure.auth import get_session, timing_safe_password_check


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_first(*names: str, default: str = "") -> str:
    for name in names:
        raw = os.getenv(name)
        if raw is not None and str(raw).strip() != "":
            return str(raw).strip()
    return default


def ws_settings() -> dict[str, Any]:
    """Live-read ENV so .env.ta values apply after container recreate."""
    enabled = _env_bool("ADMIN_WS_ENABLED", _env_bool("PUSHER_ENABLED", True))
    path = _env_first("ADMIN_WS_PATH", "PUSHER_WS_PATH", "PUSHER_PATH", default="/ws/admin") or "/ws/admin"
    if not path.startswith("/"):
        path = "/" + path
    public = _env_first("ADMIN_PUBLIC_WS_URL", "PUSHER_WS_URL", "PUSHER_URL", "PUSHER_PUBLIC_WS_URL", default="")
    # Super-fast default 1s; allow down to 0.25s via ENV.
    push_raw = _env_first("ADMIN_WS_PUSH_SEC", "PUSHER_PUSH_SEC", "ADMIN_WS_INTERVAL_SEC", default="1")
    try:
        push_sec = float(push_raw)
    except ValueError:
        push_sec = 1.0
    push_sec = max(0.25, min(push_sec, 30.0))
    pusher = pusher_config(public=True)
    return {
        "ws_enabled": enabled,
        "ws_path": path,
        "ws_public_url": public or None,
        "ws_push_sec": push_sec,
        "auto_refresh_default": False,
        "positions_channel": True,
        "pusher": {
            "configured": bool(pusher.get("configured")),
            "enabled": bool(pusher.get("enabled")),
            "cluster": pusher.get("cluster"),
            "channel": pusher.get("channel"),
            # Public key only (never secret) — UI may show fanout status.
            "key": pusher.get("key"),
            "primary": "native_ws",
        },
        "env_keys": [
            "ADMIN_WS_ENABLED",
            "ADMIN_WS_PATH",
            "ADMIN_PUBLIC_WS_URL",
            "ADMIN_WS_PUSH_SEC",
            "PUSHER_APP_ID",
            "PUSHER_KEY",
            "PUSHER_SECRET",
            "PUSHER_CLUSTER",
            "PUSHER_CHANNEL",
        ],
        "note": "Native /ws/admin is primary (no auto-refresh). Optional Pusher fanout when PUSHER_* is set.",
    }


def live_config_for_ui() -> dict[str, Any]:
    return ws_settings()


# Path used by FastAPI route decorator (import-time). Prefer ADMIN_WS_PATH / PUSHER_WS_PATH.
ADMIN_WS_PATH = ws_settings()["ws_path"]
ADMIN_WS_ENABLED = bool(ws_settings()["ws_enabled"])
ADMIN_PUBLIC_WS_URL = ws_settings().get("ws_public_url") or ""
ADMIN_WS_PUSH_SEC = float(ws_settings()["ws_push_sec"])


def _positions_payload() -> dict[str, Any]:
    """Compact open-position book for realtime admin (all pairs)."""
    try:
        from spot_ta_bot.modules.trade_management import TradeManagementConfig, TradeManagementEngine

        snap = TradeManagementEngine(TradeManagementConfig()).snapshot()
    except Exception:  # noqa: BLE001
        st = current_status()
        overview = st.get("account_overview") or {}
        analytics = st.get("analytics") or {}
        return {
            "open_positions": analytics.get("open_positions") or [],
            "pending_orders": [],
            "counts": {
                "open_positions": overview.get("active_positions") or 0,
                "pending_orders": 0,
            },
        }
    return {
        "open_positions": snap.get("open_positions") or [],
        "pending_orders": snap.get("pending_orders") or [],
        "counts": snap.get("counts") or {},
        "settle_summary": snap.get("settle_summary") or {},
    }


def _fingerprint(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class AdminWsHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._last_candle_key: str | None = None
        self._last_pos_fp: str | None = None
        self._last_status_fp: str | None = None
        self._pusher_tick: int = 0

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
        book = _positions_payload()
        settings = ws_settings()
        return {
            "type": "status",
            "ts": time.time(),
            "running": bool(st.get("running")),
            "trading_mode": st.get("trading_mode"),
            "symbol": st.get("symbol") or st.get("primary_symbol"),
            "equity_usdt": capital.get("equity_usdt") or overview.get("current_equity_usdt"),
            "available_balance_usdt": overview.get("available_balance_usdt"),
            "active_positions": book.get("counts", {}).get("open_positions")
            if book.get("counts")
            else overview.get("active_positions"),
            "allow_trade": bool(st.get("allow_trade")),
            "signal_action": signal.get("action") or (signal.get("decision") or {}).get("action"),
            "signal_score": signal.get("score") or (signal.get("decision") or {}).get("score"),
            "multi_pair_reason": multi.get("reason"),
            "open_positions": book.get("open_positions") or [],
            "pending_orders": book.get("pending_orders") or [],
            "counts": book.get("counts") or {},
            "settle_summary": book.get("settle_summary") or {},
            "regression": {
                "classification": reg.get("classification")
                or (reg.get("trend_analysis") or {}).get("classification"),
                "trend": reg.get("trend"),
                "r_squared": reg.get("r_squared"),
                "ready": reg.get("ready"),
                "channel_signals": (reg.get("channel_signals") or {}).get("active_codes")
                or (reg.get("channel_signals") or {}).get("buy_candidates"),
            },
            "ws": {
                "push_sec": settings["ws_push_sec"],
                "path": settings["ws_path"],
                "public_url": settings["ws_public_url"],
            },
            "clients": self.client_count,
        }

    def _candle_event(self, snap: dict[str, Any]) -> dict[str, Any] | None:
        st = current_status()
        kline = st.get("kline") or st.get("last_closed_candle") or {}
        key = (
            f"{snap.get('symbol')}|"
            f"{kline.get('interval') or st.get('kline_interval')}|"
            f"{kline.get('ts') or kline.get('close_time') or st.get('last_closed_ts')}"
        )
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

    def _positions_event(self, snap: dict[str, Any]) -> dict[str, Any] | None:
        book = {
            "open_positions": snap.get("open_positions") or [],
            "pending_orders": snap.get("pending_orders") or [],
            "counts": snap.get("counts") or {},
        }
        fp = _fingerprint(book)
        changed = fp != self._last_pos_fp
        self._last_pos_fp = fp
        if not changed:
            return None
        return {
            "type": "positions",
            "ts": time.time(),
            "open_positions": book["open_positions"],
            "pending_orders": book["pending_orders"],
            "counts": book["counts"],
            "settle_summary": snap.get("settle_summary") or {},
            "active_positions": (book["counts"] or {}).get("open_positions"),
            "equity_usdt": snap.get("equity_usdt"),
        }

    async def _fanout_pusher(self, message: dict[str, Any]) -> None:
        """Optional third-party fanout — never blocks native clients on failure."""
        cfg = pusher_config(public=True)
        if not cfg.get("enabled"):
            return
        mtype = str(message.get("type") or "event")
        # Compact payload for Pusher size limits (omit huge nested blobs).
        data = {
            "type": mtype,
            "ts": message.get("ts"),
            "trading_mode": message.get("trading_mode"),
            "symbol": message.get("symbol"),
            "equity_usdt": message.get("equity_usdt"),
            "active_positions": message.get("active_positions"),
            "counts": message.get("counts"),
            "open_positions": message.get("open_positions") or [],
            "pending_orders": message.get("pending_orders") or [],
            "allow_trade": message.get("allow_trade"),
            "signal_action": message.get("signal_action"),
            "signal_score": message.get("signal_score"),
            "multi_pair_reason": message.get("multi_pair_reason"),
            "event": message.get("event"),
        }
        try:
            await trigger_event_async(f"admin_{mtype}", data)
        except Exception:  # noqa: BLE001
            pass

    async def broadcast(self, message: dict[str, Any], *, fanout: bool = False) -> None:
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
        if fanout:
            await self._fanout_pusher(message)

    async def push_loop(self) -> None:
        while True:
            settings = ws_settings()
            pusher_on = bool((settings.get("pusher") or {}).get("enabled"))
            if not settings["ws_enabled"] and not pusher_on:
                await asyncio.sleep(1.0)
                continue
            try:
                snap = self.status_snapshot()
                has_clients = bool(settings["ws_enabled"]) and self.client_count > 0
                if has_clients:
                    # Native clients get every tick (super-fast local WS).
                    await self.broadcast(snap, fanout=False)
                # Fanout status to Pusher only when changed (or every ~5 ticks) to stay under rate limits.
                status_fp = _fingerprint(
                    {
                        "equity": snap.get("equity_usdt"),
                        "pos": snap.get("active_positions"),
                        "mode": snap.get("trading_mode"),
                        "signal": snap.get("signal_action"),
                        "score": snap.get("signal_score"),
                        "reason": snap.get("multi_pair_reason"),
                    }
                )
                self._pusher_tick += 1
                status_changed = status_fp != self._last_status_fp
                if status_changed:
                    self._last_status_fp = status_fp
                if pusher_on and (status_changed or self._pusher_tick % 5 == 0):
                    await self._fanout_pusher(snap)
                pos_evt = self._positions_event(snap)
                if pos_evt:
                    if has_clients:
                        await self.broadcast(pos_evt, fanout=False)
                    if pusher_on:
                        await self._fanout_pusher(pos_evt)
                evt = self._candle_event(snap)
                if evt and has_clients:
                    await self.broadcast(evt, fanout=False)
                if evt and pusher_on:
                    await self._fanout_pusher(evt)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(float(settings["ws_push_sec"]))

    def ensure_push_loop(self) -> None:
        settings = ws_settings()
        if not settings["ws_enabled"] and not (settings.get("pusher") or {}).get("enabled"):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._task is None or self._task.done():
            self._task = loop.create_task(self.push_loop(), name="admin-ws-push")


hub = AdminWsHub()


async def admin_ws_endpoint(websocket: WebSocket) -> None:
    settings = ws_settings()
    if not settings["ws_enabled"]:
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
        snap = hub.status_snapshot()
        await websocket.send_json(snap)
        # Always send an initial positions frame so Trade Management paints immediately.
        await websocket.send_json(
            {
                "type": "positions",
                "ts": time.time(),
                "open_positions": snap.get("open_positions") or [],
                "pending_orders": snap.get("pending_orders") or [],
                "counts": snap.get("counts") or {},
                "settle_summary": snap.get("settle_summary") or {},
                "active_positions": snap.get("active_positions"),
                "equity_usdt": snap.get("equity_usdt"),
            }
        )
        while True:
            msg = await websocket.receive_json()
            if not isinstance(msg, dict):
                continue
            mtype = msg.get("type")
            if mtype in {"ping", "heartbeat"}:
                await websocket.send_json({"type": "pong", "ts": time.time()})
            elif mtype == "subscribe":
                await websocket.send_json(
                    {
                        "type": "subscribed",
                        "channels": msg.get("channels") or ["status", "positions", "candle_closed"],
                    }
                )
            elif mtype == "auth":
                await websocket.send_json({"type": "hello", "ok": True, "config": live_config_for_ui()})
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        await hub.disconnect(websocket)
