"""Binance USDT-M Futures public market data (fapi)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from spot_ta_bot.market_data.binance_public import ApiMonitor


class BinanceFuturesPublicClient:
    """Public fapi client — tickers / klines / exchangeInfo for USDT-M perps."""

    BASES = (
        "https://fapi.binance.com",
        "https://fstream.binance.com",
    )

    def __init__(self, timeout_sec: float = 12.0, base_url: str | None = None) -> None:
        self.timeout_sec = timeout_sec
        self.bases = (base_url,) if base_url else self.BASES
        self.monitor = ApiMonitor()
        self.active_base = self.bases[0]

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        qs = urllib.parse.urlencode(params or {})
        self.monitor.calls += 1
        self.monitor.endpoint = path
        errors: list[str] = []
        t0 = time.time()
        for base in self.bases:
            # fstream host is WS-oriented; keep REST on fapi only for non-fapi bases.
            if "fstream" in base and not path.startswith("/fapi"):
                continue
            url = f"{base}{path}" + (f"?{qs}" if qs else "")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "futures-ta-bot/0.1"})
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    raw = resp.read().decode()
                self.active_base = base
                self.monitor.last_latency_ms = (time.time() - t0) * 1000.0
                self.monitor.ok = True
                self.monitor.last_error = ""
                self.monitor.last_ok_ts = time.time()
                return json.loads(raw)
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
                errors.append(f"{base}:{exc}")
                continue
        self.monitor.ok = False
        self.monitor.failures += 1
        self.monitor.last_error = "; ".join(errors)[:400]
        raise RuntimeError(self.monitor.last_error or "futures_public_request_failed")

    def ping(self) -> bool:
        self._get("/fapi/v1/ping")
        return True

    def exchange_info(self) -> dict[str, Any]:
        return self._get("/fapi/v1/exchangeInfo")

    def ticker_24hr(self) -> list[dict[str, Any]]:
        data = self._get("/fapi/v1/ticker/24hr")
        return list(data) if isinstance(data, list) else []

    def klines(self, symbol: str, interval: str = "15m", limit: int = 200) -> list[list[Any]]:
        data = self._get(
            "/fapi/v1/klines",
            {"symbol": symbol.replace("/", "").upper(), "interval": interval, "limit": int(limit)},
        )
        return list(data) if isinstance(data, list) else []
