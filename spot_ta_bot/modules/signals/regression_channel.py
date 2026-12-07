"""PRD §5.4 — Regression Channel Trading Signals (Spot-only).

A. Lower Channel Reclaim → potential BUY
B. Upper Channel Rejection → potential EXIT (never open a short)
C. Regression Breakout → breakout candidate
D. Regression Retest → continuation candidate
E. Regression Trend Reversal Warning → warning / evaluate EXIT
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RegressionChannelSignal:
    code: str
    kind: str  # buy | exit | breakout | continuation | warning
    side_hint: str  # long_entry | spot_exit | breakout_up | breakout_down | continuation | warn_exit
    confidence: float
    reasons: tuple[str, ...]
    spot_opens_short: bool = False  # always False — Spot-only system

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "kind": self.kind,
            "side_hint": self.side_hint,
            "confidence": round(self.confidence, 4),
            "reasons": list(self.reasons),
            "spot_opens_short": False,
            "section": "5.4_regression_channel_trading_signals",
        }


def _channel_levels(reg: dict[str, Any]) -> tuple[float | None, float | None, float | None]:
    ch = reg.get("regression_channel") or reg.get("channel") or {}
    pts = ch.get("points") or {}
    upper = pts.get("upper") or []
    mid = pts.get("middle") or (reg.get("regression_line") or {}).get("points") or []
    lower = pts.get("lower") or []
    if not upper or not lower or not mid:
        # fallback endpoints
        u = ch.get("upper_end")
        l = ch.get("lower_end")
        m = (reg.get("trendline") or {}).get("end") or ch.get("middle_end")
        return (
            float(u) if u is not None else None,
            float(m) if m is not None else None,
            float(l) if l is not None else None,
        )
    return float(upper[-1]["value"]), float(mid[-1]["value"]), float(lower[-1]["value"])


def _bullish_candle(c: dict[str, float]) -> bool:
    return float(c["close"]) > float(c["open"])


def _bearish_candle(c: dict[str, float]) -> bool:
    return float(c["close"]) < float(c["open"])


def _body_frac(c: dict[str, float]) -> float:
    h, l = float(c["high"]), float(c["low"])
    rng = max(h - l, 1e-12)
    return abs(float(c["close"]) - float(c["open"])) / rng


def _htf_bullish(market: dict[str, Any], reg: dict[str, Any], htf: str | None) -> bool:
    if htf in {"bullish", "up", "uptrend"}:
        return True
    structure = ((market.get("structure") if market else None) or {}).get("trend")
    if structure == "uptrend":
        return True
    cls = reg.get("classification") or (reg.get("trend_analysis") or {}).get("classification")
    return cls == "bullish" or reg.get("trend") == "up"


def _htf_bearish(market: dict[str, Any], reg: dict[str, Any], htf: str | None) -> bool:
    if htf in {"bearish", "down", "downtrend"}:
        return True
    structure = ((market.get("structure") if market else None) or {}).get("trend")
    if structure == "downtrend":
        return True
    cls = reg.get("classification") or (reg.get("trend_analysis") or {}).get("classification")
    return cls == "bearish" or reg.get("trend") == "down"


def _rsi_buy_ok(vals: dict[str, Any], cfg_buy_below: float = 35.0) -> bool:
    rsi = vals.get("rsi")
    if rsi is None:
        return False
    return float(rsi) <= float(cfg_buy_below) + 15.0  # oversold zone or recovering through mid-low


def _volume_expanded(market: dict[str, Any], min_ratio: float = 1.5) -> bool:
    """Breakout-grade volume — aligned with VBR / indicator breakout (1.5×)."""
    ratio = float(((market or {}).get("volume") or {}).get("ratio") or 0)
    return ratio >= min_ratio


def _scan_recent_break(
    candles: list[dict[str, float]],
    *,
    upper: float,
    lower: float,
    lookback: int = 12,
) -> dict[str, Any]:
    """Find recent outside close and whether price later returned to the boundary."""
    if len(candles) < 4:
        return {"broke_above": False, "broke_below": False}
    window = candles[-(lookback + 1) : -1]  # exclude current
    broke_above_i = None
    broke_below_i = None
    for i, c in enumerate(window):
        cl = float(c["close"])
        if cl > upper:
            broke_above_i = i
        if cl < lower:
            broke_below_i = i
    return {
        "broke_above": broke_above_i is not None,
        "broke_below": broke_below_i is not None,
        "broke_above_i": broke_above_i,
        "broke_below_i": broke_below_i,
    }


def _slope_r2_shift(candles: list[dict[str, float]], lookback: int) -> dict[str, Any]:
    """Compare early vs late window OLS slope/R² for reversal warning (no external state)."""
    from spot_ta_bot.modules.analysis.regression import least_squares_linear_regression

    if len(candles) < max(20, lookback // 2):
        return {"ok": False}
    window = candles[-lookback:] if len(candles) >= lookback else candles
    closes = [float(c["close"]) for c in window]
    n = len(closes)
    half = n // 2
    if half < 5:
        return {"ok": False}
    early = least_squares_linear_regression(closes[:half])
    late = least_squares_linear_regression(closes[half:])
    full = least_squares_linear_regression(closes)
    return {
        "ok": True,
        "early_slope": float(early["slope"]),
        "late_slope": float(late["slope"]),
        "early_r2": float(early["r_squared"]),
        "late_r2": float(late["r_squared"]),
        "full_r2": float(full["r_squared"]),
        "slope_sign_flipped": (early["slope"] > 0 and late["slope"] < 0)
        or (early["slope"] < 0 and late["slope"] > 0),
        "r2_decreased": float(late["r_squared"]) + 0.05 < float(early["r_squared"]),
        "slope_delta": float(late["slope"]) - float(early["slope"]),
    }


def detect_regression_channel_signals(
    *,
    candles: list[dict[str, float]],
    regression: dict[str, Any],
    indicators: dict[str, Any] | None = None,
    market: dict[str, Any] | None = None,
    htf_trend: str | None = None,
    rsi_buy_below: float = 35.0,
    enabled: bool = True,
) -> dict[str, Any]:
    """Detect §5.4 A–E signals. Spot-only: never emit short-open intents."""
    market = market or {}
    indicators = indicators or {}
    vals = indicators.get("values") or indicators
    empty = {
        "ok": False,
        "section": "5.4_regression_channel_trading_signals",
        "spot_only": True,
        "never_opens_short": True,
        "signals": [],
        "active_codes": [],
        "buy_candidates": [],
        "exit_candidates": [],
        "breakout_candidates": [],
        "warnings": [],
    }
    if not enabled:
        return {**empty, "ok": True, "reason": "regression_signals_disabled"}
    if not regression.get("ready") or len(candles) < 5:
        return {**empty, "reason": "insufficient_data"}

    upper, mid, lower = _channel_levels(regression)
    if upper is None or lower is None or mid is None:
        return {**empty, "reason": "channel_levels_missing"}

    cur = candles[-1]
    prev = candles[-2]
    cur_o, cur_h, cur_l, cur_c = float(cur["open"]), float(cur["high"]), float(cur["low"]), float(cur["close"])
    prev_o, prev_h, prev_l, prev_c = float(prev["open"]), float(prev["high"]), float(prev["low"]), float(prev["close"])

    signals: list[RegressionChannelSignal] = []
    lookback = int(regression.get("lookback") or min(100, len(candles)))

    # ── A. Lower Channel Reclaim → BUY ─────────────────────────────────
    touched_or_below = prev_l <= lower or prev_c < lower
    closed_back_inside = cur_c > lower and cur_c < upper
    bull_conf = _bullish_candle(cur)
    rsi_ok = _rsi_buy_ok(vals, rsi_buy_below)
    htf_ok = _htf_bullish(market, regression, htf_trend)
    # Require non-bearish regression regime — reclaim against bearish slope is a trap
    cls_now = regression.get("classification") or (regression.get("trend_analysis") or {}).get("classification")
    regime_ok = cls_now in {None, "", "bullish", "sideways", "neutral_bullish"} or regression.get("trend") in {
        None,
        "",
        "up",
        "flat",
        "side",
    }
    if touched_or_below and closed_back_inside and bull_conf and rsi_ok and htf_ok and regime_ok:
        reasons = [
            "lower_channel_touched_or_breached",
            "close_back_inside_channel",
            "bullish_candle_confirmation",
            "rsi_confirmation",
            "higher_timeframe_trend_confirmation",
        ]
        conf = 0.55 + (0.1 if float(vals.get("rsi") or 50) <= rsi_buy_below else 0) + (0.1 if htf_ok else 0)
        signals.append(
            RegressionChannelSignal(
                code="lower_channel_reclaim",
                kind="buy",
                side_hint="long_entry",
                confidence=min(0.95, conf),
                reasons=tuple(reasons),
            )
        )

    # ── B. Upper Channel Rejection → EXIT (spot only, no short) ───────
    touched_or_above = prev_h >= upper or prev_c > upper
    closed_back_inside_from_top = cur_c < upper and cur_c > lower
    bear_mom = _bearish_candle(cur) or (vals.get("macd_hist") is not None and float(vals["macd_hist"]) < 0)
    if touched_or_above and closed_back_inside_from_top and bear_mom:
        reasons = [
            "upper_channel_touched_or_breached",
            "close_back_inside_channel",
            "bearish_momentum_confirmation",
            "spot_exit_only_no_short",
        ]
        signals.append(
            RegressionChannelSignal(
                code="upper_channel_rejection",
                kind="exit",
                side_hint="spot_exit",
                confidence=0.7,
                reasons=tuple(reasons),
            )
        )

    # ── C. Regression Breakout ─────────────────────────────────────────
    outside_up = cur_c > upper
    outside_down = cur_c < lower
    vol_ok = _volume_expanded(market)
    strong = _body_frac(cur) >= 0.45
    if outside_up and vol_ok and strong and _bullish_candle(cur) and _htf_bullish(market, regression, htf_trend):
        signals.append(
            RegressionChannelSignal(
                code="regression_breakout_up",
                kind="breakout",
                side_hint="breakout_up",
                confidence=0.72,
                reasons=(
                    "close_outside_upper_channel",
                    "volume_increase",
                    "breakout_candle_confirmation",
                    "higher_timeframe_trend_supports",
                ),
            )
        )
    if outside_down and vol_ok and strong and _bearish_candle(cur):
        # Spot: downside breakout is an exit / risk candidate — never a short open
        signals.append(
            RegressionChannelSignal(
                code="regression_breakout_down",
                kind="breakout",
                side_hint="spot_exit",
                confidence=0.7,
                reasons=(
                    "close_outside_lower_channel",
                    "volume_increase",
                    "breakout_candle_confirmation",
                    "spot_exit_candidate_no_short",
                ),
            )
        )

    # ── D. Regression Retest ───────────────────────────────────────────
    recent = _scan_recent_break(candles, upper=upper, lower=lower, lookback=12)
    near_upper = abs(cur_c - upper) / max(abs(upper), 1e-12) <= 0.0025 or (cur_l <= upper <= cur_h)
    near_lower = abs(cur_c - lower) / max(abs(lower), 1e-12) <= 0.0025 or (cur_l <= lower <= cur_h)
    # Break above then retest upper as support
    if recent["broke_above"] and near_upper and cur_c >= upper * 0.998 and _bullish_candle(cur) and not outside_down:
        signals.append(
            RegressionChannelSignal(
                code="regression_retest_support",
                kind="continuation",
                side_hint="continuation",
                confidence=0.68,
                reasons=(
                    "prior_break_above_channel",
                    "retest_broken_upper_boundary",
                    "boundary_acting_as_support",
                    "confirmation_candle_close",
                ),
            )
        )
    # Break below then retest lower as resistance → exit pressure (spot)
    if recent["broke_below"] and near_lower and cur_c <= lower * 1.002 and _bearish_candle(cur) and not outside_up:
        signals.append(
            RegressionChannelSignal(
                code="regression_retest_resistance",
                kind="continuation",
                side_hint="spot_exit",
                confidence=0.66,
                reasons=(
                    "prior_break_below_channel",
                    "retest_broken_lower_boundary",
                    "boundary_acting_as_resistance",
                    "confirmation_candle_close",
                    "spot_exit_candidate_no_short",
                ),
            )
        )

    # ── E. Regression Trend Reversal Warning ───────────────────────────
    shift = _slope_r2_shift(candles, lookback)
    crossed_baseline = (prev_c - mid) * (cur_c - mid) < 0
    opposite_mom = False
    cls = regression.get("classification") or (regression.get("trend_analysis") or {}).get("classification")
    if cls == "bullish" and (_bearish_candle(cur) or (vals.get("macd_hist") is not None and float(vals["macd_hist"]) < 0)):
        opposite_mom = True
    if cls == "bearish" and (_bullish_candle(cur) or (vals.get("macd_hist") is not None and float(vals["macd_hist"]) > 0)):
        opposite_mom = True
    slope_changed = bool(
        shift.get("ok")
        and (
            shift.get("slope_sign_flipped")
            or abs(float(shift.get("slope_delta") or 0)) > max(abs(float(shift.get("early_slope") or 0)) * 0.35, 1e-9)
        )
    )
    r2_weak = bool(shift.get("ok") and (shift.get("r2_decreased") or float(shift.get("late_r2") or 1) < 0.35))
    reversal_hits = sum([slope_changed, crossed_baseline, r2_weak, opposite_mom])
    if shift.get("ok") and reversal_hits >= 3:
        signals.append(
            RegressionChannelSignal(
                code="regression_trend_reversal_warning",
                kind="warning",
                side_hint="warn_exit",
                confidence=0.75,
                reasons=(
                    "slope_changed_significantly",
                    "price_crossed_regression_baseline",
                    "r_squared_decreased",
                    "opposite_direction_momentum",
                    "evaluate_existing_position_exit",
                ),
            )
        )

    buy_codes = [s.code for s in signals if s.kind == "buy" or s.side_hint in {"long_entry", "continuation", "breakout_up"}]
    exit_codes = [s.code for s in signals if s.kind == "exit" or s.side_hint in {"spot_exit", "warn_exit"}]
    breakout_codes = [s.code for s in signals if s.kind == "breakout"]
    warn_codes = [s.code for s in signals if s.kind == "warning"]

    return {
        "ok": True,
        "section": "5.4_regression_channel_trading_signals",
        "spot_only": True,
        "never_opens_short": True,
        "channel_levels": {"upper": upper, "middle": mid, "lower": lower},
        "signals": [s.as_dict() for s in signals],
        "active_codes": [s.code for s in signals],
        "buy_candidates": buy_codes,
        "exit_candidates": exit_codes,
        "breakout_candidates": breakout_codes,
        "warnings": warn_codes,
        "slope_r2_shift": shift if shift.get("ok") else None,
        "note": "Spot-only: upper rejection / downside breakout / retest resistance / reversal warn → EXIT candidates only (no short open)",
    }
