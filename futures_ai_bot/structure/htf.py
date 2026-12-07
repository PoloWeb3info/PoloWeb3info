"""Higher-timeframe (1h / 4h) structure bias for entry filters."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.structure.engine import analyze_structure
from futures_ai_bot.structure.types import BreakMode, StructureCharacter

Bias = Literal["bullish", "bearish", "neutral", "chop", "unknown"]


@dataclass(frozen=True)
class HTFBias:
    ok: bool
    bias: Bias
    reason: str
    tf_1h: StructureCharacter
    tf_4h: StructureCharacter
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def summarize_htf_structure(
    *,
    candles_1h: list[dict[str, Any]] | list[Any],
    candles_4h: list[dict[str, Any]] | list[Any],
    settings: FuturesSettings | None = None,
    break_mode: BreakMode = "close",
) -> HTFBias:
    """Analyze 1h + 4h. Agreeing HTF bias supports entries; clear conflict blocks."""
    settings = settings or load_settings()
    n = int(settings.structure_pivot_n)
    mb = float(settings.structure_min_break_pct)
    s1 = analyze_structure(candles_1h, pivot_n=n, break_mode=break_mode, min_break_pct=mb)
    s4 = analyze_structure(candles_4h, pivot_n=max(2, n - 1), break_mode=break_mode, min_break_pct=mb)
    c1, c4 = s1.character, s4.character
    notes = (f"1h={c1}", f"4h={c4}")

    if c1 in {"bullish", "bearish"} and c1 == c4:
        return HTFBias(ok=True, bias=c1, reason="htf_1h_4h_aligned", tf_1h=c1, tf_4h=c4, notes=notes)
    if c1 in {"bullish", "bearish"} and c4 in {"bullish", "bearish"} and c1 != c4:
        return HTFBias(
            ok=False,
            bias="chop",
            reason="htf_1h_4h_conflict",
            tf_1h=c1,
            tf_4h=c4,
            rejects=("htf_conflict",),
            notes=notes,
        )
    if c4 in {"bullish", "bearish"}:
        return HTFBias(
            ok=True,
            bias=c4,
            reason="htf_4h_bias",
            tf_1h=c1,
            tf_4h=c4,
            notes=notes + ("1h_unclear",),
        )
    if c1 in {"bullish", "bearish"}:
        return HTFBias(
            ok=True,
            bias=c1,
            reason="htf_1h_bias",
            tf_1h=c1,
            tf_4h=c4,
            notes=notes + ("4h_unclear",),
        )
    return HTFBias(
        ok=False,
        bias="unknown",
        reason="htf_unclear",
        tf_1h=c1,
        tf_4h=c4,
        rejects=("htf_unclear",),
        notes=notes,
    )
