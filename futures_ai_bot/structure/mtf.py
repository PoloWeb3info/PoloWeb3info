"""Multi-timeframe structure summary (default: 4h direction + 1h confirmation)."""

from __future__ import annotations

from typing import Any

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.structure.engine import analyze_structure
from futures_ai_bot.structure.types import BreakMode, MTFStructureSummary, StructureCharacter


def summarize_mtf_structure(
    *,
    direction_candles: list[dict[str, Any]] | list[Any],
    confirmation_candles: list[dict[str, Any]] | list[Any],
    settings: FuturesSettings | None = None,
    pivot_n: int | None = None,
    break_mode: BreakMode = "close",
    min_break_pct: float | None = None,
    direction_timeframe: str | None = None,
    confirmation_timeframe: str | None = None,
) -> MTFStructureSummary:
    settings = settings or load_settings()
    n = int(pivot_n if pivot_n is not None else settings.structure_pivot_n)
    mb = float(min_break_pct if min_break_pct is not None else settings.structure_min_break_pct)
    direction = analyze_structure(
        direction_candles, pivot_n=n, break_mode=break_mode, min_break_pct=mb
    )
    confirmation = analyze_structure(
        confirmation_candles, pivot_n=n, break_mode=break_mode, min_break_pct=mb
    )

    d = direction.character
    c = confirmation.character
    if d in {"bullish", "bearish"} and d == c:
        agreed = True
        bias: StructureCharacter = d
        reason = "mtf_structure_aligned"
    elif d in {"bullish", "bearish"} and c in {"bullish", "bearish"} and d != c:
        agreed = False
        bias = "chop"
        reason = "tf_not_aligned"
    elif d in {"bullish", "bearish"} and c in {"chop", "unknown"}:
        agreed = False
        bias = d
        reason = "confirmation_unclear"
    elif c in {"bullish", "bearish"} and d in {"chop", "unknown"}:
        agreed = False
        bias = c
        reason = "direction_unclear"
    else:
        agreed = False
        bias = "unknown"
        reason = "no_clear_structure"

    return MTFStructureSummary(
        direction=direction,
        confirmation=confirmation,
        agreed=agreed,
        bias=bias,
        reason=reason,
        direction_timeframe=direction_timeframe or settings.direction_timeframe,
        confirmation_timeframe=confirmation_timeframe or settings.confirmation_timeframe,
    )


def summarize_from_mtf_pack(
    pack: dict[str, Any],
    *,
    settings: FuturesSettings | None = None,
    pivot_n: int | None = None,
    break_mode: BreakMode = "close",
    min_break_pct: float | None = None,
) -> MTFStructureSummary:
    """Accept the dict returned by ``fetch_mtf_klines``."""
    return summarize_mtf_structure(
        direction_candles=list(pack.get("direction") or []),
        confirmation_candles=list(pack.get("confirmation") or []),
        settings=settings,
        pivot_n=pivot_n,
        break_mode=break_mode,
        min_break_pct=min_break_pct,
    )
