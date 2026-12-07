"""Entry reject filters for Volume Breakout + Retest (Phase 2)."""

from __future__ import annotations

import os
from typing import Any

from spot_ta_bot.modules.volume_breakout_top100.config import load_vbr_config


def _structure_optional() -> bool:
    return (os.getenv("VBR_STRATEGY_C_OPTIONAL") or "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def evaluate_entry_rejects(
    *,
    volume_ratio: float,
    change_24h_pct: float,
    spread_bps: float,
    btc_change_24h_pct: float | None = None,
    expected_net_usdt: float | None = None,
    round_trip_cost_usdt: float | None = None,
    signal_score: float | None = None,
    extension_atr: float | None = None,
    retest_ok: bool | None = None,
    quote_volume_24h: float | None = None,
) -> dict[str, Any]:
    """Return reject reasons. Empty reasons => not rejected by these filters.

    Late-pump is split:
    - absolute chase (> max_chase_change_24h_pct) → hard reject
    - above soft entry cap without strong volume / with ATR extension → reject
      (skipped when VBR_STRATEGY_C_OPTIONAL — structure soft)
    - structured VBR (volume surge + retest + not extended) may pass up to chase cap

    Liquidity: 24h USDT quote volume below min_quote_volume_24h (default $1M) hard-rejects.
    """
    cfg = load_vbr_config()
    reasons: list[str] = []
    details: dict[str, Any] = {}

    vol = float(volume_ratio or 0)
    chg = float(change_24h_pct or 0)
    min_vol = float(cfg.min_volume_ratio)
    min_qv = float(getattr(cfg, "min_quote_volume_24h", 1_000_000.0) or 0)
    soft_cap = float(cfg.max_entry_change_24h_pct)
    chase_cap = float(getattr(cfg, "max_chase_change_24h_pct", 22.0) or 22.0)
    max_ext = 2.5
    optional = _structure_optional()

    # Hard volume-ratio floor disabled when min_volume_ratio ≤ 0 (default).
    if min_vol > 0 and vol < min_vol:
        reasons.append("no_volume")
        details["volume_ratio"] = volume_ratio

    # Hard 24h quote-volume floor (default ≥ $1M USDT) — illiquid coins never trade.
    if min_qv > 0 and quote_volume_24h is not None and float(quote_volume_24h) < min_qv:
        reasons.append("low_quote_volume")
        details["quote_volume_24h"] = float(quote_volume_24h)
        details["min_quote_volume_24h"] = min_qv

    late = False
    if chg > chase_cap:
        late = True
        details["late_pump_kind"] = "absolute_chase"
    elif chg > soft_cap:
        if optional:
            # Strategy C structure optional: soft-cap pumps are not late_pump rejects.
            details["late_pump_kind"] = "soft_cap_structure_optional"
            details["structured_pump"] = True
            details["structure_optional"] = True
        else:
            retest = bool(retest_ok) if retest_ok is not None else False
            ext = float(extension_atr) if extension_atr is not None else None
            extended = ext is not None and ext > max_ext
            # Structure / extension gates only — volume surge no longer required.
            if extended or (retest_ok is False):
                late = True
                details["late_pump_kind"] = "soft_cap_without_structure"
            else:
                details["late_pump_kind"] = "structured_pump_allowed"
                details["structured_pump"] = True
    if late:
        reasons.append("late_pump")
        details["change_24h_pct"] = change_24h_pct

    if float(spread_bps or 0) > float(cfg.max_spread_bps):
        reasons.append("wide_spread")
        details["spread_bps"] = spread_bps

    if cfg.require_btc_not_weak and btc_change_24h_pct is not None:
        if float(btc_change_24h_pct) <= float(cfg.btc_weak_change_pct):
            reasons.append("weak_btc")
            details["btc_change_24h_pct"] = btc_change_24h_pct

    if expected_net_usdt is not None and round_trip_cost_usdt is not None:
        if float(expected_net_usdt) < float(round_trip_cost_usdt):
            reasons.append("enp_lt_costs")
            details["expected_net_usdt"] = expected_net_usdt
            details["round_trip_cost_usdt"] = round_trip_cost_usdt

    if signal_score is not None and float(signal_score) < float(cfg.min_strong_signal_score):
        # Soft flag — ranking prefers 85+; hard trade gates remain elsewhere.
        details["below_strong_signal"] = True
        details["signal_score"] = signal_score

    return {
        "rejected": bool(reasons),
        "reasons": reasons,
        "details": details,
        "strong_signal_preferred": float(cfg.min_strong_signal_score),
        "filters": [
            "no_volume",
            "low_quote_volume",
            "late_pump",
            "wide_spread",
            "weak_btc",
            "enp_lt_costs",
        ],
    }
