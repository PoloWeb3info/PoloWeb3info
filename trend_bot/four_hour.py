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

    def valid(self, price: float) -> bool:
        if not self.in_zone(price) or self.stop <= 0 or self.target(price) <= 0:
            return False
        risk = self.sign * (price - self.stop) / price
        return MIN_RISK <= risk <= MAX_RISK

    def as_setup(self, quote_volume: float) -> dict:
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
            "pattern_tf": "4h",
            "pattern_time": self.candle,
            "mother_time": self.mother,
            "confirm_close_at": self.confirmed,
            "confirmed": self.confirmed,
            "expires_at": self.expires,
            "quote_volume": float(quote_volume),
            "size_price": self.high,
            "hard_notional": HARD_NOTIONAL,
            "fixed_stop": True,
            "setup_key": self.key,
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


def breakout(symbol: str, bars: list[dict], now: int, step: int = FOUR_HOURS) -> Plan | None:
    """Same closed inside-bar rule as the tested reference breakout. Orders only ever use the 4h step."""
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
    if half <= 0 or direction * (opened - level) > 0 or not 0.0005 <= through <= 0.0025:
        return None
    stop = level - direction * STOP_GAP * level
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
    return plan if plan.valid(close) and plan.valid(level) else None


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


def cancel_reason(plan: Plan, price: float, minutes: list[dict], now: int, volume_ok: bool) -> str:
    """Cancel an unfilled plan. A wick through the level or the provisional target cancels."""
    if now >= plan.expires:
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


def entry_ready(plan: Plan, price: float, now: int) -> bool:
    """Retest starts 60s after confirmation and ends before 30 minutes. Price must be inside."""
    if now < plan.confirmed + RETEST_DELAY or now >= plan.expires:
        return False
    return plan.valid(price)


def size_quantity(zone_high: float, step: float, min_qty: float, min_notional: float) -> float:
    """Hard $30 cap from the worst zone high. Skip when the exchange minimum is above the cap."""
    if zone_high <= 0 or step <= 0:
        return 0.0
    if min_notional > HARD_NOTIONAL or min_qty * zone_high > HARD_NOTIONAL:
        return 0.0
    raw = HARD_NOTIONAL / zone_high
    steps = int(raw / step)
    qty = steps * step
    if qty * zone_high > HARD_NOTIONAL:
        qty -= step
    if qty < min_qty or qty * zone_high < min_notional or qty <= 0:
        return 0.0
    if qty * zone_high > HARD_NOTIONAL + 1e-9:
        return 0.0
    return qty


def dhaka_clock(stamp: int) -> str:
    return datetime.fromtimestamp(int(stamp), DAY_ZONE).strftime("%H:%M")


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


def setup_view(symbol: str, bars: list[dict], now: int, step: int = FOUR_HOURS, hold: bool = False) -> dict:
    """Which candles the rule is looking at and what each step says. `hold` keeps an issued plan's candles."""
    label = f"{step // 3600}h"
    closed = closed_aligned(bars, now, step)
    plan = breakout(symbol, bars, now, step)
    view = {
        "plan": plan, "stage": "none", "mother": None, "inside": None, "bar": None,
        "closed": "PASS" if len(closed) >= 3 else "WAIT", "inside_state": "WAIT", "breakout_state": "WAIT",
        "reason": f"No {label} inside bar. The last closed candle is not inside the one before it.",
    }
    if len(closed) < 3:
        view["stage"] = "short"
        view["reason"] = f"Need three closed aligned {label} candles."
        view["bar"] = closed[-1] if closed else None
        return view
    mother, inside, bar = closed[-3:]
    view.update(mother=mother, inside=inside, bar=bar)
    if plan or hold:
        view.update(stage="breakout", inside_state="PASS", breakout_state="PASS", reason=f"{label} breakout confirmed.")
        return view
    if is_inside(inside, bar):
        due = int(bar["time"]) + 2 * step
        view.update(stage="inside_ready", mother=inside, inside=bar, bar=None, inside_state="PASS")
        view["reason"] = (
            f"{label} inside bar ready. It needs a close 0.05% to 0.25% past the mother high or low "
            f"at {dhaka_clock(due)} Dhaka."
        )
    elif is_inside(mother, inside):
        view.update(stage="failed", inside_state="PASS", breakout_state="FAIL")
        view["reason"] = f"{label} inside bar found, no valid breakout: {breakout_miss(mother, bar)}."
    return view


def candidate_state(plan: Plan | None, pending: dict | None, now: int, started_at: int) -> str:
    """Issued pending stays a signal. An unissued, expired, or startup-skipped plan does not."""
    if pending:
        return "issued"
    if plan is None:
        return "none"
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
) -> dict:
    view = setup_view(symbol, bars, now, hold=bool(pending))
    plan, mother, inside, last = view["plan"], view["mother"], view["inside"], view["bar"]
    state = candidate_state(plan, pending, now, started_at)
    side = "WAIT"
    reason = "WAIT. " + view["reason"]
    if pending:
        side = str(pending.get("side") or "WAIT")
        reason = str(pending.get("reason") or "Pending 4h retest.")
    elif state == "startup_skip":
        reason = "WAIT. 4h candidate confirmed before this process started and was not issued."
    elif state == "expired":
        reason = "WAIT. 4h retest window closed and the candidate was not issued."
    elif state == "unissued":
        reason = "WAIT. 4h candidate is not an issued signal."
    pending_level = 0.0
    if pending:
        pending_level = float(pending.get("level") or 0)
        if pending_level <= 0:
            pending_level = float(pending.get("zone_low") if str(pending.get("side") or "") == "LONG" else pending.get("zone_high") or 0)
    shown = pending or None
    level = float(pending_level or 0)
    zone_low = float((shown or {}).get("zone_low") or 0)
    zone_high = float((shown or {}).get("zone_high") or 0)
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
        "plan_steps": [
            {"n": 1, "name": "closed 4h", "state": view["closed"], "detail": "aligned closed bars only"},
            {"n": 2, "name": "inside bar", "state": view["inside_state"], "detail": "strictly inside the mother"},
            {"n": 3, "name": "breakout close", "state": view["breakout_state"], "detail": "0.05% to 0.25% through the mother edge"},
            {"n": 4, "name": "retest", "state": "WAIT", "detail": "in zone after 60s and before 30m"},
        ],
    }
