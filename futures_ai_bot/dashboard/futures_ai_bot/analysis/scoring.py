"""Deterministic structure-first signal scoring (0–100).

No LLM in the order path. Soft confirms (volume/RSI/EMA) add points unless
``require_volume_spike`` is armed as a hard gate in the decision layer.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from futures_ai_bot.analysis.regression import RegressionTrend
from futures_ai_bot.structure.htf import HTFBias
from futures_ai_bot.structure.types import MTFStructureSummary, StructureSnapshot

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class SoftContext:
    """Optional confluence inputs from indicators (Step 4 accepts plain floats)."""

    volume_ratio: float | None = None
    rsi: float | None = None
    ema_trend: str | None = None  # bullish|bearish|sideways|None


@dataclass(frozen=True)
class ScoreBreakdown:
    total: float
    parts: dict[str, float] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp(score: float) -> float:
    return max(0.0, min(100.0, round(float(score), 2)))


def _tf_points(snap: StructureSnapshot, want: str, weight: float, notes: list[str]) -> float:
    pts = 0.0
    if snap.character == want:
        pts += weight * 0.55
    last = snap.last_event
    if last is not None:
        if last.event_type == "BOS" and last.direction == want:
            pts += weight * 0.35
        elif last.event_type == "CHoCH" and last.direction == want:
            pts += weight * 0.25
            notes.append("choch_not_entry_alone")
        elif last.direction != want:
            pts -= weight * 0.2
            notes.append("last_event_against_side")
    if snap.invalidation is not None and snap.character == want:
        pts += weight * 0.1
    return max(0.0, pts)


def score_regression_side(
    *,
    side: Side,
    soft: SoftContext | None = None,
    min_volume_ratio: float = 1.5,
    regression: RegressionTrend | None = None,
) -> ScoreBreakdown:
    """Score BUY/SELL from place-TF Regression trend only (no BOS/CHoCH)."""
    soft = soft or SoftContext()
    parts: dict[str, float] = {}
    notes: list[str] = []
    want = "bullish" if side == "BUY" else "bearish"
    want_side: Side = side

    if regression is None:
        return ScoreBreakdown(total=0.0, parts={"regression": 0.0}, notes=("missing_regression",))

    if regression.channel_signal == want_side:
        parts["reg_channel"] = 52.0
        notes.append(f"channel_hit:{regression.channel_hit or 'hit'}")
    elif regression.bias == want:
        parts["reg_bias"] = 42.0
        notes.append("regression_bias")
    else:
        parts["reg"] = 0.0
        notes.append("regression_against_or_neutral")

    r_abs = abs(float(regression.pearson_r))
    if r_abs >= 0.5:
        parts["pearson"] = 18.0
    elif r_abs >= 0.25:
        parts["pearson"] = 12.0
    else:
        parts["pearson"] = 4.0
        notes.append("weak_pearson")

    if regression.channel_hit:
        parts["hit_bonus"] = 12.0
    else:
        parts["hit_bonus"] = 0.0

    counts = regression.signal_counts or {}
    buy_n = int(counts.get("buy", 0))
    sell_n = int(counts.get("sell", 0))
    if want_side == "BUY" and buy_n > sell_n:
        parts["count_edge"] = 4.0
    elif want_side == "SELL" and sell_n > buy_n:
        parts["count_edge"] = 4.0
    else:
        parts["count_edge"] = 0.0

    if soft.volume_ratio is not None:
        if float(soft.volume_ratio) >= float(min_volume_ratio):
            parts["volume"] = 8.0
        else:
            parts["volume"] = 0.0
            notes.append(f"volume_ratio_soft:{soft.volume_ratio}<{min_volume_ratio}")
    else:
        parts["volume"] = 0.0

    if soft.rsi is not None:
        rsi = float(soft.rsi)
        if side == "BUY" and 40.0 <= rsi <= 68.0:
            parts["rsi"] = 4.0
        elif side == "SELL" and 32.0 <= rsi <= 60.0:
            parts["rsi"] = 4.0
        else:
            parts["rsi"] = 0.0
    else:
        parts["rsi"] = 0.0

    ema = (soft.ema_trend or "").strip().lower()
    if ema and ((side == "BUY" and ema == "bullish") or (side == "SELL" and ema == "bearish")):
        parts["ema"] = 3.0
    else:
        parts["ema"] = 0.0

    total = _clamp(sum(float(v) for v in parts.values()))
    return ScoreBreakdown(total=total, parts=parts, notes=tuple(dict.fromkeys(notes)))


def score_structure_side(
    *,
    side: Side,
    mtf: MTFStructureSummary,
    soft: SoftContext | None = None,
    min_volume_ratio: float = 1.5,
    regression: RegressionTrend | None = None,
    triple_ok: bool = False,
    htf: HTFBias | None = None,
) -> ScoreBreakdown:
    """Score a proposed BUY/SELL from MTF structure + optional soft context."""
    soft = soft or SoftContext()
    parts: dict[str, float] = {}
    notes: list[str] = []
    want = "bullish" if side == "BUY" else "bearish"

    # --- Structure (primary) ---
    if mtf.agreed and mtf.bias == want:
        parts["mtf_aligned"] = 30.0
    elif mtf.bias == want and not mtf.agreed:
        parts["bias_only"] = 18.0
        notes.append(mtf.reason)
    else:
        parts["mtf_aligned"] = 0.0
        notes.append(mtf.reason or "structure_not_supporting_side")

    parts["direction_structure"] = _tf_points(mtf.direction, want, 22.0, notes)
    parts["confirmation_structure"] = _tf_points(mtf.confirmation, want, 16.0, notes)

    # BOS + CHoCH + Regression confluence (channel-hit aware)
    want_side = "BUY" if want == "bullish" else "SELL"
    if triple_ok and mtf.bias == want:
        parts["triple_align"] = 18.0
        notes.append("bos_choch_regression_aligned")
        if regression is not None and regression.channel_hit:
            notes.append(f"channel_hit:{regression.channel_hit}")
    elif regression is not None and regression.channel_signal == want_side:
        parts["triple_align"] = 10.0
        notes.append(f"regression_channel_{regression.channel_hit or 'hit'}")
    elif regression is not None and regression.bias == want:
        parts["triple_align"] = 6.0
        notes.append("regression_only")
    else:
        parts["triple_align"] = 0.0
        if regression is not None and regression.bias not in {want, "neutral"}:
            notes.append("regression_against_side")

    # Quality bonus: clean aligned BOS path should clear the 80 floor without softs.
    quality = 0.0
    if mtf.agreed and mtf.bias == want:
        if mtf.direction.character == want and mtf.confirmation.character == want:
            quality += 4.0
        d_event = mtf.direction.last_event
        c_event = mtf.confirmation.last_event
        if d_event and d_event.event_type == "BOS" and d_event.direction == want:
            quality += 8.0
        if c_event and c_event.event_type == "BOS" and c_event.direction == want:
            quality += 6.0
        elif c_event and c_event.event_type == "CHoCH" and c_event.direction == want:
            quality += 3.0
        if regression is not None and abs(float(regression.pearson_r)) >= 0.5:
            quality += 3.0
        if regression is not None and regression.channel_signal == want_side:
            quality += 4.0
            counts = regression.signal_counts or {}
            # Extra nudge when window has clear channel signal majority
            buy_n = int(counts.get("buy", 0))
            sell_n = int(counts.get("sell", 0))
            if want_side == "BUY" and buy_n > sell_n:
                quality += 2.0
            elif want_side == "SELL" and sell_n > buy_n:
                quality += 2.0
        if htf is not None and htf.bias == want:
            quality += 4.0
            notes.append(f"htf_{htf.reason}")
    parts["quality_bonus"] = quality

    # --- Soft confirms (secondary) ---
    if soft.volume_ratio is not None:
        if float(soft.volume_ratio) >= float(min_volume_ratio):
            parts["volume"] = 8.0
        else:
            parts["volume"] = 0.0
            notes.append(f"volume_ratio_soft:{soft.volume_ratio}<{min_volume_ratio}")
    else:
        parts["volume"] = 0.0

    if soft.rsi is not None:
        rsi = float(soft.rsi)
        if side == "BUY" and 40.0 <= rsi <= 68.0:
            parts["rsi"] = 4.0
        elif side == "SELL" and 32.0 <= rsi <= 60.0:
            parts["rsi"] = 4.0
        else:
            parts["rsi"] = 0.0
            notes.append(f"rsi_out_of_band:{rsi}")
    else:
        parts["rsi"] = 0.0

    ema = (soft.ema_trend or "").strip().lower()
    if ema:
        if (side == "BUY" and ema == "bullish") or (side == "SELL" and ema == "bearish"):
            parts["ema"] = 3.0
        else:
            parts["ema"] = 0.0
            notes.append(f"ema_not_aligned:{ema}")
    else:
        parts["ema"] = 0.0

    total = _clamp(sum(float(v) for v in parts.values()))
    return ScoreBreakdown(total=total, parts=parts, notes=tuple(dict.fromkeys(notes)))
