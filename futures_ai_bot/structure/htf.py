"""Signal timeframes: 1h / 2h / 4h only (no LTF entry bias)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.structure.engine import analyze_structure
from futures_ai_bot.structure.types import BreakMode, StructureCharacter, StructureSnapshot

Bias = Literal["bullish", "bearish", "neutral", "chop", "unknown"]


@dataclass(frozen=True)
class HTFBias:
    ok: bool
    bias: Bias
    reason: str
    tf_1h: StructureCharacter
    tf_2h: StructureCharacter
    tf_4h: StructureCharacter
    snap_1h: StructureSnapshot | None = None
    snap_2h: StructureSnapshot | None = None
    snap_4h: StructureSnapshot | None = None
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # snapshots are heavy / nested dataclasses — expose light characters only in JSON
        d.pop("snap_1h", None)
        d.pop("snap_2h", None)
        d.pop("snap_4h", None)
        return d


def summarize_htf_structure(
    *,
    candles_1h: list[dict[str, Any]] | list[Any],
    candles_2h: list[dict[str, Any]] | list[Any] | None = None,
    candles_4h: list[dict[str, Any]] | list[Any],
    settings: FuturesSettings | None = None,
    break_mode: BreakMode = "close",
) -> HTFBias:
    """Require 1h + 2h + 4h structure to agree before an AI entry signal."""
    settings = settings or load_settings()
    n = int(settings.structure_pivot_n)
    mb = float(settings.structure_min_break_pct)
    rows_2h = list(candles_2h or candles_1h)
    s1 = analyze_structure(candles_1h, pivot_n=n, break_mode=break_mode, min_break_pct=mb)
    s2 = analyze_structure(rows_2h, pivot_n=n, break_mode=break_mode, min_break_pct=mb)
    s4 = analyze_structure(candles_4h, pivot_n=max(2, n - 1), break_mode=break_mode, min_break_pct=mb)
    c1, c2, c4 = s1.character, s2.character, s4.character
    notes = (f"1h={c1}", f"2h={c2}", f"4h={c4}")
    clear = {c for c in (c1, c2, c4) if c in {"bullish", "bearish"}}

    if len(clear) == 0:
        return HTFBias(
            ok=False,
            bias="unknown",
            reason="htf_unclear",
            tf_1h=c1,
            tf_2h=c2,
            tf_4h=c4,
            snap_1h=s1,
            snap_2h=s2,
            snap_4h=s4,
            rejects=("htf_unclear",),
            notes=notes,
        )
    if len(clear) > 1:
        return HTFBias(
            ok=False,
            bias="chop",
            reason="htf_1h_2h_4h_conflict",
            tf_1h=c1,
            tf_2h=c2,
            tf_4h=c4,
            snap_1h=s1,
            snap_2h=s2,
            snap_4h=s4,
            rejects=("htf_conflict",),
            notes=notes,
        )

    bias = next(iter(clear))
    # All three signal TFs must be clear and same bias — no LTF, no partial
    if not (
        c1 in {"bullish", "bearish"}
        and c2 in {"bullish", "bearish"}
        and c4 in {"bullish", "bearish"}
    ):
        return HTFBias(
            ok=False,
            bias="unknown",
            reason="htf_unclear",
            tf_1h=c1,
            tf_2h=c2,
            tf_4h=c4,
            snap_1h=s1,
            snap_2h=s2,
            snap_4h=s4,
            rejects=("htf_unclear", "need_1h_2h_4h"),
            notes=notes + ("need_all_three_clear",),
        )
    return HTFBias(
        ok=True,
        bias=bias,  # type: ignore[arg-type]
        reason="htf_1h_2h_4h_aligned",
        tf_1h=c1,
        tf_2h=c2,
        tf_4h=c4,
        snap_1h=s1,
        snap_2h=s2,
        snap_4h=s4,
        notes=notes,
    )
