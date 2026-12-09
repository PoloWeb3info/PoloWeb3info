"""Feature extraction for Step 5.4 ML / ensemble models."""

from __future__ import annotations

from typing import Any


FEATURE_NAMES = [
    "setup_score_norm",
    "confirm_ok_ratio",
    "structure_bull",
    "structure_bear",
    "structure_range",
    "tech_bull",
    "tech_bear",
    "mtf_aligned",
    "mtf_partial",
    "mtf_counter",
    "liq_eligible",
    "liq_sweep_aligned",
    "buy_pressure",
    "rel_volume",
    "funding_sign",
    "oi_increasing",
    "entry_confirmation",
    "risk_reward_cap",
    "side_long",
    "side_short",
]


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def extract_features(report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a fixed-length numeric feature vector from a decision report."""
    report = report or {}
    decision = (report.get("decision") or "WAIT").upper()
    setup = _f(
        (report.get("ai_score") or {}).get("total")
        if isinstance(report.get("ai_score"), dict)
        else report.get("setup_score") or report.get("score"),
        50.0,
    )
    confs = report.get("confirmations") or []
    conf_ok = sum(1 for c in confs if c.get("ok"))
    conf_n = max(1, len(confs))

    ms = report.get("market_structure") or report.get("structure") or {}
    bias = (ms.get("bias") or "").lower()
    tech = ((report.get("technical") or {}).get("tech_score") or {})
    tech_bias = (tech.get("bias") or "").lower()
    mtf = ((report.get("multi_timeframe") or {}).get("classification") or {})
    align = mtf.get("alignment") or "unknown"
    liq = report.get("liquidity") or {}
    sweeps = liq.get("sweeps") or []
    oflow = report.get("order_flow") or (report.get("layers") or {}).get("order_flow") or {}
    vol = report.get("volume") or {}
    fi = report.get("futures_intel") or {}
    funding = _f((fi.get("funding") or {}).get("last_funding_rate"), 0.0)
    oi_dir = (fi.get("oi") or {}).get("direction")
    rr = report.get("risk_reward")
    if rr is None:
        rr = (report.get("trade_decision") or {}).get("risk_reward")
    entry = report.get("entry_confirmation")
    if entry is None:
        entry = (report.get("trade_decision") or {}).get("entry_confirmation")

    sweep_aligned = 0.0
    if decision == "LONG" and any(s.get("side") == "bullish_sweep" for s in sweeps):
        sweep_aligned = 1.0
    if decision == "SHORT" and any(s.get("side") == "bearish_sweep" for s in sweeps):
        sweep_aligned = 1.0

    vec = {
        "setup_score_norm": max(0.0, min(1.0, setup / 100.0)),
        "confirm_ok_ratio": conf_ok / conf_n,
        "structure_bull": 1.0 if bias in {"bullish", "bull"} else 0.0,
        "structure_bear": 1.0 if bias in {"bearish", "bear"} else 0.0,
        "structure_range": 1.0 if bias in {"range", "ranging"} else 0.0,
        "tech_bull": 1.0 if tech_bias in {"bull", "bullish"} else 0.0,
        "tech_bear": 1.0 if tech_bias in {"bear", "bearish"} else 0.0,
        "mtf_aligned": 1.0 if align == "aligned_trend" else 0.0,
        "mtf_partial": 1.0 if align == "partial_align" else 0.0,
        "mtf_counter": 1.0 if align == "counter_trend" else 0.0,
        "liq_eligible": 1.0 if liq.get("entry_eligible") else 0.0,
        "liq_sweep_aligned": sweep_aligned,
        "buy_pressure": 1.0 if oflow.get("buy_pressure") else 0.0,
        "rel_volume": max(0.0, min(3.0, _f(vol.get("rel_volume"), 1.0))) / 3.0,
        "funding_sign": max(-1.0, min(1.0, funding * 1000.0)),
        "oi_increasing": 1.0 if oi_dir == "increasing" else 0.0,
        "entry_confirmation": 1.0 if entry else 0.0,
        "risk_reward_cap": max(0.0, min(3.0, _f(rr, 0.0))) / 3.0,
        "side_long": 1.0 if decision == "LONG" else 0.0,
        "side_short": 1.0 if decision == "SHORT" else 0.0,
    }
    ordered = [vec[n] for n in FEATURE_NAMES]
    return {
        "names": list(FEATURE_NAMES),
        "values": ordered,
        "map": vec,
        "decision": decision,
        "setup_score": setup,
    }
