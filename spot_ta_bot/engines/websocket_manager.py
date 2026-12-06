"""WebSocket Manager (Backend Engine B.2) + PRD §20 reconnection.

Connects to Binance combined stream for trade/bookTicker; reconnects with
backoff on disconnect; falls back to REST snapshots when the socket is unavailable.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.request import urlopen


@dataclass
class WsState:
    connected: bool = False
    url: str = ""
    last_message_ts: float = 0.0
    last_error: str = ""
    messages: int = 0
    reconnects: int = 0
    last_reconnect_ts: float = 0.0
    last_payload: dict[str, Any] = field(default_factory=dict)


class WebSocketManager:
    name = "WebSocket Manager"
    engine_id = "websocket_manager"
    # Public stream host (no auth)
    STREAM_BASE = "wss://data-stream.binance.vision/stream"
    STREAM_BASE_FALLBACK = "wss://stream.binance.com:9443/stream"

    def __init__(self) -> None:
        self.state = WsState()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._symbol = "btcusdt"
        self._on_message: Callable[[dict[str, Any]], None] | None = None

    def status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "ok": True,
            "connected": self.state.connected,
            "url": self.state.url or None,
            "last_message_ts": self.state.last_message_ts or None,
            "messages": self.state.messages,
            "reconnects": self.state.reconnects,
            "last_reconnect_ts": self.state.last_reconnect_ts or None,
            "last_error": self.state.last_error or None,
            "last_payload": self.state.last_payload or None,
            "symbol": self._symbol,
            "running": bool(self._thread and self._thread.is_alive()),
            "reconnection_enabled": True,
        }

    def start(self, symbol: str, on_message: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._symbol = symbol.replace("/", "").replace("-", "").lower()
        self._on_message = on_message
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="binance-ws", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        # Prefer websocket-client if installed; else soft-poll REST depth as degraded mode.
        try:
            import websocket  # type: ignore
        except Exception:
            self._rest_poll_loop()
            return

        streams = f"{self._symbol}@bookTicker/{self._symbol}@trade"
        bases = (self.STREAM_BASE, self.STREAM_BASE_FALLBACK)
        backoff = 1.0
        while not self._stop.is_set():
            connected_once = False
            for base in bases:
                if self._stop.is_set():
                    return
                url = f"{base}?streams={urllib.parse.quote(streams, safe='@/')}"
                self.state.url = url
                try:
                    ws = websocket.WebSocket()
                    ws.connect(url, timeout=15)
                    self.state.connected = True
                    self.state.last_error = ""
                    connected_once = True
                    backoff = 1.0
                    ws.settimeout(5)
                    while not self._stop.is_set():
                        try:
                            raw = ws.recv()
                        except Exception as exc:  # noqa: BLE001
                            self.state.last_error = f"recv:{exc}"
                            break
                        if not raw:
                            continue
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        data = msg.get("data") if isinstance(msg, dict) else msg
                        if not isinstance(data, dict):
                            continue
                        self.state.messages += 1
                        self.state.last_message_ts = time.time()
                        self.state.last_payload = {
                            "event": data.get("e") or data.get("stream"),
                            "bid": data.get("b"),
                            "ask": data.get("a"),
                            "price": data.get("p"),
                            "qty": data.get("q"),
                        }
                        if self._on_message:
                            try:
                                self._on_message(data)
                            except Exception:  # noqa: BLE001
                                pass
                    try:
                        ws.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self.state.connected = False
                except Exception as exc:  # noqa: BLE001
                    self.state.connected = False
                    self.state.last_error = f"{base}:{exc}"
                # reconnect with backoff
                self.state.reconnects += 1
                self.state.last_reconnect_ts = time.time()
                if self._stop.wait(backoff):
                    return
                backoff = min(backoff * 2.0, 30.0)
            if not connected_once:
                # both hosts failed — temporary REST fallback then retry WS
                self._rest_poll_once()
                if self._stop.wait(backoff):
                    return
                backoff = min(backoff * 2.0, 30.0)

    def _rest_poll_once(self) -> None:
        try:
            sym = self._symbol.upper()
            url = f"https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol={sym}"
            with urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read().decode())
            self.state.messages += 1
            self.state.last_message_ts = time.time()
            self.state.last_payload = {
                "event": "bookTicker_rest",
                "bid": data.get("bidPrice"),
                "ask": data.get("askPrice"),
            }
            self.state.last_error = self.state.last_error or "websocket_reconnect_pending_using_rest"
            if self._on_message:
                self._on_message(data)
        except Exception as exc:  # noqa: BLE001
            self.state.last_error = f"rest_poll:{exc}"

    def _rest_poll_loop(self) -> None:
        """Degraded mode when websocket libs unavailable."""
        self.state.url = "rest_poll_fallback"
        self.state.connected = False
        self.state.last_error = self.state.last_error or "websocket_unavailable_using_rest_poll"
        while not self._stop.is_set():
            self._rest_poll_once()
            self._stop.wait(2.0)
