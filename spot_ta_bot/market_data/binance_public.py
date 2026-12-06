"""Real-time Binance public market data (PRD §2 #1, #13; §17 market REST)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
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
        self.last_used_weight_1m: int | None = None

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
                    used = resp.headers.get("X-MBX-USED-WEIGHT-1M") or resp.headers.get(
                        "x-mbx-used-weight-1m"
                    )
                    if used is not None:
                        try:
                            self.last_used_weight_1m = int(used)
                        except ValueError:
                            pass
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

    def fetch_all_usdt_tickers_24h(self) -> list[dict[str, Any]]:
        """GET /api/v3/ticker/24hr (all) — filter to spot USDT quote pairs for universe sync."""
        raw = self._get("/api/v3/ticker/24hr")
        rows: list[dict[str, Any]] = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            sym = str(item.get("symbol") or "").upper()
            if not sym.endswith("USDT"):
                continue
            # Skip leveraged tokens / weird suffixes commonly listed as *UPUSDT/*DOWNUSDT
            base = sym[:-4]
            if base.endswith(("UP", "DOWN", "BULL", "BEAR")) and len(base) > 3:
                continue
            rows.append(
                {
                    "symbol": sym,
                    "last": float(item.get("lastPrice") or 0),
                    "quote_volume": float(item.get("quoteVolume") or 0),
                    "price_change_pct": float(item.get("priceChangePercent") or 0),
                    "bid": float(item.get("bidPrice") or 0),
                    "ask": float(item.get("askPrice") or 0),
                }
            )
        rows.sort(key=lambda r: -float(r["quote_volume"]))
        return rows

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
        bid_depth = sum(p * q for p, q in bids[:10])
        ask_depth = sum(p * q for p, q in asks[:10])
        return {
            "bids": bids[:10],
            "asks": asks[:10],
            "best_bid": best_bid,
            "best_ask": best_ask,
            "mid": mid,
            "spread_bps": spread_bps,
            "bid_depth_quote": bid_depth,
            "ask_depth_quote": ask_depth,
            "depth_quote": bid_depth + ask_depth,
        }

    def fetch_recent_trades(self, symbol: str, limit: int = 50) -> list[dict[str, Any]]:
        """GET /api/v3/trades — recent public trades (PRD §17)."""
        raw = self._get(
            "/api/v3/trades",
            {"symbol": self.to_binance_symbol(symbol), "limit": int(limit)},
        )
        out: list[dict[str, Any]] = []
        for row in raw or []:
            out.append(
                {
                    "id": row.get("id"),
                    "price": float(row.get("price") or 0),
                    "qty": float(row.get("qty") or 0),
                    "quote_qty": float(row.get("quoteQty") or 0),
                    "time": row.get("time"),
                    "is_buyer_maker": bool(row.get("isBuyerMaker")),
                }
            )
        return out

    def fetch_book_ticker(self, symbol: str) -> dict[str, float]:
        """GET /api/v3/ticker/bookTicker — best bid/ask (PRD §17)."""
        raw = self._get(
            "/api/v3/ticker/bookTicker",
            {"symbol": self.to_binance_symbol(symbol)},
        )
        return {
            "symbol": str(raw.get("symbol") or self.to_binance_symbol(symbol)),
            "best_bid": float(raw.get("bidPrice") or 0),
            "best_bid_qty": float(raw.get("bidQty") or 0),
            "best_ask": float(raw.get("askPrice") or 0),
            "best_ask_qty": float(raw.get("askQty") or 0),
        }

    def fetch_exchange_info(self, symbols: list[str] | None = None) -> dict[str, Any]:
        """Load live Binance spot exchange filters — never assume tradability."""
        want = {self.to_binance_symbol(s) for s in (symbols or [])} if symbols else None
        # Prefer filtered request; fall back to full snapshot if host rejects symbols param.
        raw: dict[str, Any]
        try:
            if want:
                params = {"symbols": json.dumps(sorted(want), separators=(",", ":"))}
                raw = self._get("/api/v3/exchangeInfo", params)
            else:
                raw = self._get("/api/v3/exchangeInfo")
        except RuntimeError:
            raw = self._get("/api/v3/exchangeInfo")
        out: dict[str, Any] = {}
        for sym in raw.get("symbols") or []:
            name = str(sym.get("symbol") or "")
            if want is not None and name not in want:
                continue
            filters = {f.get("filterType"): f for f in (sym.get("filters") or []) if f.get("filterType")}
            lot = filters.get("LOT_SIZE") or {}
            price_f = filters.get("PRICE_FILTER") or {}
            notional = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}
            out[name] = {
                "symbol": name,
                "status": sym.get("status"),
                "baseAsset": sym.get("baseAsset"),
                "quoteAsset": sym.get("quoteAsset"),
                "isSpotTradingAllowed": bool(sym.get("isSpotTradingAllowed", True)),
                "permissions": list(sym.get("permissions") or []),
                "tradable": (
                    str(sym.get("status") or "") == "TRADING"
                    and bool(sym.get("isSpotTradingAllowed", True))
                    and str(sym.get("quoteAsset") or "").upper() == "USDT"
                ),
                "filters": {
                    "min_qty": float(lot.get("minQty") or 0),
                    "max_qty": float(lot.get("maxQty") or 0),
                    "step_size": float(lot.get("stepSize") or 0),
                    "tick_size": float(price_f.get("tickSize") or 0),
                    "min_notional": float(notional.get("minNotional") or 0),
                },
            }
        return out
