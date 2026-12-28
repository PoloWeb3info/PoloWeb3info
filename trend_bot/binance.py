"""Public Binance USDT-M market data. No API keys required for paper mode."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import httpx

from trend_bot.ban_guard import check, note_limit

REST = "https://fapi.binance.com"
SKIP = {
    "USDCUSDT",
    "FDUSDUSDT",
    "TUSDUSDT",
    "USDPUSDT",
    "BUSDUSDT",
    "EURUSDT",
    "BTCDOMUSDT",
}
INTERVAL_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "2h": 7200, "4h": 14400}
# USD-M futures IP limit. Stay well below it; the soft cap leaves room for the page and the account sync.
REQUEST_WEIGHT_LIMIT = 2400
REQUEST_WEIGHT_SOFT_CAP = 1200


def kline_weight(limit: int) -> int:
    """USD-M kline weight: 1 below 100, 2 below 500, 5 through 1000, else 10."""
    if limit < 100:
        return 1
    if limit < 500:
        return 2
    if limit <= 1000:
        return 5
    return 10


def request_weight(path: str, params: dict | None = None) -> int:
    params = params or {}
    if path.endswith("/klines"):
        return kline_weight(int(params.get("limit") or 500))
    if path.endswith("/ticker/24hr"):
        return 1 if params.get("symbol") else 40
    if path.endswith("/ticker/price") or path.endswith("/premiumIndex") or path.endswith("/time") or path.endswith("/ping"):
        return 1
    if path.endswith("/exchangeInfo"):
        return 1
    if path.endswith("/aggTrades"):
        return 20
    if path.endswith("/trades"):
        return 5
    return 1


def change_percent(row: dict) -> float | None:
    """Return the printed 24h change. Missing or blank is not a real 0.00%."""
    if "priceChangePercent" not in row:
        return None
    raw = row.get("priceChangePercent")
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


class BinancePublic:
    def __init__(self, timeout: float = 12.0) -> None:
        self._client = httpx.Client(timeout=timeout, headers={"User-Agent": "trend-bot/1.0"})
        self._crypto: set[str] | None = None
        self._kline_cache: dict[tuple, tuple[float, list[dict]]] = {}
        self._ticker_cache: tuple[float, list] | None = None
        self._ticker_stream_rows: list | None = None
        self._ticker_stream_at = 0.0
        self._ticker_base_at = 0.0
        self._ticker_stop = threading.Event()
        self._ticker_thread: threading.Thread | None = None
        self._cache_lock = threading.Lock()
        self._weight_lock = threading.Lock()
        self._weight_events: list[tuple[float, int]] = []
        self.used_weight_1m = 0
        self._clock_offset: float | None = None
        self._clock_offset_at = 0.0
        self._clock_live = False
        self._trade_first: dict[tuple[str, int], float] = {}
        self._trade_last: dict[str, int] = {}
        self._trade_watch: set[str] = set()
        self._trade_thread: threading.Thread | None = None
        self._trade_stop = threading.Event()

    def close(self) -> None:
        self._trade_stop.set()
        self._ticker_stop.set()
        self._client.close()

    def start_ticker_stream(self) -> None:
        """Keep the 24h ticker from the stream. REST is only the slow fallback."""
        if self._ticker_thread and self._ticker_thread.is_alive():
            return
        self._ticker_stop.clear()
        self._ticker_thread = threading.Thread(target=self._ticker_loop, name="trend-bot-ticker", daemon=True)
        self._ticker_thread.start()

    def _ticker_loop(self) -> None:
        try:
            from websockets.sync.client import connect
        except Exception:
            return
        url = "wss://fstream.binance.com/market/ws/!ticker@arr"
        while not self._ticker_stop.is_set():
            try:
                with connect(url, open_timeout=5, close_timeout=1) as socket:
                    while not self._ticker_stop.is_set():
                        try:
                            raw = socket.recv(timeout=5)
                        except TimeoutError:
                            continue
                        self._note_ticker_stream(raw)
            except Exception:
                if self._ticker_stop.wait(1.0):
                    return

    def _note_ticker_stream(self, raw: str) -> None:
        try:
            message = json.loads(raw)
        except Exception:
            return
        rows = message.get("data") if isinstance(message, dict) and "data" in message else message
        if not isinstance(rows, list) or not rows:
            return
        mapped = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("s") or row.get("symbol") or "")
            if not symbol:
                continue
            mapped.append({
                "symbol": symbol,
                "lastPrice": row.get("c") if row.get("c") is not None else row.get("lastPrice"),
                "priceChangePercent": row.get("P") if row.get("P") is not None else row.get("priceChangePercent"),
                "quoteVolume": row.get("q") if row.get("q") is not None else row.get("quoteVolume"),
            })
        if not mapped:
            return
        with self._cache_lock:
            # The stream sends only coins that changed. Keep the quiet coins from the last full list.
            merged = {str(row.get("symbol") or ""): row for row in (self._ticker_stream_rows or []) if row.get("symbol")}
            for row in mapped:
                merged[row["symbol"]] = row
            self._ticker_stream_rows = list(merged.values())
            self._ticker_stream_at = time.time()

    def _get(self, path: str, params: dict | None = None, tries: int = 4) -> Any:
        check()
        r = self._client.get(REST + path, params=params)
        self._note_weight(path, params, r)
        if r.status_code in {418, 429}:
            note_limit(r.status_code, r.headers, r.text)
            raise httpx.HTTPStatusError(
                f"Binance {r.status_code} for {path}",
                request=r.request,
                response=r,
            )
        r.raise_for_status()
        return r.json()

    def clock_offset(self) -> float | None:
        """Server clock minus Binance clock, in seconds. None until a read works."""
        if not self._clock_live:
            return self._clock_offset
        now = time.time()
        if now - self._clock_offset_at < 60:
            return self._clock_offset
        self._clock_offset_at = now
        try:
            before = time.time()
            raw = self._get("/fapi/v1/time")
            after = time.time()
            server = float(raw.get("serverTime") or 0) / 1000.0
            if server <= 0:
                return self._clock_offset
            self._clock_offset = (before + after) / 2.0 - server
        except Exception:
            return self._clock_offset
        return self._clock_offset

    def _tickers(self) -> list:
        now = time.time()
        with self._cache_lock:
            stream = getattr(self, "_ticker_stream_rows", None)
            stream_at = float(getattr(self, "_ticker_stream_at", 0) or 0)
            hit = self._ticker_cache
        base_at = float(getattr(self, "_ticker_base_at", 0) or 0)
        # No full list yet. Keep the old short REST cache when the stream has not started.
        if not stream:
            if hit and now - hit[0] <= 3:
                return hit[1]
        elif hit and now - base_at <= 30:
            return stream
        rows = self._get("/fapi/v1/ticker/24hr")
        pulled_at = time.time()
        with self._cache_lock:
            self._ticker_cache = (pulled_at, rows)
            self._ticker_base_at = pulled_at
            merged = {str(row.get("symbol") or ""): row for row in rows if row.get("symbol")}
            # A stream update that arrived during the pull stays. A coin missing from REST is delisted.
            if float(getattr(self, "_ticker_stream_at", 0) or 0) >= pulled_at - 1:
                for row in self._ticker_stream_rows or []:
                    symbol = str(row.get("symbol") or "")
                    if symbol in merged:
                        merged[symbol] = row
            self._ticker_stream_rows = list(merged.values())
        return list(merged.values())

    def crypto_perps(self) -> set[str]:
        if self._crypto is not None:
            return self._crypto
        info = self._get("/fapi/v1/exchangeInfo")
        allowed = set()
        for row in info.get("symbols") or []:
            if (
                row.get("status") == "TRADING"
                and row.get("contractType") == "PERPETUAL"
                and row.get("underlyingType") == "COIN"
                and row.get("quoteAsset") == "USDT"
            ):
                allowed.add(str(row.get("symbol") or ""))
        self._crypto = allowed
        return allowed

    def top_symbols(self, n: int = 30, min_quote_volume: float = 10_000_000) -> list[dict]:
        allowed = self.crypto_perps()
        rows = self._tickers()
        out = []
        for row in rows:
            sym = str(row.get("symbol") or "")
            if sym not in allowed or not sym.endswith("USDT") or sym in SKIP:
                continue
            qv = float(row.get("quoteVolume") or 0)
            if qv < min_quote_volume:
                continue
            out.append(
                {
                    "symbol": sym,
                    "price": float(row.get("lastPrice") or 0),
                    "change_pct": change_percent(row),
                    "quote_volume": qv,
                }
            )
        out.sort(key=lambda x: x["quote_volume"], reverse=True)
        return out[:n]

    def top_movers(self, n: int = 10, min_quote_volume: float = 10_000_000) -> list[dict]:
        """Top n gainers and top n losers on USDT-M crypto perpetuals."""
        allowed = self.crypto_perps()
        rows = self._tickers()
        pool = []
        for row in rows:
            sym = str(row.get("symbol") or "")
            if sym not in allowed or not sym.endswith("USDT") or sym in SKIP:
                continue
            qv = float(row.get("quoteVolume") or 0)
            if qv < min_quote_volume:
                continue
            change = change_percent(row)
            pool.append(
                {
                    "symbol": sym,
                    "price": float(row.get("lastPrice") or 0),
                    "change_pct": change,
                    "quote_volume": qv,
                }
            )
        gainers = sorted((r for r in pool if r["change_pct"] is not None and r["change_pct"] > 0), key=lambda x: x["change_pct"], reverse=True)[:n]
        losers = sorted((r for r in pool if r["change_pct"] is not None and r["change_pct"] < 0), key=lambda x: x["change_pct"])[:n]
        # A coin inside the signal range stays tradeable even when its rank is past the top 50.
        seen = {row["symbol"] for row in gainers + losers}
        for row in pool:
            change = row["change_pct"]
            if row["symbol"] in seen or change is None:
                continue
            if 2.0 <= change <= 10.0 or -10.0 <= change <= -2.0:
                if change > 0:
                    gainers.append(row)
                else:
                    losers.append(row)
                seen.add(row["symbol"])
        # A real 0.00% print is neither a gainer nor a loser. Dropping it removes the coin from the trading scan.
        flat = [r for r in pool if r["change_pct"] == 0]
        missing = [r for r in pool if r["change_pct"] is None]
        for row in gainers:
            row["bucket"] = "GAINER"
        for row in losers:
            row["bucket"] = "LOSER"
        for row in flat:
            row["bucket"] = "FLAT"
        for row in missing:
            row["bucket"] = "UNKNOWN"
        return gainers + losers + flat + missing

    def klines(self, symbol: str, interval: str, limit: int = 250, max_age: float | None = None, tries: int = 4, end_time: int | None = None) -> list[dict]:
        ttl = 0.8 if interval == "15m" else 15.0
        if max_age is not None:
            ttl = max_age
        key = (symbol, interval, limit, int(end_time or 0))
        now = time.time()
        with self._cache_lock:
            hit = self._kline_cache.get(key)
            if hit and now - hit[0] <= ttl:
                bars = hit[1]
                step = INTERVAL_SEC.get(interval)
                # After the cached candle's close, do not serve it. The next read must fetch the closed bar.
                # A page that ends in the past does not grow a new candle.
                if end_time:
                    return bars
                if bars and step and bars[-1]["time"] + step <= now:
                    pass
                elif not step or not bars or bars[-1]["time"] + step > now:
                    return bars
        params = {"symbol": symbol, "interval": interval, "limit": limit}
        if end_time:
            params["endTime"] = int(end_time)
        raw = self._get(
            "/fapi/v1/klines",
            params,
            tries,
        )
        bars = []
        for k in raw:
            bars.append(
                {
                    "time": int(k[0] // 1000),
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                    "quote_volume": float(k[7]),
                }
            )
        with self._cache_lock:
            self._kline_cache[key] = (time.time(), bars)
        return bars

    def watch_minute_trades(self, symbols: list[str]) -> None:
        """Keep the trade stream on the coins that may enter this minute."""
        wanted = {str(symbol).upper() for symbol in symbols if symbol}
        with self._cache_lock:
            self._trade_watch = wanted
        if wanted and (self._trade_thread is None or not self._trade_thread.is_alive()):
            self._trade_stop.clear()
            self._trade_thread = threading.Thread(target=self._trade_loop, name="trend-bot-trades", daemon=True)
            self._trade_thread.start()

    def _trade_loop(self) -> None:
        try:
            from websockets.sync.client import connect
        except Exception:
            return
        while not self._trade_stop.is_set():
            with self._cache_lock:
                symbols = sorted(self._trade_watch)
            if not symbols:
                time.sleep(0.2)
                continue
            streams = "/".join(f"{symbol.lower()}@trade" for symbol in symbols)
            url = "wss://fstream.binance.com/stream?streams=" + streams
            try:
                with connect(url, open_timeout=5, close_timeout=1) as socket:
                    while not self._trade_stop.is_set():
                        with self._cache_lock:
                            current = sorted(self._trade_watch)
                        if current != symbols:
                            break
                        try:
                            raw = socket.recv(timeout=1)
                        except TimeoutError:
                            continue
                        self._note_stream_trade(raw)
            except Exception:
                time.sleep(0.5)

    def _note_stream_trade(self, raw: str) -> None:
        try:
            message = json.loads(raw)
        except Exception:
            return
        row = message.get("data") if isinstance(message, dict) and "data" in message else message
        if not isinstance(row, dict):
            return
        symbol = str(row.get("s") or "").upper()
        stamp = int(row.get("T") or 0)
        price = float(row.get("p") or 0)
        if not symbol or stamp <= 0 or price <= 0:
            return
        minute = stamp // 60000 * 60
        key = (symbol, minute)
        with self._cache_lock:
            previous = int(self._trade_last.get(symbol) or 0)
            # A stream that joins mid-minute can miss the open. Keep the first
            # print only when an earlier trade proves this minute has started.
            if previous > 0 and previous < minute * 1000:
                self._trade_first.setdefault(key, price)
            self._trade_last[symbol] = stamp
            if len(self._trade_first) > 400:
                oldest = sorted(self._trade_first, key=lambda item: item[1])[:200]
                for item in oldest:
                    self._trade_first.pop(item, None)

    def first_minute_trade(self, symbol: str, minute: int) -> float:
        """First trade of this minute. 0 means that trade is not known yet.

        Aggregate trades can skip the first prints, so they are not used.
        A recent-trade list is used only when it still contains a trade from
        before the minute, which proves the first trade of the minute is present.
        """
        key = (str(symbol).upper(), int(minute))
        with self._cache_lock:
            cached = float(self._trade_first.get(key) or 0)
        if cached > 0:
            return cached
        raw = self._get("/fapi/v1/trades", {"symbol": symbol, "limit": 1000}, tries=1)
        if not raw:
            return 0.0
        start = int(minute) * 1000
        end = start + 60_000
        oldest = min(int(row.get("time") or 0) for row in raw)
        if oldest <= 0 or oldest >= start:
            return 0.0
        inside = [row for row in raw if start <= int(row.get("time") or 0) < end]
        if not inside:
            return 0.0
        first = min(inside, key=lambda row: int(row.get("id") or 0))
        price = float(first.get("price") or 0)
        if price <= 0:
            return 0.0
        with self._cache_lock:
            self._trade_first.setdefault(key, price)
        return price

    def book_ticker(self, symbol: str) -> tuple[float, float]:
        row = self._get("/fapi/v1/ticker/bookTicker", {"symbol": symbol})
        return float(row.get("bidPrice") or 0), float(row.get("askPrice") or 0)

    def last_price(self, symbol: str) -> float:
        row = self._get("/fapi/v1/ticker/price", {"symbol": symbol})
        return float(row["price"])

    def mark_price(self, symbol: str) -> float:
        row = self._get("/fapi/v1/premiumIndex", {"symbol": symbol})
        return float(row.get("markPrice") or 0)

    def ticker_row(self, symbol: str) -> dict:
        row = self._get("/fapi/v1/ticker/24hr", {"symbol": symbol})
        return {
            "symbol": symbol,
            "price": float(row.get("lastPrice") or 0),
            "change_pct": change_percent(row),
            "quote_volume": float(row.get("quoteVolume") or 0),
            "bucket": "OPEN",
        }

    def _note_weight(self, path: str, params: dict | None, response) -> None:
        header = response.headers.get("X-MBX-USED-WEIGHT-1M") if response is not None else None
        weight = request_weight(path, params)
        now = time.time()
        with self._weight_lock:
            if header and str(header).isdigit():
                self.used_weight_1m = int(header)
            self._weight_events.append((now, weight))
            cutoff = now - 60
            self._weight_events = [event for event in self._weight_events if event[0] >= cutoff]
            if not header:
                self.used_weight_1m = sum(item[1] for item in self._weight_events)

    def weight_left(self, soft_cap: int = REQUEST_WEIGHT_SOFT_CAP) -> int:
        with self._weight_lock:
            return max(0, soft_cap - int(self.used_weight_1m or 0))

    def ping(self) -> bool:
        try:
            self._get("/fapi/v1/ping")
            return True
        except Exception:
            return False
