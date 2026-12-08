"""4h Reg arm: hold candidate side until 1h Reg + 2h Stoch confirm (no time limit)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.analysis.regression import RegressionTrend

Side = Literal["BUY", "SELL"]


@dataclass
class ArmedRegSignal:
    symbol: str
    side: Side
    signal_id: str
    armed_at: float
    channel_hit: str | None = None
    hit_time: int | None = None

    def age_sec(self, now: float) -> float:
        return max(0.0, float(now) - float(self.armed_at))

    def as_dict(self, *, now: float | None = None) -> dict[str, Any]:
        out = asdict(self)
        if now is not None:
            out["age_sec"] = round(self.age_sec(now), 1)
            out["remaining_sec"] = None  # no confirm time limit
            out["expired"] = False
        return out


def regression_signal_id(regression: RegressionTrend) -> str | None:
    """Stable id for the newest 4h channel break (side + hit + bar time)."""
    side = regression.channel_signal
    if side not in {"BUY", "SELL"}:
        return None
    hit = regression.channel_hit or "channel"
    hit_time: int | None = None
    for row in reversed(regression.recent_hits or ()):
        if str(row.get("signal") or "") == side:
            raw = row.get("time")
            if raw is not None:
                t = int(raw)
                if t > 10_000_000_000:
                    t = t // 1000
                hit_time = t
            break
    return f"{side}:{hit}:{hit_time if hit_time is not None else 'na'}"


def sync_armed_signal(
    *,
    symbol: str,
    regression: RegressionTrend,
    now: float,
    current: ArmedRegSignal | None,
    discarded_ids: set[str],
    window_sec: float = 0.0,  # unused — kept for call-site compatibility; never expires
) -> tuple[ArmedRegSignal | None, set[str], str]:
    """
    Arm on fresh 4h Reg break; keep until place/consume or a newer/opposite break.
    No confirmation timeout.
    Returns (armed, updated_discarded_ids, event):
    none|armed|kept|rearmed|blocked_discarded.
    """
    del window_sec  # no time-limit path
    discarded = set(discarded_ids)
    side_4h = regression.channel_signal if regression.channel_signal in {"BUY", "SELL"} else None
    new_id = regression_signal_id(regression) if side_4h else None

    if current is not None:
        # Same live arm still active — keep (even after position close; place gate
        # uses discarded/consumed ids so we do not re-arm a spent signal_id).
        if side_4h and new_id and new_id == current.signal_id and side_4h == current.side:
            if new_id in discarded:
                return None, discarded, "blocked_discarded"
            return current, discarded, "kept"
        if side_4h and new_id and (side_4h != current.side or new_id != current.signal_id):
            # Never undiscard: a previously placed signal_id stays consumed forever
            # (until pruned by store cap). New arm only for a fresh id.
            if new_id in discarded:
                return None, discarded, "blocked_discarded"
            current = ArmedRegSignal(
                symbol=symbol,
                side=side_4h,  # type: ignore[arg-type]
                signal_id=new_id,
                armed_at=now,
                channel_hit=regression.channel_hit,
                hit_time=_hit_time(regression, side_4h),
            )
            return current, discarded, "rearmed"
        return current, discarded, "kept"

    if side_4h and new_id:
        if new_id in discarded:
            return None, discarded, "blocked_discarded"
        armed = ArmedRegSignal(
            symbol=symbol,
            side=side_4h,  # type: ignore[arg-type]
            signal_id=new_id,
            armed_at=now,
            channel_hit=regression.channel_hit,
            hit_time=_hit_time(regression, side_4h),
        )
        return armed, discarded, "armed"

    return None, discarded, "none"


def _hit_time(regression: RegressionTrend, side: str) -> int | None:
    for row in reversed(regression.recent_hits or ()):
        if str(row.get("signal") or "") == side:
            raw = row.get("time")
            if raw is None:
                return None
            t = int(raw)
            if t > 10_000_000_000:
                t = t // 1000
            return t
    return None


def clear_armed_after_place(
    *,
    armed: ArmedRegSignal | None,
    discarded_ids: set[str],
    signal_id: str | None = None,
) -> tuple[None, set[str]]:
    """Mark this arm as consumed after a successful place (one place per signal_id)."""
    discarded = set(discarded_ids)
    sid = str(signal_id or "").strip() or (armed.signal_id if armed is not None else "")
    if sid:
        discarded.add(sid)
    return None, discarded
