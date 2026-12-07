"""BOS + CHoCH + Regression triple alignment (same direction)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.analysis.regression import RegressionTrend
from futures_ai_bot.structure.types import MTFStructureSummary, StructureEvent

Bias = Literal["bullish", "bearish"]


@dataclass(frozen=True)
class TripleAlign:
    ok: bool
    bias: Bias | None
    bos_direction: str | None
    choch_direction: str | None
    regression_bias: str | None
    bos_tf: str | None = None
    choch_tf: str | None = None
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _latest_event(
    mtf: MTFStructureSummary, event_type: str
) -> tuple[StructureEvent | None, str | None]:
    """Prefer confirmation TF event, else direction TF (most recent by open_time)."""
    cands: list[tuple[StructureEvent, str]] = []
    for ev in mtf.confirmation.events:
        if ev.event_type == event_type:
            cands.append((ev, mtf.confirmation_timeframe))
    for ev in mtf.direction.events:
        if ev.event_type == event_type:
            cands.append((ev, mtf.direction_timeframe))
    if not cands:
        return None, None
    cands.sort(key=lambda x: int(x[0].open_time))
    ev, tf = cands[-1]
    return ev, tf


def align_bos_choch_regression(
    mtf: MTFStructureSummary,
    regression: RegressionTrend | None,
) -> TripleAlign:
    """Require recent BOS, recent CHoCH, and regression bias all same direction.

    Also expects MTF 15m/30m already agreed (caller still enforces that gate).
    """
    bos_ev, bos_tf = _latest_event(mtf, "BOS")
    choch_ev, choch_tf = _latest_event(mtf, "CHoCH")
    rejects: list[str] = []
    notes: list[str] = []

    if bos_ev is None:
        rejects.append("missing_bos")
    if choch_ev is None:
        rejects.append("missing_choch")
    if regression is None:
        rejects.append("missing_regression")
    elif regression.channel_signal is None and regression.bias not in {"bullish", "bearish"}:
        rejects.append("regression_neutral")
        if "no_recent_channel_hit" in (regression.notes or ()):
            rejects.append("regression_no_channel_hit")
        notes.extend(list(regression.notes))
    elif regression.bias not in {"bullish", "bearish"}:
        rejects.append("regression_neutral")
        notes.extend(list(regression.notes))

    if rejects:
        return TripleAlign(
            ok=False,
            bias=None,
            bos_direction=bos_ev.direction if bos_ev else None,
            choch_direction=choch_ev.direction if choch_ev else None,
            regression_bias=regression.bias if regression else None,
            bos_tf=bos_tf,
            choch_tf=choch_tf,
            rejects=tuple(rejects),
            notes=tuple(notes),
        )

    assert bos_ev is not None and choch_ev is not None and regression is not None
    dirs = {bos_ev.direction, choch_ev.direction, regression.bias}
    if len(dirs) != 1 or bos_ev.direction not in {"bullish", "bearish"}:
        return TripleAlign(
            ok=False,
            bias=None,
            bos_direction=bos_ev.direction,
            choch_direction=choch_ev.direction,
            regression_bias=regression.bias,
            bos_tf=bos_tf,
            choch_tf=choch_tf,
            rejects=("triple_not_aligned",),
            notes=(
                f"bos={bos_ev.direction}",
                f"choch={choch_ev.direction}",
                f"reg={regression.bias}",
            ),
        )

    bias: Bias = bos_ev.direction  # type: ignore[assignment]
    # Prefer MTF bias agreement when present
    if mtf.bias in {"bullish", "bearish"} and mtf.bias != bias:
        return TripleAlign(
            ok=False,
            bias=None,
            bos_direction=bos_ev.direction,
            choch_direction=choch_ev.direction,
            regression_bias=regression.bias,
            bos_tf=bos_tf,
            choch_tf=choch_tf,
            rejects=("triple_vs_mtf_mismatch",),
            notes=(f"mtf_bias={mtf.bias}", f"triple={bias}"),
        )

    hit = regression.channel_hit or "slope"
    side = regression.channel_signal or ("BUY" if bias == "bullish" else "SELL")
    counts = regression.signal_counts or {}
    return TripleAlign(
        ok=True,
        bias=bias,
        bos_direction=bos_ev.direction,
        choch_direction=choch_ev.direction,
        regression_bias=regression.bias,
        bos_tf=bos_tf,
        choch_tf=choch_tf,
        rejects=(),
        notes=(
            f"bos@{bos_tf}",
            f"choch@{choch_tf}",
            f"reg_hit={hit}",
            f"reg_signal={side}",
            f"reg_buy={counts.get('buy', 0)}",
            f"reg_sell={counts.get('sell', 0)}",
            f"pearson={regression.pearson_r:.3f}",
        ),
    )
