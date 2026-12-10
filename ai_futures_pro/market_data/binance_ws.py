"""Live Binance WebSocket streams (mark + kline) with endpoint failover.

Some regions/IPs can TCP-open ``fstream.binance.com`` but never receive frames.
We probe fstream briefly, then fall back to working public streams:
``stream.binance.com`` / ``data-stream.binance.vision`` (spot kline + miniTicker).

Candle-close events still drive Analysis refresh; futures intel stays on REST.
Never invents fills.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any, Callable


# Prefer futures combined stream; fall back to spot/vision when fstream is mute.
ENDPOINTS = (
    "wss://fstream.binance.com/stream",
    "wss://stream.binance.com:9443/stream",
    "wss://data-stream.binance.vision/stream",
)


class BinanceFuturesWS:
    """Background combined-stream client for selected symbol(s)."""

    name = "binance_market_ws_v1"

    def __init__(
        self,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        primary_tf: str = "15m",
        heartbeat_sec: float = 15.0,
        fstream_probe_sec: float = 4.0,
    ):
        self.on_event = on_event
        self.primary_tf = primary_tf or "15m"
        self.heartbeat_sec = float(heartbeat_sec)
        self.fstream_probe_sec = float(fstream_probe_sec)
        self._lock = threading.RLock()
        self._symbols: set[str] = set()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._state: dict[str, Any] = {
            "connected": False,
            "endpoint": None,
            "stream_url": None,
            "symbols": [],
            "last_message_at": None,
            "last_error": None,
            "reconnect_count": 0,
            "messages": 0,
            "started_at": None,
            "failover": None,
            "force_orders": 0,
        }
        # Recent free @forceOrder prints (ring buffer) for liquidation intel
        self._force_orders: list[dict[str, Any]] = []
        self._force_order_max = 200

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            out = dict(self._state)
            out["force_order_buffered"] = len(self._force_orders)
            return out

    def recent_force_orders(
        self, symbol: str | None = None, *, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Free Binance force-liquidation prints buffered from @forceOrder WS."""
        with self._lock:
            rows = list(self._force_orders)
        sym = (symbol or "").upper()
        if sym:
            rows = [r for r in rows if str(r.get("symbol") or "").upper() == sym]
        return rows[-max(1, int(limit)) :]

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

    def _streams_for(self, symbols: set[str], *, futures: bool) -> list[str]:
        out: list[str] = []
        tf = self.primary_tf.lower()
        for sym in sorted(symbols) or ["BTCUSDT"]:
            s = sym.lower()
            out.append(f"{s}@kline_{tf}")
            if futures:
                out.append(f"{s}@markPrice@1s")
                # Free liquidation prints — no CoinGlass / paid heatmap
                out.append(f"{s}@forceOrder")
            else:
                # Spot/vision: miniTicker ≈ mark proxy for UI freshness / WS health
                out.append(f"{s}@miniTicker")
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
        ep_idx = 0
        while not self._stop.is_set():
            with self._lock:
                symbols = set(self._symbols)
            base = ENDPOINTS[ep_idx % len(ENDPOINTS)]
            futures = "fstream.binance.com" in base
            streams = self._streams_for(symbols, futures=futures)
            url = f"{base}?streams={'/'.join(streams)}"
            with self._lock:
                self._state["endpoint"] = base
                self._state["stream_url"] = url
                self._state["failover"] = None if futures else "spot_or_vision_kline_miniticker"
            try:
                async with websockets.connect(
                    url,
                    ping_interval=self.heartbeat_sec,
                    ping_timeout=self.heartbeat_sec * 2,
                    close_timeout=3,
                    max_queue=256,
                    open_timeout=10,
                ) as ws:
                    delay = 1.0
                    with self._lock:
                        self._state["connected"] = True
                        self._state["last_error"] = None
                    self._emit(
                        {
                            "type": "ws_connected",
                            "stream": url,
                            "endpoint": base,
                            "symbols": sorted(symbols),
                            "ts": time.time(),
                        }
                    )
                    self._wake.clear()
                    got_msg = False
                    probe_deadline = time.time() + (
                        self.fstream_probe_sec if futures else 30.0
                    )
                    while not self._stop.is_set():
                        if self._wake.is_set():
                            self._wake.clear()
                            with self._lock:
                                if set(self._symbols) != symbols:
                                    break
                        # fstream can open TCP yet never push frames — fail over
                        if futures and (not got_msg) and time.time() > probe_deadline:
                            with self._lock:
                                self._state["last_error"] = "fstream_mute_failover"
                                self._state["failover"] = "fstream_mute"
                            ep_idx = (ep_idx + 1) % len(ENDPOINTS)
                            break
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                        except asyncio.TimeoutError:
                            continue
                        got_msg = True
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
                ep_idx = (ep_idx + 1) % len(ENDPOINTS)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._state["connected"] = False
                    self._state["last_error"] = f"{type(exc).__name__}: {exc}"
                    self._state["reconnect_count"] = (
                        int(self._state["reconnect_count"] or 0) + 1
                    )
                ep_idx = (ep_idx + 1) % len(ENDPOINTS)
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
        if et == "24hrMiniTicker":
            return {
                "type": "mark_price",
                "symbol": payload.get("s"),
                "mark": float(payload.get("c") or 0),
                "ts": now,
                "event_time": payload.get("E"),
                "source": "miniTicker",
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
        if et == "forceOrder":
            o = payload.get("o") if isinstance(payload.get("o"), dict) else payload
            try:
                qty = float(o.get("q") or o.get("l") or 0)
            except (TypeError, ValueError):
                qty = 0.0
            try:
                price = float(o.get("p") or o.get("ap") or 0)
            except (TypeError, ValueError):
                price = 0.0
            row = {
                "type": "force_order",
                "symbol": o.get("s") or payload.get("s"),
                "side": o.get("S"),
                "qty": qty,
                "price": price,
                "avg_price": float(o.get("ap") or price or 0) if o.get("ap") is not None else price,
                "status": o.get("X"),
                "order_type": o.get("o"),
                "ts": now,
                "event_time": payload.get("E") or o.get("T"),
                "source": "binance_forceOrder_ws",
            }
            with self._lock:
                self._force_orders.append(row)
                if len(self._force_orders) > self._force_order_max:
                    self._force_orders = self._force_orders[-self._force_order_max :]
                self._state["force_orders"] = int(self._state.get("force_orders") or 0) + 1
            return row
        return None

    def _emit(self, event: dict[str, Any]) -> None:
        cb = self.on_event
        if not cb:
            return
        try:
            cb(event)
        except Exception:  # noqa: BLE001
            pass
