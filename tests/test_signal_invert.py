"""BUY analysis → SELL place (and reverse); SL%/TP% same."""

from __future__ import annotations

from futures_ai_bot.analysis.signal_invert import (
    fixed_sl_tp_for_side,
    flip_side,
    flip_signal_id_side,
    invert_place_side,
)


def test_flip_side() -> None:
    assert flip_side("BUY") == "SELL"
    assert flip_side("SELL") == "BUY"
    assert flip_side(None) is None


def test_flip_signal_id() -> None:
    assert (
        flip_signal_id_side("BUY:vbr_break:1:1m:2") == "SELL:vbr_break:1:1m:2"
    )
    assert (
        flip_signal_id_side("SELL:vbr_break:1:1m:2") == "BUY:vbr_break:1:1m:2"
    )


def test_invert_buy_to_sell_keeps_pct() -> None:
    inv = invert_place_side(
        raw_side="BUY",
        mark=100.0,
        stop_loss_pct=0.7,
        take_profit_pct=1.2,
        signal_id="BUY:vbr_break:9:1m:10",
    )
    assert inv["ok"] is True
    assert inv["raw_side"] == "BUY"
    assert inv["side"] == "SELL"
    assert inv["signal_id"] == "SELL:vbr_break:9:1m:10"
    # SELL SL above, TP below
    assert inv["sl"] == 100.7
    assert inv["tp"] == 98.8


def test_invert_sell_to_buy() -> None:
    inv = invert_place_side(
        raw_side="SELL",
        mark=100.0,
        stop_loss_pct=0.7,
        take_profit_pct=1.2,
        signal_id="SELL:vbr_break:1",
    )
    assert inv["side"] == "BUY"
    assert inv["sl"] == 99.3
    assert inv["tp"] == 101.2


def test_fixed_sl_tp_matches_invert() -> None:
    sl, tp = fixed_sl_tp_for_side(
        side="SELL", mark=50.0, stop_loss_pct=0.7, take_profit_pct=1.2
    )
    assert sl == 50.35
    assert tp == 49.4
