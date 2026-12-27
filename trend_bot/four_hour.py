"""Live 4h inside-bar breakout. Closed aligned bars only. No orders."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

FOUR_HOURS = 4 * 3600
DAY_ZONE = ZoneInfo("Asia/Dhaka")
TARGET_R = 4.0
STOP_GAP = 0.0095
MIN_RISK = 0.009
MAX_RISK = 0.0125
MIN_QUOTE = 20_000_000
RETEST_DELAY = 60
RETEST_WINDOW = 1800
HARD_NOTIONAL = 30.0
MAX_ISSUED_PER_DAY = 2
# Shown on the chart. The rule itself tests the same 0.05% to 0.25% range in breakout().
BREAK_MIN = 0.0005
BREAK_MAX = 0.0025


@dataclass(frozen=True)
class Plan:
    symbol: str
    side: str
    confirmed: int
    candle: int
    mother: int
    low: float
    high: float
    stop: float
    take: float
    rationale: str

    @property
    def expires(self) -> int:
        return self.confirmed + RETEST_WINDOW

    @property
    def sign(self) -> int:
        return 1 if self.side == "LONG" else -1

    @property
    def level(self) -> float:
        return self.low if self.sign == 1 else self.high

    @property
    def key(self) -> str:
        return f"{self.symbol}:{self.side}:{self.mother}:{self.level}"

    def target(self, price: float) -> float:
        return price + TARGET_R * (price - self.stop)

    def in_zone(self, price: float) -> bool:
        return 0 < self.low <= price <= self.high

    def valid(self, price: float, min_risk: float = MIN_RISK, max_risk: float = MAX_RISK) -> bool:
        if not self.in_zone(price) or self.stop <= 0 or self.target(price) <= 0:
            return False
        risk = self.sign * (price - self.stop) / price
        return min_risk <= risk <= max_risk

    def as_setup(self, quote_volume: float, tf: str = "4h") -> dict:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "zone_low": self.low,
            "zone_high": self.high,
            "support": self.level if self.side == "LONG" else 0.0,
            "resistance": self.level if self.side == "SHORT" else 0.0,
            "level": self.level,
            "stop": self.stop,
            "take": self.take,
            "rr": TARGET_R,
            "pattern": "inside bar breakout",
            "pattern_tf": tf,
            "pattern_time": self.candle,
            "mother_time": self.mother,
            "confirm_close_at": self.confirmed,
            "confirmed": self.confirmed,
            "expires_at": self.expires,
            "quote_volume": float(quote_volume),
            "size_price": self.high,
            "hard_notional": HARD_NOTIONAL,
            "fixed_stop": True,
            "setup_key": self.key if tf == "4h" else f"{tf}:{self.key}",
            "reason": self.rationale,
            "plan": asdict(self),
        }


def closed_aligned(bars: list[dict], now: int, step: int = FOUR_HOURS) -> list[dict]:
    """Keep exchange-aligned bars whose close is already past."""
    out = []
    for bar in bars or []:
        stamp = int(bar.get("time") or 0)
        if stamp <= 0 or stamp % step:
            continue
        if stamp + step > now:
            continue
        out.append(bar)
    return out


def breakout(symbol: str, bars: list[dict], now: int, step: int = FOUR_HOURS, limits: dict | None = None) -> Plan | None:
    """Same closed inside-bar rule as the tested reference breakout. Orders only ever use the 4h step."""
    limits = limits or {}
    break_min = float(limits.get("break_min", BREAK_MIN))
    break_max = float(limits.get("break_max", BREAK_MAX))
    stop_gap = float(limits.get("stop_gap", STOP_GAP))
    min_risk = float(limits.get("min_risk", MIN_RISK))
    max_risk = float(limits.get("max_risk", MAX_RISK))
    closed = closed_aligned(bars, now, step)
    if len(closed) < 3:
        return None
    mother, inside, bar = closed[-3:]
    confirmed = int(bar["time"]) + step
    if confirmed > now or confirmed % step:
        return None
    # A later close means this confirmation is no longer the live setup bar.
    if now >= confirmed + step:
        return None
    if float(inside["low"]) <= float(mother["low"]) or float(inside["high"]) >= float(mother["high"]):
        return None
    close = float(bar["close"])
    opened = float(bar["open"])
    if close == opened:
        return None
    direction = 1 if close > opened else -1
    edge = "high" if direction == 1 else "low"
    level = float(mother[edge])
    if level <= 0:
        return None
    half = direction * (2 * close - float(bar["high"]) - float(bar["low"]))
    through = direction * (close - level) / level
    if half <= 0 or direction * (opened - level) > 0 or not break_min <= through <= break_max:
        return None
    stop = level - direction * stop_gap * level
    plan = Plan(
        symbol=symbol,
        side="LONG" if direction == 1 else "SHORT",
        confirmed=confirmed,
        candle=int(bar["time"]),
        mother=int(mother["time"]),
        low=min(close, level),
        high=max(close, level),
        stop=stop,
        take=level + TARGET_R * (level - stop),
        rationale=(
            f"{step // 3600}h inside bar; close through mother {edge}; "
            "retest between level and close within 30m; fixed stop, 4R from fill"
        ),
    )
    return plan if plan.valid(close, min_risk, max_risk) and plan.valid(level, min_risk, max_risk) else None


def prior_quote_volume(minutes: list[dict], now: int) -> float | None:
    """Sum the prior 1,440 closed minutes. The forming minute is ignored."""
    closed = []
    for bar in minutes or []:
        stamp = int(bar.get("time") or 0)
        if stamp <= 0 or stamp % 60:
            continue
        if stamp + 60 > now:
            continue
        closed.append(bar)
    if len(closed) < 1440:
        return None
    window = closed[-1440:]
    if int(window[-1]["time"]) + 60 > now:
        return None
    total = 0.0
    for bar in window:
        quote = bar.get("quote_volume")
        if quote is None:
            return None
        total += float(quote)
    return total


def liquid(minutes: list[dict], now: int) -> bool:
    volume = prior_quote_volume(minutes, now)
    return volume is not None and volume >= MIN_QUOTE


def dhaka_day(stamp: int) -> str:
    return datetime.fromtimestamp(int(stamp), DAY_ZONE).strftime("%Y-%m-%d")


def plan_from_setup(setup: dict) -> Plan | None:
    try:
        return Plan(
            symbol=str(setup.get("symbol") or ""),
            side=str(setup.get("side") or ""),
            confirmed=int(setup.get("confirmed") or setup.get("confirm_close_at") or 0),
            candle=int(setup.get("pattern_time") or 0),
            mother=int(setup.get("mother_time") or 0),
            low=float(setup.get("zone_low") or 0),
            high=float(setup.get("zone_high") or 0),
            stop=float(setup.get("stop") or 0),
            take=float(setup.get("take") or 0),
            rationale=str(setup.get("reason") or ""),
        )
    except (TypeError, ValueError):
        return None


def cancel_reason(plan: Plan, price: float, minutes: list[dict], now: int, volume_ok: bool, expires: int | None = None) -> str:
    """Cancel an unfilled plan. A wick through the level or the provisional target cancels."""
    if now >= (plan.expires if expires is None else int(expires)):
        return "expired"
    if now < plan.confirmed:
        return "stale"
    if not volume_ok:
        return "volume"
    if price > 0 and plan.sign * (price - plan.level) < 0:
        return "breached"
    if price > 0 and plan.sign * (price - plan.take) >= 0:
        return "target_passed"
    for bar in minutes or []:
        stamp = int(bar.get("time") or 0)
        if stamp < plan.confirmed or stamp + 60 > now:
            continue
        adverse = float(bar["low"] if plan.sign == 1 else bar["high"])
        favorable = float(bar["high"] if plan.sign == 1 else bar["low"])
        if plan.sign * (adverse - plan.level) < 0:
            return "breached"
        if plan.sign * (favorable - plan.take) >= 0:
            return "target_passed"
    return ""


def entry_ready(plan: Plan, price: float, now: int, delay: int = RETEST_DELAY, expires: int | None = None, min_risk: float = MIN_RISK, max_risk: float = MAX_RISK) -> bool:
    """Retest starts 60s after confirmation and ends before 30 minutes. Price must be inside."""
    end = plan.expires if expires is None else int(expires)
    if now < plan.confirmed + int(delay) or now >= end:
        return False
    return plan.valid(price, min_risk, max_risk)


def size_quantity(zone_high: float, step: float, min_qty: float, min_notional: float) -> float:
    """Hard $30 cap from the worst zone high. Skip when the exchange minimum is above the cap."""
    if zone_high <= 0 or step <= 0:
        return 0.0
    if min_notional > HARD_NOTIONAL or min_qty * zone_high > HARD_NOTIONAL:
        return 0.0
    raw = HARD_NOTIONAL / zone_high
    steps = int(raw / step + 1e-9)
    qty = round(steps * step, 12)
    if qty * zone_high > HARD_NOTIONAL:
        qty -= step
    if qty < min_qty or qty * zone_high < min_notional or qty <= 0:
        return 0.0
    if qty * zone_high > HARD_NOTIONAL + 1e-9:
        return 0.0
    return qty


def minimum_order_reason(
    zone_low: float,
    zone_high: float,
    step: float,
    min_qty: float,
    min_notional: float,
    cap: float,
) -> str:
    """Empty when a capped order meets the exchange minimum at every price in the zone."""
    if zone_low <= 0 or zone_high < zone_low or step <= 0 or cap <= 0:
        return "Not traded: exchange filters unavailable"
    steps = int((cap / zone_high) / step + 1e-9)
    qty = round(steps * step, 12)
    if qty * zone_high > cap:
        qty -= step
    # The low edge is the smallest notional. The high edge is the largest minimum quantity cost.
    need = max(float(min_notional), float(min_qty) * float(zone_high))
    if qty <= 0 or qty + 1e-12 < min_qty or qty * zone_low + 1e-9 < min_notional or qty * zone_high + 1e-9 < min_notional:
        shown = f"{need:.0f}" if abs(need - round(need)) < 0.05 else f"{need:.2f}"
        order = f"{cap:.0f}" if abs(cap - round(cap)) < 0.05 else f"{cap:.2f}"
        return f"Not traded: Binance minimum is ${shown}, bot order is ${order}"
    return ""


def dhaka_clock(stamp: int) -> str:
    return datetime.fromtimestamp(int(stamp), DAY_ZONE).strftime("%H:%M")


def show_price(value: float) -> str:
    size = abs(float(value))
    digits = 2 if size >= 1000 else 4 if size >= 1 else 6
    while size and size < 0.1 and digits < 10:
        size *= 10
        digits += 1
    text = f"{float(value):.{digits}f}"
    return text.rstrip("0").rstrip(".")


def is_inside(mother: dict, inside: dict) -> bool:
    return float(inside["low"]) > float(mother["low"]) and float(inside["high"]) < float(mother["high"])


def breakout_miss(mother: dict, bar: dict) -> str:
    """Why a closed candle after an inside bar is not a breakout. Display only."""
    close, opened = float(bar["close"]), float(bar["open"])
    if close == opened:
        return "the next candle closed flat"
    direction = 1 if close > opened else -1
    level = float(mother["high" if direction == 1 else "low"])
    if level <= 0:
        return "the mother level is not readable"
    edge = "high" if direction == 1 else "low"
    through = direction * (close - level) / level
    if through <= 0:
        return f"the next candle did not close past the mother {edge}"
    if through < 0.0005:
        return f"the close was only {through * 100:.3f}% past the mother {edge}; the minimum is 0.05%"
    if through > 0.0025:
        return f"the close was {through * 100:.2f}% past the mother {edge}; the limit is 0.25%"
    if direction * (opened - level) > 0:
        return f"the candle already opened past the mother {edge}"
    if direction * (2 * close - float(bar["high"]) - float(bar["low"])) <= 0:
        return "the close was in the weak half of its candle"
    return "the stop distance was outside the allowed range"


def outside_note(mother: dict, inside: dict) -> str:
    """Which side of the previous candle the last closed candle broke."""
    parts = []
    if float(inside["high"]) >= float(mother["high"]):
        parts.append(f"high {show_price(inside['high'])} is not below {show_price(mother['high'])}")
    if float(inside["low"]) <= float(mother["low"]):
        parts.append(f"low {show_price(inside['low'])} is not above {show_price(mother['low'])}")
    return " and ".join(parts)


def close_range(mother: dict, side: str) -> tuple[float, float]:
    """The breakout close the rule accepts on one side, nearest the mother edge first."""
    if side == "LONG":
        high = float(mother["high"])
        return high * (1 + BREAK_MIN), high * (1 + BREAK_MAX)
    low = float(mother["low"])
    return low * (1 - BREAK_MIN), low * (1 - BREAK_MAX)


def setup_view(symbol: str, bars: list[dict], now: int, step: int = FOUR_HOURS, hold: bool = False, limits: dict | None = None) -> dict:
    """Which candles the rule is looking at and what each step says. `hold` keeps an issued plan's candles."""
    label = f"{step // 3600}h"
    closed = closed_aligned(bars, now, step)
    plan = breakout(symbol, bars, now, step, limits)
    view = {
        "plan": plan, "stage": "none", "mother": None, "inside": None, "bar": None,
        "closed": "PASS" if len(closed) >= 3 else "WAIT", "inside_state": "WAIT", "breakout_state": "WAIT",
        "reason": "", "levels": [],
        "closed_note": "", "inside_note": "Needs three closed candles first.", "breakout_note": "Needs an inside bar first.",
    }
    if len(closed) < 3:
        view["stage"] = "short"
        view["reason"] = f"Need three closed aligned {label} candles."
        view["closed_note"] = f"Only {len(closed)} closed so far."
        view["bar"] = closed[-1] if closed else None
        return view
    mother, inside, bar = closed[-3:]
    last_close = int(bar["time"]) + step
    due = dhaka_clock(last_close + step)
    view["closed_note"] = f"Last close {dhaka_clock(last_close)}, next {due} Dhaka."
    if plan or hold:
        view.update(stage="breakout", mother=mother, inside=inside, bar=bar, inside_state="PASS", breakout_state="PASS")
        view["reason"] = f"{label} breakout confirmed."
        view["breakout_note"] = f"Closed at {show_price(bar['close'])}, inside the allowed range."
    elif is_inside(inside, bar):
        mother, inside = inside, bar
        view.update(stage="inside_ready", mother=mother, inside=inside, inside_state="PASS")
        long, short = close_range(mother, "LONG"), close_range(mother, "SHORT")
        view["reason"] = (
            f"{label} inside bar ready. It needs a close 0.05% to 0.25% past the mother high or low at {due} Dhaka."
        )
        view["breakout_note"] = (
            f"At {due}: LONG needs a close {show_price(long[0])} to {show_price(long[1])}, "
            f"SHORT {show_price(short[1])} to {show_price(short[0])}."
        )
    elif is_inside(mother, inside):
        miss = breakout_miss(mother, bar)
        view.update(stage="failed", mother=mother, inside=inside, bar=bar, inside_state="PASS", breakout_state="FAIL")
        view["reason"] = f"{label} inside bar found, no valid breakout: {miss}."
        view["breakout_note"] = f"{miss[0].upper()}{miss[1:]}."
    else:
        mother, inside = inside, bar
        view.update(mother=mother, inside=inside)
        view["reason"] = f"No {label} inside bar. The last closed candle is not inside the one before it."
        view["inside_note"] = f"Last candle broke out of the one before: {outside_note(mother, inside)}."
    if view["inside_state"] == "PASS":
        view["inside_note"] = (
            f"{show_price(inside['low'])} to {show_price(inside['high'])} sits inside "
            f"{show_price(mother['low'])} to {show_price(mother['high'])}."
        )
    view["levels"] = chart_levels(view)
    return view


def chart_levels(view: dict, zone: tuple[str, float, float] | None = None) -> list[dict]:
    """Price lines for the current step only. Stop and target are never included."""
    mother, stage, plan = view["mother"], view["stage"], view["plan"]
    if not mother:
        return []
    high, low = float(mother["high"]), float(mother["low"])
    if plan and not zone:
        zone = (plan.side, plan.low, plan.high)
    if zone:
        side, zone_low, zone_high = zone
        # One zone edge is the mother edge, so it is one line with one name.
        if side == "LONG":
            return [
                {"key": "zone", "title": "Retest high", "price": zone_high},
                {"key": "mother_high", "title": "Mother high / retest low", "price": zone_low},
                {"key": "mother_low", "title": "Mother low", "price": low},
            ]
        return [
            {"key": "mother_high", "title": "Mother high", "price": high},
            {"key": "mother_low", "title": "Mother low / retest high", "price": zone_high},
            {"key": "zone", "title": "Retest low", "price": zone_low},
        ]
    rows = [
        {"key": "mother_high", "title": "Mother high", "price": high},
        {"key": "mother_low", "title": "Mother low", "price": low},
    ]
    sides = []
    if stage == "inside_ready":
        sides = ["LONG", "SHORT"]
    elif stage == "failed" and float(view["bar"]["close"]) != float(view["bar"]["open"]):
        sides = ["LONG" if float(view["bar"]["close"]) > float(view["bar"]["open"]) else "SHORT"]
    for side in sides:
        near, far = close_range(mother, side)
        name = side.title()
        rows.append({"key": side.lower(), "title": f"{name} min", "price": near})
        rows.append({"key": side.lower(), "title": f"{name} max", "price": far})
    return rows


def candidate_state(plan: Plan | None, pending: dict | None, now: int, started_at: int, was_issued: bool = False) -> str:
    """Issued pending stays a signal. An unissued, expired, or startup-skipped plan does not."""
    if pending:
        return "issued"
    if plan is None:
        return "none"
    if was_issued:
        return "ended"
    if started_at and plan.confirmed < started_at:
        return "startup_skip"
    if now >= plan.expires:
        return "expired"
    return "unissued"


def chart_read(
    symbol: str,
    bars: list[dict],
    now: int,
    price: float,
    pending: dict | None,
    started_at: int = 0,
    was_issued: bool = False,
    gate: str = "",
    trade_block: str = "",
) -> dict:
    view = setup_view(symbol, bars, now, hold=bool(pending))
    plan, mother, inside, last = view["plan"], view["mother"], view["inside"], view["bar"]
    state = candidate_state(plan, pending, now, started_at, was_issued)
    side = "WAIT"
    reason = "WAIT. " + view["reason"]
    if pending:
        side = str(pending.get("side") or "WAIT")
        reason = str(pending.get("reason") or "Pending 4h retest.")
    elif state == "startup_skip":
        reason = "WAIT. 4h candidate confirmed before this process started and was not issued."
    elif state == "expired":
        reason = "WAIT. 4h retest window closed and the candidate was not issued."
    elif state == "ended":
        reason = "WAIT. This 4h plan was issued and has ended. It is not used again."
    elif state == "unissued":
        reason = "WAIT. 4h candidate is not an issued signal." + (f" {gate}" if gate else "")
    pending_level = 0.0
    if pending:
        pending_level = float(pending.get("level") or 0)
        if pending_level <= 0:
            pending_level = float(pending.get("zone_low") if str(pending.get("side") or "") == "LONG" else pending.get("zone_high") or 0)
    shown = pending or None
    level = float(pending_level or 0)
    zone_low = float((shown or {}).get("zone_low") or 0)
    zone_high = float((shown or {}).get("zone_high") or 0)
    levels = view["levels"]
    if pending and zone_low > 0:
        levels = chart_levels(view, (side, zone_low, zone_high))
    retest = {
        "none": "Needs a breakout close first.",
        "issued": "Plan issued. Entry only while price is in the zone.",
        "ended": "The issued plan has ended.",
        "startup_skip": "Not issued: it closed before the bot started.",
        "expired": "Not issued before the 30 minute window closed.",
        "unissued": gate or "Not issued yet.",
    }[state]
    return {
        "side": side,
        "reason": reason,
        "price": price,
        "trend_1h": "—",
        "trend_15m": "4h",
        "support": level if side == "LONG" else (float(mother["low"]) if mother else 0.0),
        "resistance": level if side == "SHORT" else (float(mother["high"]) if mother else 0.0),
        "support_note": ("mother high" if side == "LONG" else "mother low") if mother else "unclear",
        "resistance_note": ("mother low" if side == "SHORT" else "mother high") if mother else "unclear",
        "pattern": "inside bar breakout" if pending else "",
        "pattern_time": int((pending or {}).get("pattern_time") or 0),
        "pattern_tf": "4h",
        "entry_ok": bool(pending),
        "stop": float((pending or {}).get("stop") or 0),
        "take": float((pending or {}).get("take") or 0),
        "mother_time": int(mother["time"]) if mother else 0,
        "inside_time": int(inside["time"]) if inside else 0,
        "breakout_time": int(last["time"]) if last else 0,
        "zone_low": zone_low,
        "zone_high": zone_high,
        "candidate_side": plan.side if plan and not pending else "",
        "issue_state": state,
        "trade_block": trade_block,
        "levels": levels,
        "plan_steps": [
            {"n": 1, "name": "closed 4h", "state": view["closed"], "detail": view["closed_note"]},
            {"n": 2, "name": "inside bar", "state": view["inside_state"], "detail": view["inside_note"]},
            {"n": 3, "name": "breakout close", "state": view["breakout_state"], "detail": view["breakout_note"]},
            {"n": 4, "name": "retest", "state": "WAIT", "detail": retest},
        ],
    }
