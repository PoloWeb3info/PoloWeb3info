"""Scaled multi-entry / multi-TP with one effective risk boundary.

Supports Adaptive Entry Engine family-specific SL/TP ATR profiles.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class ScaledPlan:
    side: str
    entries: list[dict]
    take_profits: list[dict]
    stop_loss: float
    risk_note: str
    strategy_family: str | None = None
    sl_atr: float | None = None
    tp1_atr: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# Defaults mirror adaptive_entry.FAMILY_PROFILES
FAMILY_SL_TP: dict[str, dict[str, float]] = {
    "trend_pullback": {"sl_atr": 1.0, "tp1_atr": 2.0, "tp_step_atr": 1.0},
    "liquidity_reversal": {"sl_atr": 1.2, "tp1_atr": 2.5, "tp_step_atr": 1.0},
    "range_trading": {"sl_atr": 0.8, "tp1_atr": 1.5, "tp_step_atr": 0.75},
}


def build_scaled_plan(
    side: str,
    entry: float,
    atr: float,
    *,
    entry_weights: tuple[float, ...] = (0.40, 0.35, 0.25),
    tp_weights: tuple[float, ...] = (0.30, 0.30, 0.25, 0.15),
    strategy_family: str | None = None,
    sl_tp_profile: dict[str, Any] | None = None,
) -> ScaledPlan:
    side_u = side.upper()
    sign = 1 if side_u == "LONG" else -1
    atr = max(atr, entry * 0.001)
    # Entries: pullback ladder toward demand for LONG
    entries = []
    for i, w in enumerate(entry_weights):
        px = entry - sign * atr * 0.25 * i
        entries.append({"label": f"E{i+1}", "price": round(px, 6), "allocation_pct": w * 100})

    profile = dict(FAMILY_SL_TP.get(str(strategy_family or ""), {}) or {})
    if isinstance(sl_tp_profile, dict):
        profile.update(
            {
                k: float(sl_tp_profile[k])
                for k in ("sl_atr", "tp1_atr", "tp_step_atr")
                if sl_tp_profile.get(k) is not None
            }
        )
    sl_mult = float(profile.get("sl_atr") or 1.0)
    tp1 = float(profile.get("tp1_atr") or 2.0)
    tp_step = float(profile.get("tp_step_atr") or 1.0)

    tps = []
    for i, w in enumerate(tp_weights):
        px = entry + sign * atr * (tp1 + tp_step * i)
        tps.append({"label": f"TP{i+1}", "price": round(px, 6), "close_pct": w * 100})
    sl = entry - sign * atr * sl_mult
    fam = strategy_family or (sl_tp_profile or {}).get("family")
    return ScaledPlan(
        side=side_u,
        entries=entries,
        take_profits=tps,
        stop_loss=round(sl, 6),
        risk_note=(
            f"family_{fam}_sl_{sl_mult}atr_tp1_{tp1}atr"
            if fam
            else "single_effective_risk_boundary_rr_ge_2"
        ),
        strategy_family=str(fam) if fam else None,
        sl_atr=sl_mult,
        tp1_atr=tp1,
    )
