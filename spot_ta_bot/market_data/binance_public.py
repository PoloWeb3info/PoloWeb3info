"""Real-time Binance public market data (PRD §2 #1, #13)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ApiMonitor:
    ok: bool = True
    last_latency_ms: float = 0.0
    last_error: str = ""
    last_ok_ts: float = 0.0
    calls: int = 0
    failures: int = 0
    endpoint: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "last_latency_ms": round(self.last_latency_ms, 2),
            "last_error": self.last_error or None,
            "last_ok_ts": self.last_ok_ts or None,
            "calls": self.calls,
            "failures": self.failures,
            "endpoint": self.endpoint or None,
        }


class BinancePublicClient:
    # Prefer global data endpoint; fall back across regional API hosts.
    BASES = (
        "https://data-api.binance.vision",
        "https://api.binance.com",
        "https://api1.binance.com",
        "https://api2.binance.com",
        "https://api3.binance.com",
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
            url = f"{base}{path}" + (f"?{qs}" if qs else "")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "spot-ta-bot/0.2"})
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    raw = resp.read().decode()
                self.active_base = base
                self.monitor.last_latency_ms = (time.time() - t0) * 1000.0
                self.monitor.ok = True
                self.monitor.last_error = ""
                self.monitor.last_ok_ts = time.time()
                self.monitor.endpoint = f"{base}{path}"
                return json.loads(raw)
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
                errors.append(f"{base}: {type(exc).__name__}: {exc}")
                continue
        self.monitor.ok = False
        self.monitor.failures += 1
        self.monitor.last_error = " | ".join(errors)[:500]
        self.monitor.last_latency_ms = (time.time() - t0) * 1000.0
        raise RuntimeError(self.monitor.last_error)

    @staticmethod
    def to_binance_symbol(symbol: str) -> str:
        return symbol.replace("/", "").replace("-", "").upper()

    def ping(self) -> bool:
        self._get("/api/v3/ping")
        return True

    def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200) -> list[dict[str, float]]:
        raw = self._get(
            "/api/v3/klines",
            {
                "symbol": self.to_binance_symbol(symbol),
                "interval": interval,
                "limit": int(limit),
            },
        )
        out: list[dict[str, float]] = []
        for row in raw:
            out.append(
                {
                    "ts": float(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                    "quote_volume": float(row[7]),
                }
            )
        return out

    def fetch_ticker(self, symbol: str) -> dict[str, float]:
        raw = self._get("/api/v3/ticker/24hr", {"symbol": self.to_binance_symbol(symbol)})
        return {
            "last": float(raw.get("lastPrice") or 0),
            "bid": float(raw.get("bidPrice") or 0),
            "ask": float(raw.get("askPrice") or 0),
            "quote_volume": float(raw.get("quoteVolume") or 0),
            "price_change_pct": float(raw.get("priceChangePercent") or 0),
        }

    def fetch_order_book(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        raw = self._get(
            "/api/v3/depth",
            {"symbol": self.to_binance_symbol(symbol), "limit": int(limit)},
        )
        bids = [(float(p), float(q)) for p, q in raw.get("bids") or []]
        asks = [(float(p), float(q)) for p, q in raw.get("asks") or []]
        best_bid = bids[0][0] if bids else 0.0
        best_ask = asks[0][0] if asks else 0.0
        mid = (best_bid + best_ask) / 2.0 if best_bid and best_ask else 0.0
        spread_bps = ((best_ask - best_bid) / mid * 10_000.0) if mid > 0 else 0.0
        return {
            "bids": bids[:10],
            "asks": asks[:10],
            "best_bid": best_bid,
            "best_ask": best_ask,
            "mid": mid,
            "spread_bps": spread_bps,
        }
