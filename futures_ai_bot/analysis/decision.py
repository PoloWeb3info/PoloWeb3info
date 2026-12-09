"""AI BUY/SELL decision with hard gates (deterministic; no LLM orders)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from futures_ai_bot.analysis.cool_down import CoolDownResult, evaluate_anti_chase
from futures_ai_bot.analysis.regression import RegressionTrend
from futures_ai_bot.analysis.scoring import (
    SoftContext,
    ScoreBreakdown,
    score_regression_side,
    score_structure_side,
)
from futures_ai_bot.analysis.stochastic import StochasticSignal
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
    stochastic: dict[str, Any] = field(default_factory=dict)
    cool_down: dict[str, Any] = field(default_factory=dict)
    honesty: str = (
        "VBR HH/LL + vol≥1.5× → 1m candle confirm → place that same minute "
        "(signal expires in 60s) with 15m∧30m sticky HH/HL structure trend. CHoCH unused."
    )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def decide_from_vbr(
    vbr: Any,
    *,
    settings: FuturesSettings | None = None,
    choch_overlay: dict[str, Any] | None = None,
    now_ts: float | None = None,
) -> TradeDecision:
    """Map a VbrSnapshot into TradeDecision (primary live path).

    Live place: VBR strong-break ∧ HH/LL ∧ vol≥1.5× → 1m candle confirm →
    place in that same 1-minute window only (signal_max_age_sec). CHoCH unused.
    """
    import time as _time

    settings = settings or load_settings()
    vbr_dict = vbr.as_dict() if hasattr(vbr, "as_dict") else dict(vbr or {})
    side = vbr_dict.get("side")
    reason = str(vbr_dict.get("reason") or "vbr_reject")
    rejects = list(vbr_dict.get("rejects") or ())
    notes = list(vbr_dict.get("notes") or ())
    score = float(vbr_dict.get("score") or 0.0)
    now = float(now_ts if now_ts is not None else _time.time())

    if side == "BUY" and not settings.allow_long:
        return _reject(
            reason="side_disabled",
            rejects=["side_disabled_long"],
            side=side,
            soft_notes=tuple(notes),
        )
    if side == "SELL" and not settings.allow_short:
        return _reject(
            reason="side_disabled",
            rejects=["side_disabled_short"],
            side=side,
            soft_notes=tuple(notes),
        )

    if not bool(vbr_dict.get("ok")) or side not in {"BUY", "SELL"}:
        return _reject(
            reason=reason,
            rejects=rejects or [reason],
            score=score,
            soft_notes=tuple(notes),
            side=side if side in {"BUY", "SELL"} else None,
            mtf_reason="vbr_breakout_retest",
            breakdown={"vbr": score},
        )

    if score < float(settings.min_signal_score):
        return _reject(
            reason="score_below_floor",
            rejects=[f"score_below_floor:{settings.min_signal_score}"],
            score=score,
            soft_notes=tuple(notes),
            side=side,
            mtf_reason="vbr_breakout_retest",
            breakdown={"vbr": score},
        )

    # 1m signal lives only for that candle minute (default 60s from confirm open)
    confirm_t = vbr_dict.get("confirm_time")
    max_age = max(5, int(getattr(settings, "signal_max_age_sec", 60) or 60))
    if confirm_t is None:
        return _reject(
            reason="need_1m_confirm_time",
            rejects=["need_1m_confirm_time", "signal_1m_only"],
            score=score,
            soft_notes=tuple([*notes, "signal_1m_only"]),
            side=side,  # type: ignore[arg-type]
            mtf_reason="vbr_breakout_retest",
            breakdown={"vbr": score},
        )
    age_sec = now - float(confirm_t)
    if age_sec > float(max_age):
        return _reject(
            reason="signal_1m_expired",
            rejects=["signal_1m_expired", "signal_stale", f"age_sec={int(age_sec)}"],
            score=score,
            soft_notes=tuple(
                [*notes, "signal_1m_only", f"confirm_age_sec={int(age_sec)}", f"max_age_sec={max_age}"]
            ),
            side=side,  # type: ignore[arg-type]
            mtf_reason="vbr_breakout_retest",
            breakdown={"vbr": score},
        )
    notes = [*notes, "signal_1m_live", f"confirm_age_sec={int(max(0, age_sec))}"]

    # Optional rollback path only — default / hub force this off
    choch_meta: dict[str, Any] = {"required": bool(getattr(settings, "vbr_require_choch", False))}
    if bool(getattr(settings, "vbr_require_choch", False)):
        from futures_ai_bot.analysis.choch_chart import choch_confirms_vbr_side

        max_choch_age = int(getattr(settings, "vbr_choch_max_age_sec", 72 * 3600) or 0) or None
        confirm = choch_confirms_vbr_side(
            choch_overlay,
            side=side,  # type: ignore[arg-type]
            break_time=vbr_dict.get("break_time"),
            max_age_sec=max_choch_age,
            now_ts=now,
            require_hh_ll=bool(getattr(settings, "vbr_require_hh_ll", True)),
        )
        choch_meta.update(confirm)
        if not confirm.get("ok"):
            return _reject(
                reason=str(confirm.get("reason") or "missing_choch_confirm"),
                rejects=[str(confirm.get("reason") or "missing_choch_confirm"), "vbr_ok_waiting_choch"],
                score=score,
                soft_notes=tuple([*notes, "vbr_ok", "need_same_side_choch"]),
                side=side,  # type: ignore[arg-type]
                mtf_reason="vbr_choch_and",
                breakdown={"vbr": score, "choch": 0.0},
                triple={
                    "ok": False,
                    "bias": "bullish" if side == "BUY" else "bearish",
                    "strategy": "vbr_choch",
                    "state": vbr_dict.get("state"),
                    "choch": choch_meta,
                },
            )
        notes = [*notes, "choch_level_confirmed"]

    tier = "strong" if score >= float(settings.preferred_strong_score) else "eligible"
    return TradeDecision(
        ok=True,
        side=side,  # type: ignore[arg-type]
        score=score,
        tier=tier,
        reason=(
            (
                "vbr_strong_break_choch"
                if str(vbr_dict.get("reason") or "") == "vbr_strong_break"
                else "vbr_choch_confirmed"
            )
            if choch_meta.get("required")
            else str(vbr_dict.get("reason") or "vbr_retest_hold")
        ),
        rejects=(),
        soft_notes=tuple(notes),
        breakdown={
            "vbr": score,
            "vol": float(vbr_dict.get("break_volume_ratio") or 0),
            "choch": 1.0 if choch_meta.get("required") else 0.0,
        },
        mtf_reason="vbr_choch_and" if choch_meta.get("required") else "vbr_breakout_retest",
        triple={
            "ok": True,
            "bias": "bullish" if side == "BUY" else "bearish",
            "strategy": "vbr_choch" if choch_meta.get("required") else "vbr",
            "state": vbr_dict.get("state"),
            "choch": choch_meta,
        },
    )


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
    stochastic: dict[str, Any] | None = None,
    cool_down: dict[str, Any] | None = None,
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
        stochastic=stochastic or {},
        cool_down=cool_down or {},
    )


def decide_trade(
    mtf: MTFStructureSummary | None = None,
    *,
    settings: FuturesSettings | None = None,
    soft: SoftContext | None = None,
    signal_age_sec: float | None = None,
    regression: RegressionTrend | None = None,
    regression_confirm: RegressionTrend | None = None,
    htf: HTFBias | None = None,
    stochastic: StochasticSignal | None = None,
    armed_side: Side | None = None,
    armed_age_sec: float | None = None,
    cool_down_candles: list[dict[str, Any]] | None = None,
) -> TradeDecision:
    """BUY/SELL when armed 1h Reg is confirmed by 30m Stoch, then anti-chase.

    4h Reg may still be computed for chart display; it is not a place gate.
    """
    settings = settings or load_settings()
    soft = soft or SoftContext()
    htf_dict = htf.as_dict() if htf else {}
    stoch_dict = stochastic.as_dict() if stochastic else {}
    mtf_reason = mtf.reason if mtf is not None else "regression_arm_confirm"
    confirm_window = float(settings.regression_confirm_window_sec)  # 0 = no timeout
    cool_dict: dict[str, Any] = {}

    if signal_age_sec is not None and float(signal_age_sec) > float(settings.signal_max_age_sec):
        return _reject(
            reason="signal_stale",
            rejects=["signal_stale"],
            mtf_reason=mtf_reason,
            htf=htf_dict,
            stochastic=stoch_dict,
        )

    # --- Optional structure / BOS/CHoCH gates (off by default) ---
    if bool(settings.require_structure_align):
        if mtf is None:
            return _reject(
                reason="no_clear_structure",
                rejects=["missing_mtf"],
                mtf_reason=mtf_reason,
                htf=htf_dict,
                stochastic=stoch_dict,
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
                stochastic=stoch_dict,
            )
        if mtf.bias not in {"bullish", "bearish"} or mtf.reason == "no_clear_structure":
            return _reject(
                reason="no_clear_structure",
                rejects=["no_clear_structure"],
                mtf_reason=mtf.reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )
        if not mtf.agreed:
            return _reject(
                reason="tf_not_aligned",
                rejects=["tf_not_aligned", mtf.reason],
                mtf_reason=mtf.reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )

    if bool(settings.require_htf_align):
        if htf is None or not htf.ok:
            return _reject(
                reason="htf_conflict" if htf and "htf_conflict" in (htf.rejects or ()) else "htf_unclear",
                rejects=list(htf.rejects) if htf else ["htf_unclear"],
                soft_notes=htf.notes if htf else (),
                mtf_reason=mtf_reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )
        if (
            mtf is not None
            and htf.bias in {"bullish", "bearish"}
            and htf.bias != mtf.bias
        ):
            return _reject(
                reason="htf_against_entry",
                rejects=["htf_against_entry", f"htf={htf.bias}", f"entry={mtf.bias}"],
                soft_notes=htf.notes,
                mtf_reason=mtf_reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )

    triple: TripleAlign | None = None
    if bool(settings.require_triple_align):
        if mtf is None:
            return _reject(
                reason="triple_not_aligned",
                rejects=["missing_mtf"],
                mtf_reason=mtf_reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )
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
                mtf_reason=mtf_reason,
                triple=triple.as_dict(),
                htf=htf_dict,
                stochastic=stoch_dict,
            )

    # --- Side from Regression (primary path) ---
    side: Side | None = None
    if not bool(settings.require_structure_align) and not bool(settings.require_triple_align):
        if regression is None:
            return _reject(
                reason="regression_not_ready",
                rejects=["missing_regression"],
                mtf_reason=mtf_reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )
        # 1h Reg arms a side; HTF Reg (default 4h) is chart display-only
        if bool(settings.require_regression_mtf_agree):
            side_reg = (
                regression.channel_signal if regression.channel_signal in {"BUY", "SELL"} else None
            )
            if armed_side not in {"BUY", "SELL"}:
                if side_reg is None:
                    return _reject(
                        reason="regression_no_channel_hit",
                        rejects=["reg_4h_no_break", "no_recent_channel_hit"],
                        soft_notes=tuple(regression.notes),
                        mtf_reason=mtf_reason,
                        htf=htf_dict,
                        stochastic=stoch_dict,
                    )
                # Same Reg arm already placed (or otherwise consumed) — one place only
                return _reject(
                    reason="signal_already_placed",
                    rejects=[
                        "signal_already_placed",
                        "signal_discarded",
                        "one_place_per_signal",
                        "waiting_new_4h_break",
                    ],
                    soft_notes=tuple(regression.notes),
                    side=side_reg,  # type: ignore[arg-type]
                    mtf_reason=mtf_reason,
                    htf=htf_dict,
                    stochastic=stoch_dict,
                )
            # Optional timeout only when window_sec > 0 (default 0 = wait forever)
            if (
                confirm_window > 0
                and armed_age_sec is not None
                and float(armed_age_sec) > confirm_window
            ):
                return _reject(
                    reason="signal_confirm_timeout",
                    rejects=["signal_confirm_timeout", f"window_sec={int(confirm_window)}"],
                    side=armed_side,
                    soft_notes=tuple(regression.notes),
                    mtf_reason=mtf_reason,
                    htf=htf_dict,
                    stochastic=stoch_dict,
                )
            # 4h Reg is display-only (chart overlay) — not a place gate.
            # Place path: 1h arm → 30m Stoch → cool-down.
            side = armed_side
        elif regression.channel_signal in {"BUY", "SELL"}:
            side = regression.channel_signal  # type: ignore[assignment]
        elif regression.bias == "bullish":
            side = "BUY"
        elif regression.bias == "bearish":
            side = "SELL"
        else:
            reason = "regression_not_ready"
            rejects = ["regression_neutral"]
            if "no_recent_channel_hit" in (regression.notes or ()):
                reason = "regression_no_channel_hit"
                rejects.append("regression_no_channel_hit")
            return _reject(
                reason=reason,
                rejects=rejects,
                soft_notes=tuple(regression.notes),
                mtf_reason=mtf_reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )
    else:
        if mtf is None or mtf.bias not in {"bullish", "bearish"}:
            return _reject(
                reason="no_clear_structure",
                rejects=["no_clear_structure"],
                mtf_reason=mtf_reason,
                htf=htf_dict,
                stochastic=stoch_dict,
            )
        side = "BUY" if mtf.bias == "bullish" else "SELL"

    assert side is not None

    # --- Stochastic confirmation (30m): same-side closed-bar move as armed Reg ---
    if bool(settings.require_stochastic_confirm):
        if stochastic is None or not stochastic.ok or stochastic.move not in {"up", "down"}:
            return _reject(
                reason="stoch_not_ready",
                rejects=["stoch_not_ready"]
                + (list(stochastic.notes) if stochastic else ["missing_stochastic"]),
                side=side,
                mtf_reason=mtf_reason,
                triple=triple.as_dict() if triple else {},
                htf=htf_dict,
                stochastic=stoch_dict,
            )
        want_move = "up" if side == "BUY" else "down"
        if stochastic.move != want_move:
            return _reject(
                reason="stoch_not_confirming",
                rejects=[
                    "stoch_not_confirming",
                    f"reg={side}",
                    f"stoch_move={stochastic.move}",
                ],
                soft_notes=tuple(stochastic.notes),
                side=side,
                mtf_reason=mtf_reason,
                triple=triple.as_dict() if triple else {},
                htf=htf_dict,
                stochastic=stoch_dict,
            )

    if side == "BUY" and not settings.allow_long:
        return _reject(
            reason="side_disabled",
            rejects=["side_disabled_long"],
            side=side,
            htf=htf_dict,
            stochastic=stoch_dict,
        )
    if side == "SELL" and not settings.allow_short:
        return _reject(
            reason="side_disabled",
            rejects=["side_disabled_short"],
            side=side,
            htf=htf_dict,
            stochastic=stoch_dict,
        )

    if settings.require_volume_spike:
        if soft.volume_ratio is None or float(soft.volume_ratio) < float(settings.min_volume_ratio):
            return _reject(
                reason="volume_ratio_below",
                rejects=[f"volume_ratio_below:{settings.min_volume_ratio}"],
                side=side,
                mtf_reason=mtf_reason,
                triple=triple.as_dict() if triple else {},
                htf=htf_dict,
                stochastic=stoch_dict,
            )

    if not bool(settings.require_structure_align) and not bool(settings.require_triple_align):
        breakdown = score_regression_side(
            side=side,
            soft=soft,
            min_volume_ratio=settings.min_volume_ratio,
            regression=regression,
        )
        if bool(settings.require_regression_mtf_agree) and bool(settings.require_stochastic_confirm):
            ok_reason = "reg_arm_confirmed"
        elif bool(settings.require_stochastic_confirm):
            ok_reason = "reg_stoch_confirmed"
        elif bool(settings.require_regression_mtf_agree):
            ok_reason = "reg_arm_confirm_ok"
        else:
            ok_reason = "regression_signal_ok"
    else:
        assert mtf is not None
        breakdown = score_structure_side(
            side=side,
            mtf=mtf,
            soft=soft,
            min_volume_ratio=settings.min_volume_ratio,
            regression=regression,
            triple_ok=bool(triple.ok) if triple else False,
            htf=htf,
        )
        ok_reason = (
            "bos_choch_regression_aligned" if settings.require_triple_align else "structure_score_ok"
        )

    score = float(breakdown.total)
    soft_notes = list(breakdown.notes)
    if stochastic is not None and stochastic.ok:
        soft_notes.append(f"stoch_{stochastic.move}")
        if stochastic.k is not None:
            soft_notes.append(f"stoch_k={stochastic.k:.1f}")

    if score < float(settings.min_signal_score):
        return _reject(
            reason="score_below_floor",
            rejects=[f"score_below_floor:{settings.min_signal_score}"],
            score=score,
            soft_notes=tuple(soft_notes),
            breakdown=dict(breakdown.parts),
            mtf_reason=mtf_reason,
            side=side,
            triple=triple.as_dict() if triple else {},
            htf=htf_dict,
            stochastic=stoch_dict,
            cool_down=cool_dict,
        )

    # --- Anti-chase / momentum cool-down ALWAYS before place (REQUIRE_ANTI_CHASE=1) ---
    cool: CoolDownResult = evaluate_anti_chase(
        side=side,  # type: ignore[arg-type]
        candles=cool_down_candles,
        last_base=float(regression.last_base) if regression is not None else None,
        atr_length=int(settings.anti_chase_atr_length),
        atr_stretch=float(settings.anti_chase_atr_stretch),
        adverse_atr_stretch=float(settings.anti_chase_adverse_atr_stretch),
        consecutive_bars=int(settings.anti_chase_consecutive_bars),
        volume_climax_mult=float(settings.anti_chase_volume_climax_mult),
        rsi_length=int(settings.anti_chase_rsi_length),
        rsi_hot=float(settings.anti_chase_rsi_hot),
        rsi_cold=float(settings.anti_chase_rsi_cold),
        rsi_cool_buy_max=float(settings.anti_chase_rsi_cool_buy_max),
        rsi_cool_sell_min=float(settings.anti_chase_rsi_cool_sell_min),
        pullback_atr=float(settings.anti_chase_pullback_atr),
        near_base_atr=float(settings.anti_chase_near_base_atr),
        near_extreme_atr=float(settings.anti_chase_near_extreme_atr),
        lookback=int(settings.anti_chase_lookback),
    )
    cool_dict = cool.as_dict()
    soft_notes.extend(list(cool.notes))
    if not cool.ok:
        return _reject(
            reason="waiting_cool_down",
            rejects=list(cool.rejects) or ["anti_chase", "waiting_cool_down"],
            score=score,
            soft_notes=tuple(dict.fromkeys(soft_notes)),
            breakdown=dict(breakdown.parts),
            mtf_reason=mtf_reason,
            side=side,
            triple=triple.as_dict() if triple else {},
            htf=htf_dict,
            stochastic=stoch_dict,
            cool_down=cool_dict,
        )

    tier = "strong" if score >= float(settings.preferred_strong_score) else "eligible"
    return TradeDecision(
        ok=True,
        side=side,
        score=score,
        tier=tier,
        reason=ok_reason,
        rejects=(),
        soft_notes=tuple(dict.fromkeys(soft_notes)),
        breakdown=dict(breakdown.parts),
        mtf_reason=mtf_reason,
        triple=triple.as_dict() if triple else (
            {
                "ok": True,
                "bias": "bullish" if side == "BUY" else "bearish",
                "bos_direction": None,
                "choch_direction": None,
                "regression_bias": regression.bias if regression else None,
            }
            if regression
            else {}
        ),
        htf=htf_dict,
        stochastic=stoch_dict,
        cool_down=cool_dict,
    )
