"""BOS + CHoCH + Regression triple alignment (same direction)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.analysis.regression import RegressionTrend
from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.structure.types import MTFStructureSummary, StructureEvent, StructureSnapshot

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


def _ref_index(snap: StructureSnapshot) -> int:
    vals = [0]
    vals.extend(int(s.index) for s in snap.swings)
    vals.extend(int(e.index) for e in snap.events)
    return max(vals)


def _pick_event(
    mtf: MTFStructureSummary,
    event_type: str,
    *,
    max_age_bars: int,
    prefer_direction: str | None = None,
) -> tuple[StructureEvent | None, str | None]:
    """Prefer fresh confirmation-TF event; drop stale / opposite noise."""
    conf_ref = _ref_index(mtf.confirmation)
    dir_ref = _ref_index(mtf.direction)
    cands: list[tuple[StructureEvent, str, int]] = []
    for ev in mtf.confirmation.events:
        if ev.event_type != event_type:
            continue
        age = conf_ref - int(ev.index)
        if age > int(max_age_bars):
            continue
        cands.append((ev, mtf.confirmation_timeframe, int(ev.open_time)))
    for ev in mtf.direction.events:
        if ev.event_type != event_type:
            continue
        age = dir_ref - int(ev.index)
        if age > int(max_age_bars):
            continue
        cands.append((ev, mtf.direction_timeframe, int(ev.open_time)))
    if not cands:
        return None, None
    if prefer_direction in {"bullish", "bearish"}:
        matched = [c for c in cands if c[0].direction == prefer_direction]
        if matched:
            cands = matched
    # Confirmation TF first among equal times, then newest
    cands.sort(
        key=lambda x: (
            x[2],
            1 if x[1] == mtf.confirmation_timeframe else 0,
        )
    )
    ev, tf, _ = cands[-1]
    return ev, tf


def align_bos_choch_regression(
    mtf: MTFStructureSummary,
    regression: RegressionTrend | None,
    *,
    settings: FuturesSettings | None = None,
) -> TripleAlign:
    """Require recent BOS, recent CHoCH, and regression bias all same direction.

    Also expects 30m structure already clear (caller still enforces that gate).
    """
    settings = settings or load_settings()
    max_age = int(settings.structure_bos_max_age_bars)
    prefer = mtf.bias if mtf.bias in {"bullish", "bearish"} else None
    bos_ev, bos_tf = _pick_event(mtf, "BOS", max_age_bars=max_age, prefer_direction=prefer)
    choch_ev, choch_tf = _pick_event(mtf, "CHoCH", max_age_bars=max_age, prefer_direction=prefer)
    rejects: list[str] = []
    notes: list[str] = []

    if bos_ev is None:
        rejects.append("missing_bos")
        notes.append("bos_stale_or_missing")
    if choch_ev is None:
        rejects.append("missing_choch")
        notes.append("choch_stale_or_missing")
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
