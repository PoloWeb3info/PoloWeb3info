"""Live Binance USDT-M combined WebSocket streams.

Keeps mark price + primary kline fresh so Analysis can reuse candle-close
events without hammering REST. Auto-reconnect with backoff; never invents fills.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any, Callable


FSTREAM = "wss://fstream.binance.com/stream"


class BinanceFuturesWS:
    """Background combined-stream client for selected symbol(s)."""

    name = "binance_futures_ws_v1"

    def __init__(
        self,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        primary_tf: str = "15m",
        heartbeat_sec: float = 15.0,
    ):
        self.on_event = on_event
        self.primary_tf = primary_tf or "15m"
        self.heartbeat_sec = float(heartbeat_sec)
        self._lock = threading.RLock()
        self._symbols: set[str] = set()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._state: dict[str, Any] = {
            "connected": False,
            "stream_url": None,
            "symbols": [],
            "last_message_at": None,
            "last_error": None,
            "reconnect_count": 0,
            "messages": 0,
            "started_at": None,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def start(self, symbols: list[str] | None = None) -> None:
        if symbols:
            self.set_symbols(symbols)
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="afp-binance-ws", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        loop = self._loop
        wake = self._wake
        if loop and wake:
            try:
                loop.call_soon_threadsafe(wake.set)
            except Exception:  # noqa: BLE001
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def set_symbols(self, symbols: list[str]) -> None:
        cleaned = {
            str(s).upper().replace("/", "")
            for s in (symbols or [])
            if s and str(s).strip()
        }
        with self._lock:
            if cleaned == self._symbols:
                return
            self._symbols = cleaned
            self._state["symbols"] = sorted(cleaned)
        wake = self._wake
        loop = self._loop
        if loop and wake:
            try:
                loop.call_soon_threadsafe(wake.set)
            except Exception:  # noqa: BLE001
                pass

    def _streams_for(self, symbols: set[str]) -> list[str]:
        out: list[str] = []
        tf = self.primary_tf.lower()
        for sym in sorted(symbols):
            s = sym.lower()
            out.append(f"{s}@markPrice@1s")
            out.append(f"{s}@kline_{tf}")
        # Always keep BTC mark as a heartbeat anchor when empty
        if not out:
            out.append("btcusdt@markPrice@1s")
        return out

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._state["last_error"] = f"{type(exc).__name__}: {exc}"
                self._state["connected"] = False

    async def _main(self) -> None:
        import websockets
        from websockets.exceptions import ConnectionClosed

        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        with self._lock:
            self._state["started_at"] = time.time()
        delay = 1.0
        while not self._stop.is_set():
            with self._lock:
                symbols = set(self._symbols)
            streams = self._streams_for(symbols)
            url = f"{FSTREAM}?streams={'/'.join(streams)}"
            with self._lock:
                self._state["stream_url"] = url
            try:
                async with websockets.connect(
                    url,
                    ping_interval=self.heartbeat_sec,
                    ping_timeout=self.heartbeat_sec * 2,
                    close_timeout=3,
                    max_queue=256,
                ) as ws:
                    delay = 1.0
                    with self._lock:
                        self._state["connected"] = True
                        self._state["last_error"] = None
                    self._emit(
                        {
                            "type": "ws_connected",
                            "stream": url,
                            "symbols": sorted(symbols),
                            "ts": time.time(),
                        }
                    )
                    self._wake.clear()
                    while not self._stop.is_set():
                        # Rebuild stream when symbol set changes
                        if self._wake.is_set():
                            self._wake.clear()
                            with self._lock:
                                if set(self._symbols) != symbols:
                                    break
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                        except asyncio.TimeoutError:
                            continue
                        now = time.time()
                        with self._lock:
                            self._state["last_message_at"] = now
                            self._state["messages"] = int(self._state["messages"] or 0) + 1
                        try:
                            msg = json.loads(raw)
                        except Exception:  # noqa: BLE001
                            continue
                        data = msg.get("data") if isinstance(msg, dict) else None
                        payload = data if isinstance(data, dict) else msg
                        if not isinstance(payload, dict):
                            continue
                        event = self._normalize(payload, now)
                        if event:
                            self._emit(event)
            except ConnectionClosed as exc:
                with self._lock:
                    self._state["connected"] = False
                    self._state["last_error"] = f"closed:{exc.code}"
                    self._state["reconnect_count"] = (
                        int(self._state["reconnect_count"] or 0) + 1
                    )
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._state["connected"] = False
                    self._state["last_error"] = f"{type(exc).__name__}: {exc}"
                    self._state["reconnect_count"] = (
                        int(self._state["reconnect_count"] or 0) + 1
                    )
            if self._stop.is_set():
                break
            await asyncio.sleep(delay)
            delay = min(30.0, delay * 1.7)

    def _normalize(self, payload: dict[str, Any], now: float) -> dict[str, Any] | None:
        et = payload.get("e")
        if et == "markPriceUpdate":
            return {
                "type": "mark_price",
                "symbol": payload.get("s"),
                "mark": float(payload.get("p") or 0),
                "index": float(payload.get("i") or 0) if payload.get("i") is not None else None,
                "funding": float(payload.get("r") or 0) if payload.get("r") is not None else None,
                "ts": now,
                "event_time": payload.get("E"),
            }
        if et == "kline":
            k = payload.get("k") or {}
            return {
                "type": "kline",
                "symbol": payload.get("s") or k.get("s"),
                "interval": k.get("i"),
                "open": float(k.get("o") or 0),
                "high": float(k.get("h") or 0),
                "low": float(k.get("l") or 0),
                "close": float(k.get("c") or 0),
                "volume": float(k.get("v") or 0),
                "closed": bool(k.get("x")),
                "start_ms": k.get("t"),
                "end_ms": k.get("T"),
                "ts": now,
            }
        return {
            "type": "raw",
            "payload_keys": list(payload.keys())[:12],
            "ts": now,
        }

    def _emit(self, event: dict[str, Any]) -> None:
        cb = self.on_event
        if not cb:
            return
        try:
            cb(event)
        except Exception:  # noqa: BLE001
            pass
