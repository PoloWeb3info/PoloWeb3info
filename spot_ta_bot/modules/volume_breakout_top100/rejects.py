"""Entry reject filters for Volume Breakout + Retest (Phase 2)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.volume_breakout_top100.config import load_vbr_config


def evaluate_entry_rejects(
    *,
    volume_ratio: float,
    change_24h_pct: float,
    spread_bps: float,
    btc_change_24h_pct: float | None = None,
    expected_net_usdt: float | None = None,
    round_trip_cost_usdt: float | None = None,
    signal_score: float | None = None,
) -> dict[str, Any]:
    """Return reject reasons. Empty reasons => not rejected by these filters."""
    cfg = load_vbr_config()
    reasons: list[str] = []
    details: dict[str, Any] = {}

    if float(volume_ratio or 0) < float(cfg.min_volume_ratio):
        reasons.append("no_volume")
        details["volume_ratio"] = volume_ratio

    if float(change_24h_pct or 0) > float(cfg.max_entry_change_24h_pct):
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
            "late_pump",
            "wide_spread",
            "weak_btc",
            "enp_lt_costs",
        ],
    }
