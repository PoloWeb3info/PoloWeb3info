"""PRD §9.1 — Signal Scoring (weighted 100-point scale).

Initial engineering parameters — not proven probabilities of success.
A score must not independently authorize a trade.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot

# Initial engineering weights (must sum to 100)
SCORE_WEIGHTS: dict[str, int] = {
    "h1_trend": 15,
    "m15_trend": 15,
    "regression_trend": 15,
    "regression_channel_setup": 10,
    "ema_confirmation": 10,
    "rsi_confirmation": 10,
    "volume_confirmation": 10,
    "market_structure": 5,
    "liquidity_and_spread": 5,
    "risk_reward": 5,
}

SCORE_CONDITION_LABELS: dict[str, str] = {
    # Key kept as h1_trend for compatibility; scores MTF direction TF (default 30m).
    "h1_trend": "30m Direction Trend",
    "m15_trend": "15m Confirmation Trend",
    "regression_trend": "Regression Trend",
    "regression_channel_setup": "Regression Channel Setup",
    "ema_confirmation": "EMA Confirmation",
    "rsi_confirmation": "RSI Confirmation",
    "volume_confirmation": "Volume Confirmation",
    "market_structure": "Market Structure",
    "liquidity_and_spread": "Liquidity and Spread",
    "risk_reward": "Risk/Reward",
}

# Classification bands (env-overridable). 80+ = qualified (trade floor).
STRONG_MIN = int(os.getenv("SIGNAL_STRONG_MIN") or 85)
QUALIFIED_MIN = int(os.getenv("SIGNAL_QUALIFIED_MIN") or 80)
# Below QUALIFIED_MIN → Reject (no trade place)

CLASSIFICATION_STRONG = "strong_candidate"
CLASSIFICATION_QUALIFIED = "qualified_candidate"
CLASSIFICATION_REJECT = "reject"


@dataclass
class SignalScoringConfig:
    weights: dict[str, int] = field(default_factory=lambda: dict(SCORE_WEIGHTS))
    strong_min: int = STRONG_MIN
    qualified_min: int = QUALIFIED_MIN
    max_spread_bps: float = float(
        os.getenv("VBR_MAX_SPREAD_BPS") or os.getenv("MAX_SPREAD_BPS") or 50.0
    )
    min_liquidity_quote: float = float(os.getenv("MIN_LIQUIDITY_QUOTE") or 2_000.0)
    # Default R:R target for full points (TP/SL)
    target_rr: float = 1.5
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    # Hard rule
    score_authorizes_trade: bool = False

    def normalized(self) -> "SignalScoringConfig":
        w = dict(self.weights or SCORE_WEIGHTS)
        for k, v in SCORE_WEIGHTS.items():
            w.setdefault(k, v)
        total = sum(int(w[k]) for k in SCORE_WEIGHTS)
        if total != 100:
            # Rescale to 100 while preserving relative weights
            if total <= 0:
                w = dict(SCORE_WEIGHTS)
            else:
                scaled = {k: max(0, int(round(100 * int(w[k]) / total))) for k in SCORE_WEIGHTS}
                drift = 100 - sum(scaled.values())
                # Fix rounding drift on largest bucket
                top = max(SCORE_WEIGHTS, key=lambda x: scaled[x])
                scaled[top] = max(0, scaled[top] + drift)
                w = scaled
        return SignalScoringConfig(
            weights={k: int(w[k]) for k in SCORE_WEIGHTS},
            strong_min=int(self.strong_min),
            qualified_min=int(self.qualified_min),
            max_spread_bps=float(self.max_spread_bps),
            min_liquidity_quote=float(self.min_liquidity_quote),
            target_rr=float(self.target_rr),
            stop_loss_pct=float(self.stop_loss_pct),
            take_profit_pct=float(self.take_profit_pct),
            score_authorizes_trade=False,  # immutable engineering rule
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "weights": {
                SCORE_CONDITION_LABELS[k]: c.weights[k] for k in SCORE_WEIGHTS
            },
            "weights_keys": c.weights,
            "total": sum(c.weights.values()),
            "classification": {
                "strong_candidate": f"{c.strong_min}–100",
                "qualified_candidate": f"{c.qualified_min}–{c.strong_min - 1}",
                "reject": f"below {c.qualified_min}",
            },
            "strong_min": c.strong_min,
            "qualified_min": c.qualified_min,
            "score_authorizes_trade": False,
            "note": "Initial engineering parameters, not proven probabilities of success.",
            "section": "9.1_signal_scoring",
        }


def classify_score(score: float, cfg: SignalScoringConfig | None = None) -> str:
    cfg = (cfg or SignalScoringConfig()).normalized()
    if score >= cfg.strong_min:
        return CLASSIFICATION_STRONG
    if score >= cfg.qualified_min:
        return CLASSIFICATION_QUALIFIED
    return CLASSIFICATION_REJECT


def _clamp(points: float, weight: int) -> float:
    return max(0.0, min(float(weight), float(points)))


def _bias_points(bias: str | None, strength: str | None, weight: int, *, want: str = "bullish") -> tuple[float, str]:
    if not bias:
        return 0.0, "missing"
    if bias == want:
        if strength == "strong":
            return float(weight), f"{bias}/{strength}"
        if strength == "moderate":
            return float(weight) * 0.85, f"{bias}/{strength}"
        return float(weight) * 0.65, f"{bias}/{strength or 'weak'}"
    if bias == "neutral":
        return float(weight) * 0.25, f"neutral"
    # Opposed
    return 0.0, f"opposed:{bias}"


def score_signal(
    *,
    analysis: AnalysisSnapshot | None = None,
    market: MarketSnapshot | None = None,
    mtf: dict[str, Any] | None = None,
    factor_breakdown: list[dict[str, Any]] | None = None,
    cfg: SignalScoringConfig | None = None,
    side: str = "buy",
) -> dict[str, Any]:
    """Compute §9.1 weighted score for a BUY (or exit) candidate.

    Returns score 0–100, per-condition points, classification, and the hard
    rule that score alone never authorizes a trade.
    """
    cfg = (cfg or SignalScoringConfig()).normalized()
    analysis = analysis or AnalysisSnapshot(symbol="", ready=False)
    market = market or MarketSnapshot(symbol="", ready=False)
    vals = (analysis.indicators or {}).get("values") or {}
    reg = analysis.regression or {}
    factors = factor_breakdown or []
    want = "bullish" if side == "buy" else "bearish"
    want_struct = "uptrend" if side == "buy" else "downtrend"

    components: list[dict[str, Any]] = []

    def add(key: str, points: float, detail: str) -> None:
        w = int(cfg.weights[key])
        p = _clamp(points, w)
        components.append(
            {
                "key": key,
                "label": SCORE_CONDITION_LABELS[key],
                "weight": w,
                "points": round(p, 2),
                "detail": detail,
            }
        )

    # Resolve volume early — last-bar ratio can undershoot scanner surge on pump bars.
    vol_ratio = float(vals.get("volume_ratio") or (market.volume or {}).get("ratio") or 0)
    volume_breakout = bool(vals.get("volume_breakout"))
    if vol_ratio < 1.5 and not volume_breakout:
        try:
            from spot_ta_bot.modules.market_scanner import load_results, normalize_symbol

            sym_raw = normalize_symbol(str(getattr(market, "symbol", "") or getattr(analysis, "symbol", "") or ""))
            for row in (load_results() or {}).get("rows") or []:
                if normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or "")) != sym_raw:
                    continue
                scan_vol = float(row.get("volume_ratio") or 0)
                if scan_vol > vol_ratio:
                    vol_ratio = scan_vol
                volume_breakout = volume_breakout or bool(row.get("volume_breakout"))
                break
        except Exception:  # noqa: BLE001
            pass
    vbr_pump = volume_breakout or vol_ratio >= 1.5
    vbr_strong = volume_breakout or vol_ratio >= 2.0

    # ── 1h Trend (15) ──────────────────────────────────────────────────
    direction = (mtf or {}).get("direction") if mtf else None
    confirmation = (mtf or {}).get("confirmation") if mtf else None
    m15_bull_strong = bool(
        isinstance(confirmation, dict)
        and confirmation.get("bias") == "bullish"
        and confirmation.get("strength") in {"strong", "moderate", None, "weak"}
    )
    if isinstance(confirmation, dict) and confirmation.get("bias") == "bullish":
        m15_bull_strong = True
    if isinstance(direction, dict):
        pts, detail = _bias_points(direction.get("bias"), direction.get("strength"), cfg.weights["h1_trend"], want=want)
        # Strong opposed HTF → zero (veto context reflected in score)
        if direction.get("strong_bearish") and side == "buy":
            pts, detail = 0.0, "1h_strongly_bearish"
        elif direction.get("strong_bullish") and side == "sell":
            pts, detail = 0.0, "1h_strongly_bullish"
        # VBR: 1h neutral + strong 15m + volume surge — partial HTF credit (don't zero the whole pump).
        elif (
            side == "buy"
            and pts < cfg.weights["h1_trend"] * 0.5
            and vbr_pump
            and m15_bull_strong
            and direction.get("bias") in {None, "neutral", "sideways"}
        ):
            pts = cfg.weights["h1_trend"] * 0.45
            detail = "vbr_h1_neutral_m15_volume"
        add("h1_trend", pts, detail)
    else:
        # Fallback: use factor codes / ADX+EMA as weak proxy
        has = any(f.get("factor") == "multi_timeframe_trend" and f.get("side") == side for f in factors)
        add("h1_trend", cfg.weights["h1_trend"] * (0.5 if has else 0.0), "mtf_direction_unavailable")

    # ── 15m Trend (15) ─────────────────────────────────────────────────
    if isinstance(confirmation, dict):
        pts, detail = _bias_points(
            confirmation.get("bias"), confirmation.get("strength"), cfg.weights["m15_trend"], want=want
        )
        add("m15_trend", pts, detail)
    else:
        add("m15_trend", 0.0, "mtf_confirmation_unavailable")

    # ── Regression Trend (15) ──────────────────────────────────────────
    classification = reg.get("classification") or (reg.get("trend_analysis") or {}).get("classification")
    legacy = reg.get("trend")
    if side == "buy" and (classification == "bullish" or legacy == "up"):
        add("regression_trend", cfg.weights["regression_trend"], classification or str(legacy))
    elif side == "sell" and (classification == "bearish" or legacy == "down"):
        add("regression_trend", cfg.weights["regression_trend"], classification or str(legacy))
    elif classification in {"sideways", "neutral"} or legacy == "side":
        add("regression_trend", cfg.weights["regression_trend"] * 0.3, classification or "sideways")
    else:
        add("regression_trend", 0.0, classification or legacy or "none")

    # ── Regression Channel Setup (10) ──────────────────────────────────
    channel = reg.get("channel_signals") or {}
    h1_strong_bull = bool(
        isinstance(direction, dict)
        and (
            direction.get("strong_bullish")
            or (direction.get("bias") == "bullish" and direction.get("strength") in {"strong", "moderate"})
        )
    )
    if side == "buy":
        buys = list(channel.get("buy_candidates") or [])
        if "lower_channel_reclaim" in buys or reg.get("near_lower"):
            add("regression_channel_setup", cfg.weights["regression_channel_setup"], "lower_reclaim_or_near_lower")
        elif "regression_breakout_up" in buys or "breakout_up" in buys or any(
            "breakout" in str(b) for b in buys
        ):
            add("regression_channel_setup", cfg.weights["regression_channel_setup"], ",".join(buys) or "breakout")
        elif buys:
            add("regression_channel_setup", cfg.weights["regression_channel_setup"] * 0.7, ",".join(buys))
        elif vbr_strong and (classification == "bullish" or legacy == "up") and not reg.get("near_upper"):
            # Volume-breakout hold — real pumps often sit mid-channel after ignition.
            add(
                "regression_channel_setup",
                cfg.weights["regression_channel_setup"] * 0.85,
                "vbr_breakout_hold",
            )
        elif vbr_pump and (classification == "bullish" or legacy == "up") and not reg.get("near_upper"):
            add(
                "regression_channel_setup",
                cfg.weights["regression_channel_setup"] * 0.55,
                "vbr_mid_channel_volume",
            )
        elif (classification == "bullish" or legacy == "up") and not reg.get("near_upper"):
            # Tiny continuation crumb only — mid-channel bullish alone was inflating false scores.
            frac = 0.25 if h1_strong_bull else 0.1
            add(
                "regression_channel_setup",
                cfg.weights["regression_channel_setup"] * frac,
                "bullish_mid_channel_continuation",
            )
        else:
            add("regression_channel_setup", 0.0, "no_channel_buy_setup")
    else:
        exits = list(channel.get("exit_candidates") or [])
        if exits or reg.get("near_upper"):
            add("regression_channel_setup", cfg.weights["regression_channel_setup"], ",".join(exits) or "near_upper")
        else:
            add("regression_channel_setup", 0.0, "no_channel_exit_setup")

    # ── EMA Confirmation (10) ──────────────────────────────────────────
    ema_trend = vals.get("ema_trend")
    ema_bull = bool(vals.get("ema_crossover_bullish")) or ema_trend == "bullish"
    ema_bear = ema_trend == "bearish" or (
        vals.get("ema_9") is not None and vals.get("ema_20") is not None and vals["ema_9"] < vals["ema_20"]
    )
    if side == "buy" and ema_bull:
        pts = cfg.weights["ema_confirmation"]
        if vals.get("ema_pullback_near_20"):
            detail = "ema_bullish_pullback"
        else:
            detail = "ema_bullish_alignment"
            pts *= 0.9
        add("ema_confirmation", pts, detail)
    elif side == "sell" and ema_bear:
        add("ema_confirmation", cfg.weights["ema_confirmation"], "ema_bearish_alignment")
    else:
        add("ema_confirmation", 0.0, f"ema_trend={ema_trend}")

    # ── RSI Confirmation (10) ──────────────────────────────────────────
    # Pullback RSI scores highest; VBR volume pumps get momentum-zone credit (not only oversold).
    rsi = vals.get("rsi")
    if rsi is not None:
        rsi_f = float(rsi)
        if side == "buy":
            if rsi_f <= float((analysis.indicators or {}).get("config", {}).get("rsi_buy_below") or 30):
                add("rsi_confirmation", cfg.weights["rsi_confirmation"], f"oversold rsi={rsi_f:.1f}")
            elif 30 < rsi_f <= 55 and float(vals.get("macd_hist") or 0) >= 0:
                add("rsi_confirmation", cfg.weights["rsi_confirmation"] * 0.9, f"bullish_recovery rsi={rsi_f:.1f}")
            elif vals.get("rsi_divergence") == "bullish":
                add("rsi_confirmation", cfg.weights["rsi_confirmation"] * 0.85, "bullish_divergence")
            elif vbr_pump and 40.0 <= rsi_f <= 68.0 and float(vals.get("macd_hist") or 0) >= 0:
                add(
                    "rsi_confirmation",
                    cfg.weights["rsi_confirmation"] * (0.8 if vbr_strong else 0.65),
                    f"vbr_momentum rsi={rsi_f:.1f}",
                )
            elif (h1_strong_bull or (vbr_pump and m15_bull_strong)) and 55 < rsi_f <= 72 and float(
                vals.get("macd_hist") or 0
            ) >= 0:
                add(
                    "rsi_confirmation",
                    cfg.weights["rsi_confirmation"] * 0.55,
                    f"bull_continuation rsi={rsi_f:.1f}",
                )
            elif h1_strong_bull and 72 < rsi_f < 80:
                add(
                    "rsi_confirmation",
                    cfg.weights["rsi_confirmation"] * 0.25,
                    f"extended_bull rsi={rsi_f:.1f}",
                )
            else:
                add("rsi_confirmation", 0.0, f"rsi={rsi_f:.1f}")
        else:
            if rsi_f >= 70:
                add("rsi_confirmation", cfg.weights["rsi_confirmation"], f"overbought rsi={rsi_f:.1f}")
            elif vals.get("rsi_divergence") == "bearish":
                add("rsi_confirmation", cfg.weights["rsi_confirmation"] * 0.85, "bearish_divergence")
            else:
                add("rsi_confirmation", 0.0, f"rsi={rsi_f:.1f}")
    else:
        add("rsi_confirmation", 0.0, "rsi_unavailable")

    # ── Volume Confirmation (10) ───────────────────────────────────────
    if vol_ratio >= 1.5 or volume_breakout:
        add("volume_confirmation", cfg.weights["volume_confirmation"], f"ratio={vol_ratio:.2f}")
    elif vol_ratio >= 1.2:
        add("volume_confirmation", cfg.weights["volume_confirmation"] * 0.7, f"ratio={vol_ratio:.2f}")
    elif vol_ratio >= 1.0:
        add("volume_confirmation", cfg.weights["volume_confirmation"] * 0.35, f"ratio={vol_ratio:.2f}")
    elif h1_strong_bull and vol_ratio >= 0.7:
        # In strong trends quiet candles still carry prior expansion — partial credit.
        add("volume_confirmation", cfg.weights["volume_confirmation"] * 0.25, f"trend_quiet ratio={vol_ratio:.2f}")
    else:
        add("volume_confirmation", 0.0, f"ratio={vol_ratio:.2f}")

    # ── Market Structure (5) ───────────────────────────────────────────
    struct = (market.structure or {}).get("trend")
    ms = market.market_structure or {}
    if struct == want_struct:
        pts = float(cfg.weights["market_structure"])
        detail = struct
        if side == "buy" and ms.get("bos"):
            last = (ms.get("bos") or [])[-1]
            if isinstance(last, dict) and last.get("direction") == "bullish":
                detail = "uptrend+bos"
        add("market_structure", pts, detail)
    elif struct == "range" and vbr_pump and side == "buy":
        # Volume breakout often prints before structure labels flip to uptrend.
        add("market_structure", cfg.weights["market_structure"] * 0.6, "range_vbr_breakout")
    elif struct == "range":
        add("market_structure", cfg.weights["market_structure"] * 0.3, "range")
    else:
        add("market_structure", 0.0, str(struct or "unknown"))

    # ── Liquidity and Spread (5) ───────────────────────────────────────
    book = market.order_book or {}
    spread = float(book.get("spread_bps") or 0)
    depth = float(book.get("depth_quote") or book.get("liquidity_quote") or 0)
    liq_ok = depth <= 0 or depth >= cfg.min_liquidity_quote
    spread_ok = spread <= 0 or spread <= cfg.max_spread_bps
    if liq_ok and spread_ok and (depth > 0 or spread > 0):
        add(
            "liquidity_and_spread",
            cfg.weights["liquidity_and_spread"],
            f"spread_bps={spread:.1f} depth={depth:.0f}",
        )
    elif spread_ok or liq_ok:
        add(
            "liquidity_and_spread",
            cfg.weights["liquidity_and_spread"] * 0.4,
            f"partial spread_bps={spread:.1f} depth={depth:.0f}",
        )
    else:
        add(
            "liquidity_and_spread",
            0.0,
            f"fail spread_bps={spread:.1f} depth={depth:.0f}",
        )

    # ── Risk/Reward (5) ────────────────────────────────────────────────
    sl = float(cfg.stop_loss_pct or 0) or 1.0
    tp = float(cfg.take_profit_pct or 0) or 1.5
    rr = tp / sl if sl > 0 else 0.0
    # Prefer ATR-based distance if available
    atr = vals.get("atr")
    close = vals.get("close")
    if atr and close and float(close) > 0:
        atr_pct = float(atr) / float(close) * 100.0
        # Assume stop ~1×ATR, target ~cfg.target_rr×ATR
        if atr_pct > 0:
            rr = max(rr, float(cfg.target_rr))
    if rr >= cfg.target_rr:
        add("risk_reward", cfg.weights["risk_reward"], f"rr={rr:.2f}")
    elif rr >= cfg.target_rr * 0.75:
        add("risk_reward", cfg.weights["risk_reward"] * 0.7, f"rr={rr:.2f}")
    elif rr > 0:
        add("risk_reward", cfg.weights["risk_reward"] * 0.35, f"rr={rr:.2f}")
    else:
        add("risk_reward", 0.0, "rr_unavailable")

    total = round(sum(float(c["points"]) for c in components), 2)
    total = min(100.0, max(0.0, total))
    classification_label = classify_score(total, cfg)

    return {
        "section": "9.1_signal_scoring",
        "sections": ["9_signal_generation_engine", "9.1_signal_scoring"],
        "score": total,
        "max_score": 100,
        "classification": classification_label,
        "classification_label": {
            CLASSIFICATION_STRONG: "Strong Candidate",
            CLASSIFICATION_QUALIFIED: "Qualified Candidate",
            CLASSIFICATION_REJECT: "Reject",
        }.get(classification_label, classification_label),
        "bands": {
            "strong_candidate": f"{cfg.strong_min}–100",
            "qualified_candidate": f"{cfg.qualified_min}–{cfg.strong_min - 1}",
            "reject": f"below {cfg.qualified_min}",
        },
        "components": components,
        "weights": cfg.as_dict()["weights"],
        "side_scored": side,
        "score_authorizes_trade": False,
        "engineering_parameters_only": True,
        "note": (
            "Initial engineering parameters, not proven probabilities of success. "
            "A score must not independently authorize a trade."
        ),
        "passed_qualified_threshold": total >= cfg.qualified_min,
        "passed_strong_threshold": total >= cfg.strong_min,
    }


def apply_score_gate(
    *,
    allow_trade: bool,
    action: str,
    scoring: dict[str, Any],
) -> dict[str, Any]:
    """Enforce: score never authorizes; Reject demotes allow_trade."""
    classification = scoring.get("classification") or CLASSIFICATION_REJECT
    # Hard rule: score alone never flips allow_trade to True
    gated_allow = bool(allow_trade)
    reasons: list[str] = []
    if classification == CLASSIFICATION_REJECT:
        if gated_allow:
            reasons.append("score_reject_blocks_allow_trade")
        gated_allow = False
    # Even Strong/Qualified cannot authorize without prior allow_trade from engine+controls+risk
    return {
        "allow_trade": gated_allow,
        "action": action if gated_allow or action == "hold" else ("hold" if action == "buy" else action),
        "score_gate": {
            "classification": classification,
            "score_authorizes_trade": False,
            "would_authorize_from_score_alone": False,
            "reject_demotes_allow_trade": classification == CLASSIFICATION_REJECT,
            "reasons": reasons,
        },
    }
