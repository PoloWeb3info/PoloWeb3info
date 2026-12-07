"""AI BUY/SELL decision with hard gates (deterministic; no LLM orders)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from futures_ai_bot.analysis.regression import RegressionTrend
from futures_ai_bot.analysis.scoring import SoftContext, ScoreBreakdown, score_structure_side
from futures_ai_bot.analysis.supertrend import SuperTrendResult
from futures_ai_bot.analysis.triple import TripleAlign, align_bos_choch_regression
from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.structure.htf import HTFBias
from futures_ai_bot.structure.types import MTFStructureSummary

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class TradeDecision:
    ok: bool
    side: Side | None
    score: float
    tier: str  # reject|eligible|strong
    reason: str
    rejects: tuple[str, ...] = ()
    soft_notes: tuple[str, ...] = ()
    breakdown: dict[str, float] = field(default_factory=dict)
    mtf_reason: str = ""
    triple: dict[str, Any] = field(default_factory=dict)
    htf: dict[str, Any] = field(default_factory=dict)
    supertrend: dict[str, Any] = field(default_factory=dict)
    honesty: str = (
        "Deterministic BOS+CHoCH+Regression+SuperTrend + 15m/30m/1h/4h — not a profitability promise."
    )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _reject(
    *,
    reason: str,
    rejects: list[str],
    score: float = 0.0,
    soft_notes: tuple[str, ...] = (),
    breakdown: dict[str, float] | None = None,
    mtf_reason: str = "",
    side: Side | None = None,
    triple: dict[str, Any] | None = None,
    htf: dict[str, Any] | None = None,
    supertrend: dict[str, Any] | None = None,
) -> TradeDecision:
    return TradeDecision(
        ok=False,
        side=side,
        score=float(score),
        tier="reject",
        reason=reason,
        rejects=tuple(dict.fromkeys(rejects)),
        soft_notes=soft_notes,
        breakdown=breakdown or {},
        mtf_reason=mtf_reason,
        triple=triple or {},
        htf=htf or {},
        supertrend=supertrend or {},
    )


def decide_trade(
    mtf: MTFStructureSummary,
    *,
    settings: FuturesSettings | None = None,
    soft: SoftContext | None = None,
    signal_age_sec: float | None = None,
    regression: RegressionTrend | None = None,
    htf: HTFBias | None = None,
    supertrend: SuperTrendResult | None = None,
) -> TradeDecision:
    """Return BUY/SELL when 15m/30m match, HTF ok, and BOS+CHoCH+Reg(+ST) agree."""
    settings = settings or load_settings()
    soft = soft or SoftContext()
    htf_dict = htf.as_dict() if htf else {}
    st_dict = (
        {
            "bias": supertrend.bias,
            "touch": supertrend.touch,
            "signal": supertrend.signal,
            "last_value": supertrend.last_value,
            "counts": supertrend.signal_counts,
        }
        if supertrend
        else {}
    )

    if signal_age_sec is not None and float(signal_age_sec) > float(settings.signal_max_age_sec):
        return _reject(
            reason="signal_stale",
            rejects=["signal_stale"],
            mtf_reason=mtf.reason,
            htf=htf_dict,
            supertrend=st_dict,
        )

    if mtf.reason == "tf_not_aligned" or (
        mtf.direction.character in {"bullish", "bearish"}
        and mtf.confirmation.character in {"bullish", "bearish"}
        and mtf.direction.character != mtf.confirmation.character
    ):
        return _reject(
            reason="tf_not_aligned",
            rejects=["tf_not_aligned"],
            mtf_reason=mtf.reason,
            htf=htf_dict,
            supertrend=st_dict,
        )

    if mtf.bias not in {"bullish", "bearish"} or mtf.reason == "no_clear_structure":
        return _reject(
            reason="no_clear_structure",
            rejects=["no_clear_structure"],
            mtf_reason=mtf.reason,
            htf=htf_dict,
            supertrend=st_dict,
        )

    if not mtf.agreed:
        return _reject(
            reason="tf_not_aligned",
            rejects=["tf_not_aligned", mtf.reason],
            mtf_reason=mtf.reason,
            htf=htf_dict,
            supertrend=st_dict,
        )

    # 1h / 4h gate
    if bool(settings.require_htf_align) and htf is not None:
        if "htf_conflict" in (htf.rejects or ()):
            return _reject(
                reason="htf_conflict",
                rejects=["htf_conflict"],
                soft_notes=htf.notes,
                mtf_reason=mtf.reason,
                htf=htf_dict,
                supertrend=st_dict,
            )
        if htf.bias in {"bullish", "bearish"} and htf.bias != mtf.bias:
            return _reject(
                reason="htf_against_entry",
                rejects=["htf_against_entry", f"htf={htf.bias}", f"entry={mtf.bias}"],
                soft_notes=htf.notes,
                mtf_reason=mtf.reason,
                htf=htf_dict,
                supertrend=st_dict,
            )

    triple: TripleAlign | None = None
    if bool(settings.require_triple_align):
        triple = align_bos_choch_regression(mtf, regression, settings=settings)
        if not triple.ok:
            reason = "triple_not_aligned"
            if "missing_bos" in triple.rejects:
                reason = "missing_bos"
            elif "missing_choch" in triple.rejects:
                reason = "missing_choch"
            elif "regression_no_channel_hit" in triple.rejects:
                reason = "regression_no_channel_hit"
            elif "regression_neutral" in triple.rejects or "missing_regression" in triple.rejects:
                reason = "regression_not_ready"
            return _reject(
                reason=reason,
                rejects=list(triple.rejects) or ["triple_not_aligned"],
                soft_notes=triple.notes,
                mtf_reason=mtf.reason,
                triple=triple.as_dict(),
                htf=htf_dict,
                supertrend=st_dict,
            )

    side: Side = "BUY" if mtf.bias == "bullish" else "SELL"
    if side == "BUY" and not settings.allow_long:
        return _reject(
            reason="side_disabled",
            rejects=["side_disabled_long"],
            side=side,
            htf=htf_dict,
            supertrend=st_dict,
        )
    if side == "SELL" and not settings.allow_short:
        return _reject(
            reason="side_disabled",
            rejects=["side_disabled_short"],
            side=side,
            htf=htf_dict,
            supertrend=st_dict,
        )

    # SuperTrend touch (optional hard gate; always used in scoring when present)
    if bool(settings.require_supertrend_touch):
        if supertrend is None or supertrend.signal is None:
            return _reject(
                reason="supertrend_no_touch",
                rejects=["supertrend_no_touch"],
                side=side,
                mtf_reason=mtf.reason,
                triple=triple.as_dict() if triple else {},
                htf=htf_dict,
                supertrend=st_dict,
            )
        if supertrend.signal != side:
            return _reject(
                reason="supertrend_against_side",
                rejects=["supertrend_against_side"],
                side=side,
                mtf_reason=mtf.reason,
                triple=triple.as_dict() if triple else {},
                htf=htf_dict,
                supertrend=st_dict,
            )

    if settings.require_volume_spike:
        if soft.volume_ratio is None or float(soft.volume_ratio) < float(settings.min_volume_ratio):
            return _reject(
                reason="volume_ratio_below",
                rejects=[f"volume_ratio_below:{settings.min_volume_ratio}"],
                side=side,
                mtf_reason=mtf.reason,
                triple=triple.as_dict() if triple else {},
                htf=htf_dict,
                supertrend=st_dict,
            )

    breakdown: ScoreBreakdown = score_structure_side(
        side=side,
        mtf=mtf,
        soft=soft,
        min_volume_ratio=settings.min_volume_ratio,
        regression=regression,
        triple_ok=bool(triple.ok) if triple else False,
        htf=htf,
        supertrend=supertrend,
    )
    score = float(breakdown.total)
    if score < float(settings.min_signal_score):
        return _reject(
            reason="score_below_floor",
            rejects=[f"score_below_floor:{settings.min_signal_score}"],
            score=score,
            soft_notes=breakdown.notes,
            breakdown=dict(breakdown.parts),
            mtf_reason=mtf.reason,
            side=side,
            triple=triple.as_dict() if triple else {},
            htf=htf_dict,
            supertrend=st_dict,
        )

    tier = "strong" if score >= float(settings.preferred_strong_score) else "eligible"
    reason = "bos_choch_regression_aligned" if settings.require_triple_align else "structure_score_ok"
    if supertrend and supertrend.signal == side:
        reason = "bos_choch_reg_supertrend_touch"
    return TradeDecision(
        ok=True,
        side=side,
        score=score,
        tier=tier,
        reason=reason,
        rejects=(),
        soft_notes=breakdown.notes,
        breakdown=dict(breakdown.parts),
        mtf_reason=mtf.reason,
        triple=triple.as_dict() if triple else {},
        htf=htf_dict,
        supertrend=st_dict,
    )
