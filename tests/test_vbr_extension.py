"""Anti tip-chase / high-reversal gates for VBR."""

from __future__ import annotations

from futures_ai_bot.analysis.vbr_extension import (
    extension_from_level,
    near_range_extreme,
    rsi_exhaustion,
)


def test_extension_blocks_buy_past_hh() -> None:
    g = extension_from_level(
        side="BUY", mark=100.5, level_px=100.0, max_extension_pct=0.25
    )
    assert g.ok is False
    assert g.reason == "chase_past_hh"


def test_extension_allows_near_hh() -> None:
    g = extension_from_level(
        side="BUY", mark=100.2, level_px=100.0, max_extension_pct=0.25
    )
    assert g.ok is True


def test_extension_blocks_sell_past_ll() -> None:
    g = extension_from_level(
        side="SELL", mark=99.5, level_px=100.0, max_extension_pct=0.25
    )
    assert g.ok is False
    assert g.reason == "chase_past_ll"


def test_buy_blocked_at_range_high() -> None:
    rows = []
    for i in range(25):
        # grind up into highs
        px = 100 + i * 0.2
        rows.append(
            {
                "open": px,
                "high": px + 0.15,
                "low": px - 0.05,
                "close": px + 0.1,
                "volume": 10,
            }
        )
    # forming bar
    rows.append({"open": 105, "high": 105.2, "low": 104.9, "close": 105.1, "volume": 10})
    g = near_range_extreme(rows, side="BUY", lookback=20, top_pct=15.0)
    assert g.ok is False
    assert g.reason == "buy_at_range_high"


def test_rsi_hot_blocks_buy() -> None:
    # Strong uptrend closes → high RSI
    rows = []
    px = 100.0
    for i in range(40):
        o = px
        c = px + 1.0
        rows.append({"open": o, "high": c + 0.1, "low": o - 0.05, "close": c, "volume": 5})
        px = c
    rows.append({"open": px, "high": px + 1, "low": px, "close": px + 0.9, "volume": 5})
    g = rsi_exhaustion(rows, side="BUY", length=14, hot=70.0)
    assert g.ok is False
    assert g.reason == "rsi_hot_at_high"
