"""TP must be rr × risk from actual fill, not a stale pre-entry mark."""

from __future__ import annotations

from futures_ai_bot.execution.live import _tp_from_fill_and_sl


def test_sell_tp_is_1_5r_from_fill() -> None:
    # KAITO-like: fill slipped vs precompute mark
    fill = 0.1214
    sl = 0.1237
    tp = _tp_from_fill_and_sl(side="SELL", fill=fill, sl=sl, rr=1.5)
    assert tp is not None
    risk = sl - fill
    assert abs((fill - tp) - 1.5 * risk) < 1e-12
    # Dollar reward > dollar risk at same qty
    assert (fill - tp) > risk


def test_buy_tp_is_1_5r_from_fill() -> None:
    fill = 100.0
    sl = 99.0
    tp = _tp_from_fill_and_sl(side="BUY", fill=fill, sl=sl, rr=1.5)
    assert tp == 101.5


def test_invalid_sl_side_returns_none() -> None:
    assert _tp_from_fill_and_sl(side="SELL", fill=0.12, sl=0.11, rr=1.5) is None
    assert _tp_from_fill_and_sl(side="BUY", fill=0.12, sl=0.13, rr=1.5) is None
