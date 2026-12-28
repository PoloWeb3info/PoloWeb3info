"""The last 24 hours of signals for the page tabs.

Reads what the engine already holds in memory. It sends no Binance request, takes no
engine lock, and never touches an order. Signals are also saved to a file, so a restart
or a coin that leaves the gainer/loser list does not drop them.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from trend_bot.volume_spike import _analysis, history_marks

LAST_SEC = 15 * 60
DAY_SEC = 24 * 3600
# A second day is stored so a repeat on the same side is still recognised near the 24h edge.
KEEP_SEC = 2 * DAY_SEC
FIELDS = ("price", "volume_multiple", "day_change", "move", "trigger_time")


def signal_at(row: dict) -> float:
    """The moment the signal came. A running-candle signal has an exact trigger time."""
    return float(row.get("trigger_time") or row.get("start_time") or 0)


def tab_of(row: dict, now: float) -> str:
    """last below 15 minutes, old from 15 minutes up to 24 hours, then nothing."""
    age = now - signal_at(row)
    if age < LAST_SEC:
        return "last"
    if age < DAY_SEC:
        return "old"
    return ""


def clean(event: dict) -> dict | None:
    try:
        side = str(event.get("side") or "")
        start = int(event.get("start_time") or 0)
        if side not in {"LONG", "SHORT"} or start <= 0:
            return None
        row = {"side": side, "start_time": start}
        for name in FIELDS:
            value = event.get(name)
            row[name] = None if value is None else float(value)
        return row
    except (AttributeError, TypeError, ValueError):
        return None


def merge(*sources: list) -> list[dict]:
    """Join sources into one list per coin. A later source wins on the same signal.

    The running candle and the closed candle can both report one signal a minute apart.
    The same side cannot signal again inside 24h, so the first one is kept.
    """
    found: dict[tuple[int, str], dict] = {}
    for source in sources:
        for event in list(source or []):
            row = clean(event)
            if not row:
                continue
            key = (row["start_time"], row["side"])
            old = found.get(key) or {}
            found[key] = {**old, **{name: value for name, value in row.items() if value is not None or name not in old}}
    out: list[dict] = []
    for key in sorted(found):
        row = found[key]
        last = out[-1] if out else None
        near = bool(last) and row["start_time"] - last["start_time"] < DAY_SEC
        if near and last["side"] == row["side"]:
            continue
        row["flip"] = near
        out.append(row)
    return out


class SignalBoard:
    def __init__(self, engine, path: Path) -> None:
        self.engine = engine
        self.path = path
        self.lock = threading.Lock()
        self.signals: dict[str, list[dict]] = {}
        self.thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = dict(raw.get("signals") or {}).items()
        except Exception:
            return
        for symbol, rows in items:
            kept = merge(rows if isinstance(rows, list) else [])
            if kept:
                self.signals[str(symbol).upper()] = kept

    def _save(self, signals: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"signals": signals}), encoding="utf-8")
        tmp.replace(self.path)

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self._stop.clear()
        self.thread = threading.Thread(target=self._loop, name="trend-bot-board", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.collect()
            except Exception:
                pass
            self._stop.wait(1.0)

    def collect(self, now: float | None = None) -> None:
        stamp = time.time() if now is None else now
        spike = getattr(self.engine, "spike", None)
        walk = dict(getattr(getattr(spike, "history", None), "walk", None) or {})
        live = dict(getattr(spike, "live_events", None) or {})
        with self.lock:
            fresh = {}
            for symbol in {*self.signals, *walk, *live}:
                # The saved row wins over the replay, so a live signal keeps its first price and time.
                rows = merge(
                    (walk.get(symbol) or {}).get("events") or [],
                    self.signals.get(symbol) or [],
                    live.get(symbol) or [],
                )
                rows = [row for row in rows if stamp - signal_at(row) < KEEP_SEC]
                if rows:
                    fresh[symbol] = rows
            changed = fresh != self.signals
            self.signals = fresh
        if changed:
            self._save(fresh)

    def for_symbol(self, symbol: str, now: float | None = None) -> list[dict]:
        stamp = time.time() if now is None else now
        with self.lock:
            rows = list(self.signals.get(str(symbol).upper()) or [])
        return [dict(row) for row in rows if tab_of(row, stamp)]

    def rows(self, now: float | None = None) -> list[dict]:
        """Every signal of the last 24 hours, newest first."""
        stamp = time.time() if now is None else now
        with self.lock:
            signals = dict(self.signals)
        out = []
        for symbol, rows in signals.items():
            shown = [row for row in rows if tab_of(row, stamp)]
            tick = self._tick(symbol) if shown else ""
            out.extend({**row, "symbol": symbol, "at": signal_at(row), "tick": tick} for row in shown)
        out.sort(key=lambda row: (-row["at"], row["symbol"]))
        return out

    def _tick(self, symbol: str) -> str:
        try:
            return str(self.engine._price_tick(symbol) or "")
        except Exception:
            return ""

    def _tickers(self) -> dict[str, dict]:
        """The scan already keeps every coin's 24h ticker in memory."""
        cache = getattr(getattr(self.engine, "api", None), "_ticker_cache", None)
        try:
            return {str(row.get("symbol")): row for row in cache[1]}
        except Exception:
            return {}

    def add_missing(self, state: dict, signals: list[dict]) -> list[dict]:
        """The listed coins, plus signal and open-trade coins that left the gainer/loser list."""
        coins = list(state.get("coins") or [])
        listed = {str(row.get("symbol") or "") for row in coins}
        wanted = [str(pos.get("symbol") or "") for pos in state.get("open") or []] + [row["symbol"] for row in signals]
        missing = [symbol for symbol in dict.fromkeys(wanted) if symbol and symbol not in listed]
        tickers = self._tickers() if missing else {}
        for symbol in missing:
            row = tickers.get(symbol) or {}
            coins.append({
                "symbol": symbol,
                "price": _number(row.get("lastPrice")),
                "change_pct": _number(row.get("priceChangePercent")),
                "quote_volume": _number(row.get("quoteVolume")),
                "bucket": "SIGNAL",
                "signal": "",
                "spike": None,
            })
        return coins

    def add_to_state(self, state: dict, now: float | None = None) -> dict:
        """Add the signals, the server clock, and signal coins that left the gainer/loser list."""
        stamp = time.time() if now is None else now
        signals = self.rows(stamp)
        return {**state, "coins": self.add_missing(state, signals), "signals": signals, "now": stamp}

    def last_reading(self, symbol: str, current: float, tick: str = "", now: float | None = None) -> tuple[str, str] | None:
        """Side and analysis line of the coin's newest signal, for a coin the engine has no reading for."""
        signals = self.for_symbol(symbol, now)
        if not signals:
            return None
        last = signals[-1]
        price = float(last.get("price") or 0)
        change = current / price - 1.0 if price > 0 and current > 0 else 0.0
        return last["side"], _analysis(
            last["side"], int(signal_at(last)), price, change,
            last.get("volume_multiple"), last.get("day_change"), tick,
        )

    def add_to_chart(self, payload: dict, now: float | None = None) -> dict:
        """Draw the same signals the tabs list, one arrow each."""
        stamp = time.time() if now is None else now
        symbol = str(payload.get("symbol") or "")
        signals = [row for row in merge(payload.get("signals") or [], self.for_symbol(symbol, stamp)) if tab_of(row, stamp)]
        out = {**payload, "signals": signals}
        out["marks"] = history_marks({"signals": signals}, payload.get("bars") or [], str(payload.get("interval") or ""))
        if not payload.get("signal"):
            known = self.last_reading(symbol, float(payload.get("price") or 0), payload.get("price_tick") or "", stamp)
            if known:
                out["signal"], out["analysis"] = known
        return out


def _number(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0
