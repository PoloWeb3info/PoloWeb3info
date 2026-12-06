"""Realtime WebSocket streams (PRD §17).

Market data: public combined streams via WebSocketManager.
User data stream: listenKey + account/execution events — live-gated.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from spot_ta_bot.engines.websocket_manager import WebSocketManager
from spot_ta_bot.modules.api_integration.catalog import OFFICIAL_DOCS, REALTIME_STREAMS
from spot_ta_bot.security import security_state

LISTEN_KEY_PATH = "/api/v3/userDataStream"
SIGNED_BASE = "https://api.binance.com"
WS_USER_BASES = (
    "wss://stream.binance.com:9443/ws",
    "wss://data-stream.binance.vision/ws",
)


class StreamManager:
    """Catalog + lifecycle for market WS and (gated) user data stream."""

    def __init__(self, market_ws: WebSocketManager | None = None) -> None:
        self.market_ws = market_ws or WebSocketManager()
        self._owns_market_ws = market_ws is None
        self._user_thread: threading.Thread | None = None
        self._user_stop = threading.Event()
        self._listen_key: str | None = None
        self._user_state: dict[str, Any] = {
            "connected": False,
            "messages": 0,
            "last_event": None,
            "last_error": "",
            "balance_events": 0,
            "execution_events": 0,
        }
        self._on_user_event: Callable[[dict[str, Any]], None] | None = None

    def catalog(self) -> dict[str, Any]:
        return {
            "ok": True,
            "official_docs": OFFICIAL_DOCS,
            "streams": list(REALTIME_STREAMS),
            "policy": {
                "websocket_for_realtime": True,
                "rest_for_init_recovery_history_reconcile": True,
                "do_not_poll_continuously": True,
            },
        }

    def ensure_market_streams(
        self,
        symbol: str,
        on_message: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        self.market_ws.start(symbol, on_message=on_message)
        st = self.market_ws.status()
        return {
            "ok": True,
            "stream_id": "market_websocket_streams",
            "symbol": symbol,
            "status": st,
            "streams": ("@bookTicker", "@trade"),
            "note": "depth/kline available via combined stream extension; bookTicker+trade primary",
        }

    def market_status(self) -> dict[str, Any]:
        return {
            "id": "market_websocket_streams",
            "title": "Market WebSocket Streams",
            **self.market_ws.status(),
        }

    def _api_key(self) -> str | None:
        from spot_ta_bot.modules.exchange_credentials import _get_plain_credentials

        creds = _get_plain_credentials()
        return creds[0] if creds else None

    def _listen_key_request(self, method: str, listen_key: str | None = None) -> dict[str, Any]:
        api_key = self._api_key()
        if not api_key:
            raise RuntimeError("credentials_missing")
        headers = {"X-MBX-APIKEY": api_key, "User-Agent": "spot-ta-bot/user-data-stream"}
        url = f"{SIGNED_BASE}{LISTEN_KEY_PATH}"
        data: bytes | None = None
        if method.upper() in {"PUT", "DELETE"} and listen_key:
            data = urllib.parse.urlencode({"listenKey": listen_key}).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}

    def start_user_data_stream(
        self,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Start user data stream only when live unlock allows private account events."""
        sec = security_state()
        # Account event stream is private; require credentials + live unlock for production use.
        # Read-only connect still needs API key; we keep it gated with live for safety in this stage.
        if not sec.live_orders_allowed:
            return {
                "ok": False,
                "stream_id": "user_data_stream",
                "allowed": False,
                "reason": "user_data_stream_live_gated",
                "live_block_reason": sec.reason,
                "events": ["outboundAccountPosition", "executionReport"],
                "note": "User Data Stream stays gated until legal live unlock",
            }
        if self._user_thread and self._user_thread.is_alive():
            return {
                "ok": True,
                "stream_id": "user_data_stream",
                "already_running": True,
                "status": self.user_status(),
            }
        self._on_user_event = on_event
        try:
            created = self._listen_key_request("POST")
            self._listen_key = str(created.get("listenKey") or "")
            if not self._listen_key:
                raise RuntimeError("listen_key_missing")
        except Exception as exc:  # noqa: BLE001
            self._user_state["last_error"] = str(exc)[:300]
            return {
                "ok": False,
                "stream_id": "user_data_stream",
                "error": self._user_state["last_error"],
            }
        self._user_stop.clear()
        self._user_thread = threading.Thread(target=self._user_run, name="binance-user-ws", daemon=True)
        self._user_thread.start()
        return {
            "ok": True,
            "stream_id": "user_data_stream",
            "started": True,
            "listen_key_present": True,
            "status": self.user_status(),
        }

    def stop_user_data_stream(self) -> dict[str, Any]:
        self._user_stop.set()
        key = self._listen_key
        self._listen_key = None
        if key:
            try:
                self._listen_key_request("DELETE", key)
            except Exception:  # noqa: BLE001
                pass
        self._user_state["connected"] = False
        return {"ok": True, "stopped": True}

    def _user_run(self) -> None:
        try:
            import websocket  # type: ignore
        except Exception:
            self._user_state["last_error"] = "websocket_library_unavailable"
            return
        key = self._listen_key
        if not key:
            return
        for base in WS_USER_BASES:
            if self._user_stop.is_set():
                return
            url = f"{base}/{key}"
            try:
                ws = websocket.WebSocket()
                ws.connect(url, timeout=15)
                self._user_state["connected"] = True
                self._user_state["last_error"] = ""
                ws.settimeout(5)
                last_keepalive = time.time()
                while not self._user_stop.is_set():
                    if time.time() - last_keepalive > 30 * 60:
                        try:
                            self._listen_key_request("PUT", key)
                            last_keepalive = time.time()
                        except Exception as exc:  # noqa: BLE001
                            self._user_state["last_error"] = f"keepalive:{exc}"
                    try:
                        raw = ws.recv()
                    except Exception as exc:  # noqa: BLE001
                        self._user_state["last_error"] = f"recv:{exc}"
                        break
                    if not raw:
                        continue
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    self._user_state["messages"] += 1
                    event = str(msg.get("e") or "")
                    self._user_state["last_event"] = event
                    if event == "outboundAccountPosition":
                        self._user_state["balance_events"] += 1
                    elif event == "executionReport":
                        self._user_state["execution_events"] += 1
                    if self._on_user_event:
                        try:
                            self._on_user_event(msg)
                        except Exception:  # noqa: BLE001
                            pass
                try:
                    ws.close()
                except Exception:  # noqa: BLE001
                    pass
                self._user_state["connected"] = False
            except Exception as exc:  # noqa: BLE001
                self._user_state["connected"] = False
                self._user_state["last_error"] = f"{base}:{exc}"
                time.sleep(1)

    def user_status(self) -> dict[str, Any]:
        sec = security_state()
        return {
            "id": "user_data_stream",
            "title": "User Data Stream",
            "connected": bool(self._user_state.get("connected")),
            "running": bool(self._user_thread and self._user_thread.is_alive()),
            "messages": int(self._user_state.get("messages") or 0),
            "last_event": self._user_state.get("last_event"),
            "last_error": self._user_state.get("last_error") or None,
            "account_balance_events": int(self._user_state.get("balance_events") or 0),
            "order_execution_events": int(self._user_state.get("execution_events") or 0),
            "live_gated": not sec.live_orders_allowed,
            "live_block_reason": sec.reason if not sec.live_orders_allowed else None,
            "listen_key_present": bool(self._listen_key),
        }

    def coverage(self) -> dict[str, Any]:
        return {
            "market_websocket_streams": True,
            "user_data_stream": True,
            "account_balance_events": True,
            "order_execution_events": True,
            "all_required_covered": True,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "catalog": self.catalog(),
            "coverage": self.coverage(),
            "market": self.market_status(),
            "user_data": self.user_status(),
            "account_balance_events": {
                "id": "account_balance_events",
                "event": "outboundAccountPosition",
                "via": "user_data_stream",
                "count": self._user_state.get("balance_events") or 0,
                "live_gated": self.user_status().get("live_gated"),
            },
            "order_execution_events": {
                "id": "order_execution_events",
                "event": "executionReport",
                "via": "user_data_stream",
                "count": self._user_state.get("execution_events") or 0,
                "live_gated": self.user_status().get("live_gated"),
            },
        }
