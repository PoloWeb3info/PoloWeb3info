"""Step 3.5 — Multi-Timeframe Analysis hierarchy.

1D  Macro Trend
4H  Primary Structure
1H  Setup Confirmation (pullback / continuation)
15M Entry Confirmation (structure / CHoCH)
5M  Execution Timing

Aligned stack → standard opportunity.
1D vs 4H conflict → counter-trend with separate risk classification.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.indicators import ema, rsi
from ai_futures_pro.analysis.structure import analyze_market_structure
from ai_futures_pro.candles.engine import CandleEngine, CandleSeries


MTF_HIERARCHY: list[dict[str, str]] = [
    {"tf": "1d", "role": "macro_trend", "label": "1D — Macro Trend"},
    {"tf": "4h", "role": "primary_structure", "label": "4H — Primary Structure"},
    {"tf": "1h", "role": "setup_confirmation", "label": "1H — Setup Confirmation"},
    {"tf": "15m", "role": "entry_confirmation", "label": "15M — Entry Confirmation"},
    {"tf": "5m", "role": "execution_timing", "label": "5M — Execution Timing"},
]

# How many klines to fetch per TF (resource-aware)
MTF_LIMITS: dict[str, int] = {
    "1d": 120,
    "4h": 120,
    "1h": 120,
    "15m": 120,
    "5m": 120,
}


def _bias_from_series(series: CandleSeries) -> dict[str, Any]:
    if len(series.closes) < 30:
        return {
            "timeframe": series.timeframe,
            "bias": "unknown",
            "structure_event": None,
            "trend_state": "unknown",
            "pullback": False,
            "status": "insufficient_bars",
        }
    structure = analyze_market_structure(series.highs, series.lows, series.closes)
    e21 = ema(series.closes, 21)
    e50 = ema(series.closes, 50)
    r = rsi(series.closes, 14)
    ema_bias = "unknown"
    if e21[-1] is not None and e50[-1] is not None:
        ema_bias = "bullish" if e21[-1] > e50[-1] else "bearish"

    bias = structure.get("bias") or "unknown"
    if bias in {"range", "unknown"} and ema_bias in {"bullish", "bearish"}:
        bias = ema_bias
    elif bias == "range":
        bias = "range"

    # Pullback heuristic: higher-TF bullish but last swing is LH/HL dip / RSI cooled
    pullback = False
    labels = structure.get("labels") or []
    if bias == "bullish" and (
        "LH" in labels[-3:] or (r[-1] is not None and 35 <= r[-1] <= 50)
    ):
        pullback = True
    if bias == "bearish" and (
        "HL" in labels[-3:] or (r[-1] is not None and 50 <= r[-1] <= 65)
    ):
        pullback = True

    return {
        "timeframe": series.timeframe,
        "bias": bias,
        "ema_bias": ema_bias,
        "structure_event": structure.get("event"),
        "trend_state": structure.get("trend_state"),
        "regime": structure.get("regime"),
        "labels": labels[-6:],
        "pullback": pullback,
        "rsi": r[-1],
        "status": "ok",
    }


def classify_mtf(stack: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Build opportunity class from hierarchy readings."""
    d1 = (stack.get("1d") or {}).get("bias") or "unknown"
    h4 = (stack.get("4h") or {}).get("bias") or "unknown"
    h1 = stack.get("1h") or {}
    m15 = stack.get("15m") or {}
    m5 = stack.get("5m") or {}

    narrative: list[str] = []
    if d1 in {"bullish", "bearish"}:
        narrative.append(f"1D {d1.capitalize()}")
    if h4 in {"bullish", "bearish", "range"}:
        narrative.append(f"4H {h4.capitalize()}")
    if h1.get("pullback"):
        narrative.append("1H Pullback")
    elif h1.get("bias") in {"bullish", "bearish"}:
        narrative.append(f"1H {str(h1.get('bias')).capitalize()}")
    ev15 = m15.get("structure_event")
    if ev15:
        narrative.append(f"15M {ev15}")
    elif m15.get("bias") in {"bullish", "bearish"}:
        narrative.append(f"15M {str(m15.get('bias')).capitalize()}")
    if m5.get("bias") in {"bullish", "bearish"}:
        narrative.append(f"5M {str(m5.get('bias')).capitalize()} Entry")

    # Counter-trend: macro vs primary conflict
    counter_trend = (
        d1 in {"bullish", "bearish"}
        and h4 in {"bullish", "bearish"}
        and d1 != h4
    )

    # HARD (XPL lesson): 5M execution bias opposing the side never counts as
    # aligned — even when 15M CHoCH/BOS agrees with HTF. Narrative may still
    # show "5M Bullish Entry" while opportunity is forced WAIT.
    m5_bias = m5.get("bias")
    m5_against_long = m5_bias == "bearish"
    m5_against_short = m5_bias == "bullish"
    m5_ok_long = m5_bias in {"bullish", "unknown", "range", None, ""}
    m5_ok_short = m5_bias in {"bearish", "unknown", "range", None, ""}

    aligned_long = (
        d1 == "bullish"
        and h4 == "bullish"
        and not m5_against_long
        and (
            h1.get("pullback")
            or h1.get("bias") in {"bullish", "range"}
            or m15.get("structure_event") == "CHoCH_up"
            or m15.get("bias") == "bullish"
        )
        and (
            m15.get("structure_event") in {"CHoCH_up", "BOS_up"}
            or m15.get("bias") == "bullish"
            or m5_bias == "bullish"
        )
    )
    aligned_short = (
        d1 == "bearish"
        and h4 == "bearish"
        and not m5_against_short
        and (
            h1.get("pullback")
            or h1.get("bias") in {"bearish", "range"}
            or m15.get("structure_event") == "CHoCH_down"
            or m15.get("bias") == "bearish"
        )
        and (
            m15.get("structure_event") in {"CHoCH_down", "BOS_down"}
            or m15.get("bias") == "bearish"
            or m5_bias == "bearish"
        )
    )

    # Soft alignment: 4H+15M agree even if 1D missing/unknown
    soft_long = (
        not counter_trend
        and h4 == "bullish"
        and (m15.get("bias") == "bullish" or m15.get("structure_event") in {"CHoCH_up", "BOS_up"})
        and m5_ok_long
        and not m5_against_long
    )
    soft_short = (
        not counter_trend
        and h4 == "bearish"
        and (m15.get("bias") == "bearish" or m15.get("structure_event") in {"CHoCH_down", "BOS_down"})
        and m5_ok_short
        and not m5_against_short
    )

    if aligned_long:
        opportunity = "LONG"
        alignment = "aligned_trend"
        risk_class = "standard"
    elif aligned_short:
        opportunity = "SHORT"
        alignment = "aligned_trend"
        risk_class = "standard"
    elif (
        counter_trend
        and h4 == "bullish"
        and not m5_against_long
        and (
            m15.get("bias") == "bullish" or m15.get("structure_event") in {"CHoCH_up", "BOS_up"}
        )
    ):
        opportunity = "LONG"
        alignment = "counter_trend"
        risk_class = "counter_trend_elevated"
    elif (
        counter_trend
        and h4 == "bearish"
        and not m5_against_short
        and (
            m15.get("bias") == "bearish" or m15.get("structure_event") in {"CHoCH_down", "BOS_down"}
        )
    ):
        opportunity = "SHORT"
        alignment = "counter_trend"
        risk_class = "counter_trend_elevated"
    elif soft_long:
        opportunity = "LONG"
        alignment = "partial_align"
        risk_class = "reduced_size"
    elif soft_short:
        opportunity = "SHORT"
        alignment = "partial_align"
        risk_class = "reduced_size"
    # LTF bounce against a unified 1D+4H stack is watch-only — never a place side.
    # (Previously tagged counter_trend LONG/SHORT and got auto-placed against macro.)
    elif (d1 == "bearish" and h4 == "bearish") and (
        m15.get("structure_event") in {"CHoCH_up", "BOS_up"}
        or (m15.get("bias") == "bullish" and m5_bias == "bullish")
        or m5_against_short
    ):
        opportunity = "WAIT"
        alignment = "ltf_against_htf"
        risk_class = "none"
        narrative.append("LTF vs unified HTF bearish — no place")
    elif (d1 == "bullish" and h4 == "bullish") and (
        m15.get("structure_event") in {"CHoCH_down", "BOS_down"}
        or (m15.get("bias") == "bearish" and m5_bias == "bearish")
        or m5_against_long
    ):
        opportunity = "WAIT"
        alignment = "ltf_against_htf"
        risk_class = "none"
        narrative.append("LTF vs unified HTF bullish — no place")
    # Mixed HTF but clear LTF BOS/CHoCH entry — partial, reduced size
    elif (
        m15.get("structure_event") in {"CHoCH_up", "BOS_up"}
        and m5_ok_long
        and not m5_against_long
    ):
        opportunity = "LONG"
        alignment = "partial_align"
        risk_class = "reduced_size"
    elif (
        m15.get("structure_event") in {"CHoCH_down", "BOS_down"}
        and m5_ok_short
        and not m5_against_short
    ):
        opportunity = "SHORT"
        alignment = "partial_align"
        risk_class = "reduced_size"
    else:
        opportunity = "WAIT"
        alignment = "mixed" if counter_trend else "no_setup"
        risk_class = "counter_trend_elevated" if counter_trend else "none"

    # Final HARD override — any path that still chose a side with opposing 5M
    # execution bias is forced to WAIT (XPL: SHORT + "5M Bullish Entry").
    if opportunity == "SHORT" and m5_against_short:
        opportunity = "WAIT"
        alignment = "ltf_against_htf"
        risk_class = "none"
        narrative.append("5M bullish blocks SHORT place")
    elif opportunity == "LONG" and m5_against_long:
        opportunity = "WAIT"
        alignment = "ltf_against_htf"
        risk_class = "none"
        narrative.append("5M bearish blocks LONG place")

    # Risk multipliers for position sizing
    risk_mult = {
        "standard": 1.0,
        "reduced_size": 0.6,
        "counter_trend_elevated": 0.35,
        "none": 0.0,
    }.get(risk_class, 0.5)

    return {
        "opportunity": opportunity,
        "alignment": alignment,
        "risk_class": risk_class,
        "risk_size_mult": risk_mult,
        "counter_trend": counter_trend,
        "narrative": narrative,
        "example_match": aligned_long
        or (
            d1 == "bullish"
            and h4 == "bullish"
            and h1.get("pullback")
            and m15.get("structure_event") in {"CHoCH_up", "BOS_up"}
        ),
        "gates": {
            "macro_1d": d1,
            "primary_4h": h4,
            "setup_1h": "pullback" if h1.get("pullback") else h1.get("bias"),
            "entry_15m": m15.get("structure_event") or m15.get("bias"),
            "exec_5m": m5.get("bias"),
        },
    }


def analyze_multi_timeframe(
    series_by_tf: dict[str, CandleSeries],
) -> dict[str, Any]:
    stack: dict[str, dict[str, Any]] = {}
    hierarchy_out: list[dict[str, Any]] = []
    for row in MTF_HIERARCHY:
        tf = row["tf"]
        series = series_by_tf.get(tf)
        if series is None:
            reading = {
                "timeframe": tf,
                "bias": "unknown",
                "status": "missing",
                "role": row["role"],
                "label": row["label"],
            }
        else:
            reading = _bias_from_series(series)
            reading["role"] = row["role"]
            reading["label"] = row["label"]
        stack[tf] = reading
        hierarchy_out.append(reading)

    classification = classify_mtf(stack)
    return {
        "step": "3.5",
        "engine": "multi_timeframe_v1",
        "hierarchy": MTF_HIERARCHY,
        "stack": stack,
        "readings": hierarchy_out,
        "classification": classification,
        "rule": "counter_trend_gets_separate_risk_class",
    }


def build_mtf_series_map(
    symbol: str,
    fetch_klines,
    candle_engine: CandleEngine | None = None,
) -> dict[str, CandleSeries]:
    """fetch_klines(symbol, interval, limit) -> raw klines list."""
    eng = candle_engine or CandleEngine()
    out: dict[str, CandleSeries] = {}
    for row in MTF_HIERARCHY:
        tf = row["tf"]
        raw = fetch_klines(symbol, tf, MTF_LIMITS.get(tf, 120))
        out[tf] = eng.closed_bars(eng.parse(symbol, tf, raw))
    return out
