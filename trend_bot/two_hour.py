"""2h inside-bar analysis. Display only: this module has no order book, keys, or signed client."""

from __future__ import annotations

import logging
import threading
import time
import httpx

from dataclasses import replace

from trend_bot.four_hour import (
    MIN_QUOTE,
    RETEST_DELAY,
    Plan,
    cancel_reason,
    closed_aligned,
    dhaka_clock,
    entry_ready,
    setup_view,
    show_price,
)

TWO_HOURS = 2 * 3600
KLINE_LIMIT = 16
DAY_BARS = 12
# One 2h kline call is weight 1. Read every unread coin in the same pass.
# Sequential, so a rate-limit reply stops the rest of the pass.
SETTLE_SEC = 3
RETRY_SEC = 10
SCAN_FRESH_SEC = 30
WATCH_GAP_SEC = 30
# First allowed entry minute starts 60s after the close. Finish the reads before that.
CLOSE_READ_DEADLINE_SEC = 60
LOG = logging.getLogger("trend_bot.two_hour")

STATUS = {
    "wait": "WAIT",
    "updating": "Updating",
    "inside_ready": "Inside bar ready",
    "low_volume": "blocked, low volume",
    "startup_skip": "before start",
    "waiting": "waiting for retest",
    "retest": "retest reached",
    "breached": "cancelled",
    "target_passed": "cancelled",
    "expired": "expired",
}
ACTIVE = {"inside_ready", "waiting", "retest"}


def day_volume(bars: list[dict], confirmed: int) -> float | None:
    """Quote volume of the 24h before confirmation, from twelve contiguous closed 2h bars."""
    by_time = {int(bar.get("time") or 0): bar.get("quote_volume") for bar in bars or []}
    total = 0.0
    for back in range(1, DAY_BARS + 1):
        quote = by_time.get(confirmed - back * TWO_HOURS)
        if quote is None:
            return None
        total += float(quote)
    return total


def next_event(plan: Plan, price: float, now: int) -> str:
    """The first thing that ends the wait for a retest. Empty while still waiting."""
    why = cancel_reason(plan, price, [], now, True)
    if why:
        return why
    return "retest" if entry_ready(plan, price, now) else ""


def read_two_hour(
    symbol: str, bars: list[dict], now: int, price: float, started_at: int = 0, track: dict | None = None, limits: dict | None = None
) -> dict:
    """One coin's 2h read. `track` is what the watcher has already seen for this plan."""
    view = setup_view(symbol, bars, now, TWO_HOURS, limits=limits)
    plan: Plan | None = view["plan"]
    if plan is not None:
        # Same pending cancel distance as a 2H trade. 4H plans are not read here.
        cancel_r = float((limits or {}).get("cancel_r", 2.0))
        plan = replace(plan, take=plan.level + plan.sign * cancel_r * abs(plan.level - plan.stop))
    mother, inside, bar = view["mother"], view["inside"], view["bar"]
    state = "inside_ready" if view["stage"] == "inside_ready" else "wait"
    reason = view["reason"]
    retest = "WAIT"
    volume = None
    if plan:
        seen = track if track and track.get("key") == plan.key else {}
        volume = day_volume(bars, plan.confirmed)
        event = seen.get("event") or next_event(plan, price, now)
        at = f" at {dhaka_clock(seen['at'])} Dhaka" if seen.get("at") else ""
        window = f"{dhaka_clock(plan.confirmed + RETEST_DELAY)} to {dhaka_clock(plan.expires)} Dhaka"
        if started_at and plan.confirmed < started_at:
            state, reason = "startup_skip", "2h breakout confirmed before this process started, so its retest was not watched."
        elif volume is None or volume < MIN_QUOTE:
            state = "low_volume"
            retest = "FAIL"
            amount = "is not complete" if volume is None else f"was {volume / 1e6:.1f}M USDT"
            reason = f"2h breakout confirmed, but prior 24h volume {amount}; the minimum is 10M."
        elif event == "retest":
            state, retest = "retest", "PASS"
            reason = f"Price reached the 2h retest zone{at}."
        elif event == "breached":
            state, retest = "breached", "FAIL"
            reason = f"Price went back through the mother level{at}. The 2h setup is cancelled."
        elif event == "target_passed":
            state, retest = "target_passed", "FAIL"
            reason = f"Price passed the target before a retest{at}. The 2h setup is cancelled."
        elif event == "expired":
            state, retest = "expired", "FAIL"
            reason = "The 2h retest window closed without a seen retest."
        else:
            state = "waiting"
            reason = f"2h breakout confirmed. Waiting for price to return to the zone, {window}."
        if seen.get("partial") and state in {"waiting", "retest", "expired"}:
            reason += " Price was not watched for the whole window."
    setup_side = plan.side if plan else ""
    text = STATUS[state]
    return {
        "symbol": symbol,
        "analysis_tf": "2h",
        "analysis_only": True,
        # A 2h read is never a trade signal, so the shared signal fields stay neutral.
        "side": "WAIT",
        "entry_ok": False,
        "fresh": False,
        "setup_side": setup_side,
        "state": state,
        "active": state in ACTIVE,
        "status_text": f"{setup_side} {text}" if setup_side else text,
        "reason": reason,
        "price": price,
        "quote_volume": float(volume or 0),
        "support": float(mother["low"]) if mother else 0.0,
        "resistance": float(mother["high"]) if mother else 0.0,
        "support_note": "mother low" if mother else "unclear",
        "resistance_note": "mother high" if mother else "unclear",
        "mother_time": int(mother["time"]) if mother else 0,
        "inside_time": int(inside["time"]) if inside else 0,
        "breakout_time": int(bar["time"]) if bar else 0,
        "zone_low": plan.low if plan else 0.0,
        "zone_high": plan.high if plan else 0.0,
        "levels": view["levels"],
        "confirmed": plan.confirmed if plan else 0,
        "expires_at": plan.expires if plan else 0,
        "next_close": now - now % TWO_HOURS + TWO_HOURS,
        "plan_steps": [
            {"n": 1, "name": "closed 2h", "state": view["closed"], "detail": view["closed_note"]},
            {"n": 2, "name": "inside bar", "state": view["inside_state"], "detail": view["inside_note"]},
            {"n": 3, "name": "breakout close", "state": view["breakout_state"], "detail": view["breakout_note"]},
            {"n": 4, "name": "retest", "state": retest, "detail": f"Zone {show_price(plan.low)} to {show_price(plan.high)}." if plan else "Needs a breakout close first."},
        ],
    }


class TwoHourWatch:
    """Reads each coin once per 2h close and follows its retest on prices the 4h scan already has."""

    def __init__(self, api, started_at: int) -> None:
        self.api = api
        self.started_at = started_at
        self.lock = threading.Lock()
        self.bars: dict[str, tuple[int, list[dict]]] = {}
        self.retry: dict[str, int] = {}
        self.tracks: dict[str, dict] = {}
        self.reads: dict[str, dict] = {}
        self.paused_until = 0
        self.error = ""
        self.limits = None
        self._logged_close = 0
        self.read_at: dict[str, int] = {}

    def step(self, rows: list[tuple[str, float]], scanned_at: int, now: int | None = None) -> None:
        now = int(time.time()) if now is None else now
        # A late 4h scan means the exchange is slow or refusing requests. Do not add to it.
        if not rows or now - scanned_at > SCAN_FRESH_SEC:
            return
        self._fetch([symbol for symbol, _ in rows], now)
        boundary = now - now % TWO_HOURS
        self._log_close(rows, boundary, now)
        reads = {}
        for symbol, price in rows:
            held = self.bars.get(symbol)
            if not held:
                continue
            ready, bars = held
            if ready != boundary:
                reads[symbol] = {**self._read(symbol, bars, ready, price), "state": "updating", "active": False,
                                 "status_text": STATUS["updating"], "reason": "Waiting for the newly closed 2h candle."}
                continue
            self._watch(symbol, bars, now, price)
            reads[symbol] = self._read(symbol, bars, now, price)
        with self.lock:
            self.reads = reads
        listed = {symbol for symbol, _ in rows}
        for symbol in [s for s, (ready, _) in self.bars.items() if s not in listed and ready != boundary]:
            self.bars.pop(symbol, None)
            self.tracks.pop(symbol, None)
            self.retry.pop(symbol, None)

    def _read(self, symbol: str, bars: list[dict], now: int, price: float) -> dict:
        return read_two_hour(symbol, bars, now, price, self.started_at, self.tracks.get(symbol), self.limits)

    def catching_up(self, symbols: list[str], now: int) -> bool:
        boundary = now - now % TWO_HOURS
        if now < boundary + SETTLE_SEC or now >= boundary + CLOSE_READ_DEADLINE_SEC:
            return False
        return any((self.bars.get(symbol) or (0,))[0] != boundary for symbol in symbols)

    def _weight_allows(self, need: int) -> bool:
        left = getattr(self.api, "weight_left", None)
        if left is None:
            return True
        try:
            return int(left()) >= need
        except Exception:
            return True

    def _fetch(self, symbols: list[str], now: int) -> None:
        boundary = now - now % TWO_HOURS
        if now < self.paused_until or now < boundary + SETTLE_SEC:
            return
        pending = [
            symbol for symbol in symbols
            if (self.bars.get(symbol) or (0,))[0] != boundary and now >= self.retry.get(symbol, 0)
        ]
        if not pending:
            return
        # 4H and 2H share the soft cap. At a shared close the 4H read leaves this pass its weight.
        # Unread coins are retried on the next step, still before the entry minute when the cap allows.
        allowed = []
        for symbol in pending:
            if not self._weight_allows(len(allowed) + 1):
                break
            allowed.append(symbol)
        if not allowed:
            self.error = "2h read waiting for request weight"
            return

        def read_one(symbol: str):
            bars = self.api.klines(symbol, "2h", KLINE_LIMIT, max_age=0, tries=1)
            return symbol, bars

        results = []
        for symbol in allowed:
            try:
                results.append(read_one(symbol))
            except Exception as exc:
                status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else 0
                if status in {418, 429, 403}:
                    self.paused_until = now + {418: 1800, 429: 600, 403: 1800}[status]
                    self.error = f"2h read paused until {dhaka_clock(self.paused_until)} Dhaka ({status})"
                    break
                # A slow or failed coin is not judged. The others keep their reads.
                self.retry[symbol] = now + RETRY_SEC
                self.error = f"2h read failed: {symbol}"
        for symbol, bars in results:
            # The new forming bar proves the previous one is final. Do not judge an unfinished candle.
            closed = closed_aligned(bars, now, TWO_HOURS)
            forming = bool(bars) and int(bars[-1].get("time") or 0) == boundary
            if not forming or not closed or int(closed[-1]["time"]) != boundary - TWO_HOURS:
                self.retry[symbol] = now + RETRY_SEC
                continue
            self.bars[symbol] = (boundary, bars)
            self.read_at[symbol] = now
            self.error = ""

    def _log_close(self, rows: list[tuple[str, float]], boundary: int, now: int) -> None:
        if self._logged_close == boundary or now < boundary + SETTLE_SEC:
            return
        symbols = [symbol for symbol, _ in rows]
        if not symbols or any((self.bars.get(symbol) or (0,))[0] != boundary for symbol in symbols):
            return
        parts = []
        for symbol in symbols:
            read_at = self.read_at.get(symbol, now)
            parts.append(f"{symbol}+{read_at - boundary}s")
        LOG.info("2h close read %s coins in %ss: %s", len(symbols), now - boundary, " ".join(parts))
        LOG.info("2h close used weight %s", int(getattr(self.api, "used_weight_1m", 0) or 0))
        self._logged_close = boundary

    def _watch(self, symbol: str, bars: list[dict], now: int, price: float) -> None:
        plan = setup_view(symbol, bars, now, TWO_HOURS, limits=self.limits)["plan"]
        if not plan:
            return
        track = self.tracks.get(symbol)
        if not track or track["key"] != plan.key:
            track = {"key": plan.key, "event": "", "at": 0, "seen": plan.confirmed + RETEST_DELAY, "partial": False}
            self.tracks[symbol] = track
        if track["event"]:
            return
        if now - track["seen"] > WATCH_GAP_SEC:
            track["partial"] = True
        track["seen"] = max(now, track["seen"])
        event = next_event(plan, price, now) if price > 0 else ""
        if event:
            track.update(event=event, at=now)

    def chart(self, symbol: str, bars: list[dict], now: int, price: float) -> dict:
        """Same read for the open 2h chart, from the candles that chart already loaded."""
        return self._read(symbol, bars, now, price)

    def public(self, total: int) -> dict:
        now = int(time.time())
        with self.lock:
            reads = dict(self.reads)
        return {
            "analysis_only": True,
            "covered": sum(1 for row in reads.values() if row["state"] != "updating"),
            "total": total,
            "active": sum(1 for row in reads.values() if row["active"]),
            "next_close": now - now % TWO_HOURS + TWO_HOURS,
            "error": self.error if now < self.paused_until else "",
            "rows": {
                symbol: {key: row[key] for key in ("state", "active", "setup_side", "status_text", "reason", "zone_low", "zone_high", "expires_at")}
                for symbol, row in reads.items()
            },
        }
