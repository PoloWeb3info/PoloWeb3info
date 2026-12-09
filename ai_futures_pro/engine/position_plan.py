"""Scaled multi-entry / multi-TP with one effective risk boundary."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class ScaledPlan:
    side: str
    entries: list[dict]
    take_profits: list[dict]
    stop_loss: float
    risk_note: str

    def to_dict(self) -> dict:
        return asdict(self)


def build_scaled_plan(
    side: str,
    entry: float,
    atr: float,
    *,
    entry_weights: tuple[float, ...] = (0.40, 0.35, 0.25),
    tp_weights: tuple[float, ...] = (0.30, 0.30, 0.25, 0.15),
) -> ScaledPlan:
    side_u = side.upper()
    sign = 1 if side_u == "LONG" else -1
    atr = max(atr, entry * 0.001)
    # Entries: pullback ladder toward demand for LONG
    entries = []
    for i, w in enumerate(entry_weights):
        px = entry - sign * atr * 0.25 * i
        entries.append({"label": f"E{i+1}", "price": round(px, 6), "allocation_pct": w * 100})
    # SL at 1.2×ATR; TP1+ aimed at RR≥1.2 so risk.evaluate_plan can allow
    sl_mult = 1.2
    tps = []
    for i, w in enumerate(tp_weights):
        # TP1 ≈ 1.5×ATR (RR≈1.25), then step out
        px = entry + sign * atr * (1.5 + 0.75 * i)
        tps.append({"label": f"TP{i+1}", "price": round(px, 6), "close_pct": w * 100})
    sl = entry - sign * atr * sl_mult
    return ScaledPlan(
        side=side_u,
        entries=entries,
        take_profits=tps,
        stop_loss=round(sl, 6),
        risk_note="single_effective_risk_boundary_structure_atr",
    )
