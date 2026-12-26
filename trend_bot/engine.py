"""Scan liquid futures for the closed 4h inside-bar setup."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from trend_bot.binance import BinancePublic

# Live universe stays the current movers board. Research used a fixed pair basket.
MOVERS_PER_SIDE = 50
DAY_KLINE_LIMIT = 1500
DAY_ROLL_LIMIT = 5
DAY_SEED_PER_MINUTE = 4
RETEST_KLINE_LIMIT = 40
from trend_bot.four_hour import (
    breakout,
    cancel_reason,
    chart_read,
    dhaka_day,
    entry_ready,
    plan_from_setup,
    prior_quote_volume,
)
from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook, chart_pending_setup, public_pending_setups
from trend_bot.chart_patterns import read_chart_pattern
from trend_bot.two_hour import TwoHourWatch


def signal_volume(signal: dict) -> float:
    return float(signal.get("quote_volume") or 0)


class Engine:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.keys = KeyStore(data_dir / "binance_keys.json")
        self.book = LiveBook(data_dir / "live.json")
        self.api = BinancePublic()
        self.lock = threading.Lock()
        self.scan_lock = threading.Lock()
        self.running = False
        self.thread: threading.Thread | None = None
        self.last_scan_at = 0
        self.last_error = ""
        self._away: dict[str, int] = {}
        self.api_ok = False
        self.universe: list[dict] = []
        self.signals: list[dict] = []
        self.selected = "BTCUSDT"
        self.scan_sec = 2
        # Missing saved state stays paused. Auto orders run only for the 4h rule.
        saved_auto = self.book.state.get("auto_trade")
        rule = self.book.state.get("signal_rule")
        self.auto_trade = bool(saved_auto) and rule == "four_hour_inside"
        self.started_at = int(time.time())
        self.two_hour = TwoHourWatch(self.api, self.started_at)
        self._day_volume: dict[str, tuple[int, float | None]] = {}
        self._day_bars: dict[str, list[tuple[int, float]]] = {}
        self._day_lock = threading.Lock()
        self._seed_bucket = 0
        self._seed_used = 0
        self._sync_at = 0.0
        self._marks_at = 0.0
        self._chart_cache: dict[tuple[str, str], dict] = {}
        self.book.entry_guard = self.confirm_zone_entry
        self._connect_saved_keys()

    def _connect_saved_keys(self) -> None:
        key, secret = self.keys.load()
        if not key or not secret:
            return
        try:
            self.book.connect(key, secret)
        except Exception as exc:
            self.last_error = str(exc)

    def save_keys(self, api_key: str, api_secret: str) -> dict:
        api_key = (api_key or "").strip()
        api_secret = (api_secret or "").strip()
        if len(api_key) < 8 or len(api_secret) < 8:
            raise RuntimeError("API key and secret are required")
        self.book.connect(api_key, api_secret)
        self.keys.save(api_key, api_secret)
        return {"ok": True, **self.keys.public(), "wallet": self.book.wallet}

    def clear_keys(self) -> dict:
        self.book.disconnect()
        self.keys.clear()
        return {"ok": True, **self.keys.public()}

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self.book.seed_reentry_blocks()
        self.book.drop_signal_blocks()
        self.thread = threading.Thread(target=self._loop, name="trend-bot", daemon=True)
        self.thread.start()
        # Its own thread, so a slow 2h read cannot delay the 4h scan or a 4h entry.
        threading.Thread(target=self._loop_two_hour, name="trend-bot-2h", daemon=True).start()

    def stop(self) -> None:
        self.running = False
        try:
            self.api.close()
        except Exception:
            pass
        self.book.disconnect()

    def _loop(self) -> None:
        while self.running:
            try:
                self.scan()
            except Exception as exc:
                self.last_error = str(exc)
            time.sleep(self.scan_sec)

    def _loop_two_hour(self) -> None:
        while self.running:
            try:
                with self.lock:
                    rows = [(row["symbol"], float(row.get("price") or 0)) for row in self.signals]
                    scanned_at = self.last_scan_at
                self.two_hour.step(rows, scanned_at)
            except Exception as exc:
                self.two_hour.error = f"2h read failed: {exc}"
            time.sleep(self.scan_sec)

    def confirm_zone_entry(self, signal: dict) -> dict | None:
        """Recheck the 4h retest on the executable price. None means do not send the order."""
        plan = plan_from_setup(signal)
        if plan is None or plan.side not in {"LONG", "SHORT"}:
            return None
        now = int(time.time())
        price = float(self.api.last_price(plan.symbol) or 0)
        minutes = self._retest_minutes(plan.symbol)
        volume = self._cached_day_volume(plan.symbol, now)
        if volume is None or volume < 20_000_000:
            return None
        why = cancel_reason(plan, price, minutes, now, True)
        if why or not entry_ready(plan, price, now):
            return None
        mark = float(self.api.mark_price(plan.symbol) or 0)
        if mark <= 0 or plan.sign * (mark - plan.stop) <= 0:
            return None
        checked = dict(signal)
        checked["entry"] = price
        checked["price"] = price
        checked["stop"] = plan.stop
        checked["take"] = plan.take
        checked["quote_volume"] = volume
        checked["entry_ok"] = True
        checked["side"] = plan.side
        checked["fixed_stop"] = True
        checked["hard_notional"] = 30
        checked["size_price"] = plan.high
        return checked

    def _with_open_pairs(self, uni: list[dict]) -> list[dict]:
        seen = {row["symbol"] for row in uni}
        extra = []
        for pos in self.book.snapshot().get("open") or []:
            sym = str(pos.get("symbol") or "")
            if not sym or sym in seen:
                continue
            try:
                extra.append(self.api.ticker_row(sym))
            except Exception as exc:
                self.last_error = f"{sym}: {exc}"
                extra.append({"symbol": sym, "price": 0, "change_pct": 0, "quote_volume": 0, "bucket": "OPEN"})
            seen.add(sym)
        return uni + extra

    def scan(self) -> None:
        if not self.scan_lock.acquire(blocking=False):
            return
        try:
            self._scan()
        finally:
            self.scan_lock.release()

    def _retest_minutes(self, symbol: str) -> list[dict]:
        """Short window for breach and target checks. This is not the 24h volume pull."""
        return self.api.klines(symbol, "1m", RETEST_KLINE_LIMIT, max_age=5)

    def _closed_minutes(self, bars: list[dict], now: int) -> list[tuple[int, float]]:
        rows = []
        for bar in bars or []:
            stamp = int(bar.get("time") or 0)
            quote = bar.get("quote_volume")
            if stamp <= 0 or stamp % 60 or stamp + 60 > now or quote is None:
                continue
            rows.append((stamp, float(quote)))
        rows.sort()
        return rows

    def _window_volume(self, rows: list[tuple[int, float]], now: int) -> float | None:
        if len(rows) < 1440:
            return None
        window = rows[-1440:]
        expected = now - (now % 60) - 60
        if window[-1][0] != expected:
            return None
        if window[-1][0] - window[0][0] != 1439 * 60:
            return None
        return sum(quote for _, quote in window)

    def _cached_day_volume(self, symbol: str, now: int) -> float | None:
        """Seed the prior day once, then roll forward with a few new minutes."""
        bucket = now - (now % 60)
        with self._day_lock:
            hit = self._day_volume.get(symbol)
            if hit and hit[0] == bucket:
                return hit[1]
            rows = list(self._day_bars.get(symbol) or [])
        expected = bucket - 60
        if rows and rows[-1][0] == expected - 60:
            fresh = self._closed_minutes(self.api.klines(symbol, "1m", DAY_ROLL_LIMIT, max_age=5), now)
            known = {stamp for stamp, _ in rows}
            for stamp, quote in fresh:
                if stamp not in known and stamp > rows[-1][0]:
                    rows.append((stamp, quote))
            rows = rows[-1440:]
            volume = self._window_volume(rows, now)
            if volume is not None:
                with self._day_lock:
                    self._day_bars[symbol] = rows
                    self._day_volume[symbol] = (bucket, volume)
                return volume
        with self._day_lock:
            if self._seed_bucket != bucket:
                self._seed_bucket = bucket
                self._seed_used = 0
            if self._seed_used >= DAY_SEED_PER_MINUTE:
                return None
            self._seed_used += 1
        bars = self.api.klines(symbol, "1m", DAY_KLINE_LIMIT, max_age=55)
        rows = self._closed_minutes(bars, now)[-1440:]
        volume = self._window_volume(rows, now)
        if volume is None:
            volume = prior_quote_volume(bars, now)
        with self._day_lock:
            if volume is not None:
                self._day_bars[symbol] = rows
            self._day_volume[symbol] = (bucket, volume)
        return volume

    def _four_hour_row(self, row: dict) -> dict:
        symbol = row["symbol"]
        now = int(time.time())
        bars = self.api.klines(symbol, "4h", 8, max_age=20)
        pending = self.book.pending_setups().get(symbol) if self.book.ready() else None
        plan = breakout(symbol, bars, now)
        volume = None
        if plan or pending:
            volume = self._cached_day_volume(symbol, now)
        read = chart_read(
            symbol, bars, now, float(row.get("price") or 0), pending, self.started_at, **self._issue_status(plan)
        )
        out = {**row, **read}
        # Only the open chart needs the lines. The board is sent every second.
        out.pop("levels", None)
        # Confirmation volume is the prior 1,440 closed minutes. Ticker volume is not a substitute.
        out["quote_volume"] = float(volume) if volume is not None else 0.0
        out["plan"] = plan
        out["stale"] = False
        return out

    def _issue_status(self, plan) -> dict:
        """Why a confirmed 4h plan is not a signal. Display only: reads saved state and cached volume."""
        if plan is None:
            return {}
        if self.book.setup_issued(plan.key):
            return {"was_issued": True}
        with self._day_lock:
            hit = self._day_volume.get(plan.symbol)
        volume = hit[1] if hit else None
        if any(p["symbol"] == plan.symbol for p in self.book.snapshot().get("open") or []):
            gate = "This coin already has an open trade."
        elif not self.auto_trade:
            gate = "Auto is paused."
        elif volume is None:
            gate = "The 24h volume check is not complete."
        elif volume < 20_000_000:
            gate = f"24h volume is {volume / 1e6:.1f}M USDT; the minimum is 20M."
        elif self.book.issued_today(dhaka_day(int(time.time()))) >= 2:
            gate = "Both 4h plans for today are used."
        else:
            gate = "The next scan will check it."
        return {"gate": gate}

    def _review_four_hour(self) -> None:
        now = int(time.time())
        open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
        for symbol, setup in list(self.book.pending_setups().items()):
            if symbol in open_syms:
                self.book.drop_setup(symbol)
                continue
            if self.book.setup_consumed(setup):
                self.book.drop_setup(symbol, "setup already used")
                continue
            plan = plan_from_setup(setup)
            if plan is None or str(setup.get("pattern_tf") or "") != "4h":
                self.book.drop_setup(symbol, "stale")
                continue
            if now >= plan.expires:
                self.book.drop_setup(symbol, "expired")
                continue
            try:
                price = float(self.api.last_price(symbol) or 0)
                minutes = self._retest_minutes(symbol)
                volume = self._cached_day_volume(symbol, now)
            except Exception as exc:
                self.last_error = f"{symbol}: {exc}"
                continue
            if volume is None:
                continue
            why = cancel_reason(plan, price, minutes, now, volume >= 20_000_000)
            if why:
                self.book.drop_setup(symbol, why)

    def _issue_four_hour(self, signals: list[dict]) -> None:
        now = int(time.time())
        day = dhaka_day(now)
        open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
        pending = self.book.pending_setups()
        ready = []
        for row in signals:
            plan = row.get("plan")
            if plan is None or row.get("stale"):
                continue
            if now < plan.confirmed or now >= plan.expires:
                continue
            # A confirmation that closed before this process started is a restart catch-up.
            if plan.confirmed < self.started_at:
                continue
            if plan.symbol in open_syms or plan.symbol in pending:
                continue
            if self.book.setup_issued(plan.key):
                continue
            if float(row.get("quote_volume") or 0) < 20_000_000:
                continue
            ready.append(row)
        ready.sort(key=lambda row: (-float(row.get("quote_volume") or 0), row["symbol"]))
        for row in ready:
            if self.book.issued_today(day) >= 2:
                break
            plan = row["plan"]
            if not self.book.record_issue(day, plan.key):
                continue
            self.book.save_setup(plan.as_setup(float(row.get("quote_volume") or 0)))

    def _try_four_hour_entries(self) -> None:
        now = int(time.time())
        pending = list(self.book.pending_setups().values())
        pending.sort(key=lambda row: float(row.get("quote_volume") or 0), reverse=True)
        for setup in pending:
            plan = plan_from_setup(setup)
            if plan is None:
                continue
            try:
                price = float(self.api.last_price(plan.symbol) or 0)
                minutes = self._retest_minutes(plan.symbol)
                volume = self._cached_day_volume(plan.symbol, now)
            except Exception as exc:
                self.last_error = str(exc)
                continue
            if volume is None or volume < 20_000_000:
                continue
            if cancel_reason(plan, price, minutes, now, True) or not entry_ready(plan, price, now):
                continue
            try:
                mark = float(self.api.mark_price(plan.symbol) or 0)
            except Exception as exc:
                self.last_error = str(exc)
                continue
            if mark <= 0 or plan.sign * (mark - plan.stop) <= 0:
                self.book.drop_setup(plan.symbol, "mark_beyond_stop")
                continue
            order = {
                **setup,
                "entry": price,
                "price": price,
                "entry_ok": True,
                "quote_volume": volume,
                "fixed_stop": True,
                "hard_notional": 30,
                "size_price": plan.high,
            }
            try:
                opened = self.book.open_trade(order)
            except Exception as exc:
                self.last_error = str(exc)
                opened = None
            if opened:
                self.book.drop_setup(plan.symbol)

    def _scan(self) -> None:
        if self.book.ready():
            try:
                self._sync_book(force=True)
            except Exception as exc:
                self.last_error = str(exc)
        uni = self._with_open_pairs(self.api.top_movers(MOVERS_PER_SIDE, min_quote_volume=20_000_000))
        self.api_ok = True
        previous = {row["symbol"]: row for row in self.signals}
        signals: list[dict] = []
        scan_error = ""
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(self._four_hour_row, row): row for row in uni}
            for fut in as_completed(futs):
                row = futs[fut]
                sym = row["symbol"]
                try:
                    signals.append(fut.result())
                except Exception as exc:
                    scan_error = f"{sym}: {exc}"
                    self.last_error = scan_error
                    old = previous.get(sym)
                    if old:
                        signals.append({**old, **row, "stale": True, "plan": None})
        if not scan_error:
            self.last_error = ""
        order = {row["symbol"]: i for i, row in enumerate(uni)}
        signals.sort(key=lambda s: order.get(s["symbol"], 99))
        if self.book.ready() and self.auto_trade:
            try:
                self.book.adopt_missing(signals)
            except Exception as exc:
                self.last_error = str(exc)
            # Existing positions keep their own stop and target. No swing or flip close.
            self._review_four_hour()
            self._issue_four_hour(signals)
            self._try_four_hour_entries()
        open_pos = {p["symbol"]: p for p in self.book.snapshot().get("open") or []}
        pending_now = self.book.pending_setups() if self.book.ready() else {}
        for s in signals:
            pos = open_pos.get(s["symbol"])
            pending = pending_now.get(s["symbol"])
            # Issue uses the raw plan. The board shows a trade signal only after that plan is issued.
            if pending:
                s["side"] = str(pending.get("side") or "WAIT")
                s["reason"] = str(pending.get("reason") or "Pending 4h retest.")
                s["entry_ok"] = True
                s["pattern"] = "inside bar breakout"
                s["pattern_tf"] = "4h"
                s["zone_low"] = float(pending.get("zone_low") or 0)
                s["zone_high"] = float(pending.get("zone_high") or 0)
                s["issue_state"] = "issued"
                s["fresh"] = not s.get("stale")
            else:
                s["fresh"] = False
                if s.get("side") in {"LONG", "SHORT"}:
                    s["side"] = "WAIT"
                    s["entry_ok"] = False
            s.pop("plan", None)
            if not pos:
                s["hold"] = ""
                s["hold_reason"] = ""
            else:
                s["hold"] = "HOLD"
                s["hold_reason"] = "Open trade stays on its own stop and target."
        with self.lock:
            self.universe = uni
            self.signals = signals
            self.last_scan_at = int(time.time())
            open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
            if signals and self.selected not in {s["symbol"] for s in signals} and self.selected not in open_syms:
                self.selected = signals[0]["symbol"]

    def _sync_book(self, force: bool = False) -> None:
        if not self.book.ready():
            return
        now = time.time()
        if not force and now - self._sync_at < 1:
            return
        self.book.sync()
        self._sync_at = now

    def refresh_marks(self) -> None:
        if not self.book.ready():
            return
        now = time.time()
        if now - self._marks_at < 0.8:
            return
        if not self.book.sync_marks():
            self._sync_book(force=True)
        self._marks_at = time.time()

    def chart(self, symbol: str, interval: str = "4h") -> dict:
        allowed = {"1m", "5m", "15m", "1h", "2h", "4h"}
        interval = interval if interval in allowed else "4h"
        try:
            return self._chart_live(symbol, interval)
        except Exception as exc:
            self.last_error = f"{symbol}: {exc}"
            cached = self._chart_cache.get((symbol, interval))
            if cached:
                return {**cached, "stale": True}
            raise

    def _chart_live(self, symbol: str, interval: str) -> dict:
        bars = self.api.klines(symbol, interval, 250, max_age=2)
        if interval == "2h":
            return self._chart_two_hour(symbol, bars)
        bars_4h = bars if interval == "4h" else self.api.klines(symbol, "4h", 8, max_age=20)
        cached = next((s for s in self.signals if s["symbol"] == symbol), None) or {}
        live_px = float(cached.get("price") or 0)
        if not live_px:
            try:
                live_px = float(self.api.last_price(symbol) or 0)
            except Exception:
                live_px = 0.0
        pending = chart_pending_setup(
            self.book.pending_setups(),
            symbol,
            {**cached, "symbol": symbol, "price": live_px},
        )
        now = int(time.time())
        read = chart_read(
            symbol, bars_4h, now, live_px, pending, self.started_at,
            **self._issue_status(breakout(symbol, bars_4h, now)),
        )
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        markers = []
        marker_time = int(read.get("pattern_time") or 0)
        if marker_time and bars:
            containing = [bar for bar in bars if int(bar["time"]) <= marker_time]
            if containing:
                marker_time = int(containing[-1]["time"])
        if marker_time:
            markers.append({
                "time": marker_time,
                "text": "inside bar breakout",
                "position": "belowBar" if read.get("side") == "LONG" else "aboveBar",
                "color": "#3dd68c" if read.get("side") == "LONG" else "#ff6b7a",
                "shape": "arrowUp" if read.get("side") == "LONG" else "arrowDown",
            })
        ov = {
            "support": read.get("support") or 0,
            "resistance": read.get("resistance") or 0,
            "support_note": read.get("support_note") or "",
            "resistance_note": read.get("resistance_note") or "",
            "pattern": read.get("pattern") or "",
            "markers": markers,
            "plan_steps": read.get("plan_steps") or [],
            "zone_low": read.get("zone_low") or 0,
            "zone_high": read.get("zone_high") or 0,
        }
        # Display only. Uses the 4h candles already loaded for this chart. Never a plan.
        if interval == "4h":
            ov["chart_pattern"] = read_chart_pattern(bars, now)
        sig = {**cached, **read, "symbol": symbol}
        payload = {
            "symbol": symbol,
            "interval": interval,
            "bars": bars,
            "overlays": ov,
            "signal": sig,
            "position": pos,
            "pending": pending,
            "price": live_px or (float(bars[-1]["close"]) if bars else 0.0),
            "analyzed_at": int(time.time()),
            "live": True,
        }
        self._chart_cache[(symbol, interval)] = payload
        return payload

    def _chart_two_hour(self, symbol: str, bars: list[dict]) -> dict:
        """2h view. Any 4h order on this coin is reported beside the read, never as a 2h setup."""
        now = int(time.time())
        row = next((s for s in self.signals if s["symbol"] == symbol), None) or {}
        price = float(row.get("price") or 0) or (float(bars[-1]["close"]) if bars else 0.0)
        read = self.two_hour.chart(symbol, bars, now, price)
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        held = self.book.pending_setups().get(symbol)
        payload = {
            "symbol": symbol,
            "interval": "2h",
            "bars": bars,
            "overlays": {},
            "signal": read,
            "position": None,
            "pending": None,
            "four_hour_order": (
                {"kind": "open", "side": pos.get("side")} if pos
                else {"kind": "pending", "side": held.get("side")} if held else None
            ),
            "price": price,
            "analyzed_at": now,
            "live": True,
        }
        self._chart_cache[(symbol, "2h")] = payload
        return payload

    def state(self) -> dict:
        if self.book.ready():
            try:
                self._sync_book()
            except Exception as exc:
                self.last_error = str(exc)
        snap = self.book.snapshot()
        with self.lock:
            signals = list(self.signals)
            selected = self.selected
            last_scan = self.last_scan_at
            err = self.last_error or self.book.last_error
        longs = sum(1 for s in signals if s.get("side") == "LONG")
        shorts = sum(1 for s in signals if s.get("side") == "SHORT")
        keys = self.keys.public()
        return {
            "ok": True,
            "product": "Trend Bot",
            "mode": "LIVE",
            "live_orders": bool(keys["configured"] and self.book.ready()),
            "keys": keys,
            "strategy": "Closed aligned 4h inside-bar breakout, both sides. Retest in the zone after 60s and before 30m. Fixed stop 0.95% behind the mother edge. Target 4R from the fill. Max 2 issued plans per Dhaka day.",
            "universe": f"Futures top {MOVERS_PER_SIDE} gainers + top {MOVERS_PER_SIDE} losers, 20M+ volume, plus open trades",
            "movers_per_side": MOVERS_PER_SIDE,
            "auto_trade": bool(self.auto_trade),
            "signal_rule": self.book.state.get("signal_rule") or "",
            "hard_notional": 30,
            "issued_today": self.book.issued_today(dhaka_day(int(time.time()))),
            "min_quote_volume": 20_000_000,
            "chart_refresh_sec": 1,
            "scan_sec": self.scan_sec,
            "rr_target": 4.0,
            "risk_per_trade_pct": 0.5,
            "margin_usdt": self.book.margin_usdt,
            "leverage": self.book.leverage,
            "max_open": self.book.max_open,
            "selected": selected,
            "last_scan_at": last_scan,
            "scan_age_sec": int(time.time() - last_scan) if last_scan else None,
            "api_ok": self.api_ok,
            "error": err,
            "longs": longs,
            "shorts": shorts,
            "signals": signals,
            "two_hour": self.two_hour.public(len(signals)),
            **snap,
            "rr_target": 4.0,
            "pending_setups": public_pending_setups(self.book.pending_setups(), signals),
            "pending_count": len(self.book.pending_setups()),
        }
