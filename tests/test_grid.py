"""Unit tests for grid math."""

from __future__ import annotations

import pytest

from binance_spot_grid.grid import (
    build_levels,
    compute_grid_prices,
    grid_spacing,
    initial_orders,
    nearest_level_index,
    paired_order_after_fill,
)


def test_arithmetic_prices_inclusive():
    prices = compute_grid_prices(90_000, 110_000, 11, geometric=False)
    assert len(prices) == 11
    assert prices[0] == 90_000
    assert prices[-1] == 110_000
    assert prices[5] == pytest.approx(100_000)


def test_arithmetic_equal_spacing():
    prices = compute_grid_prices(100.0, 200.0, 5)
    gaps = [prices[i + 1] - prices[i] for i in range(len(prices) - 1)]
    assert all(g == pytest.approx(25.0) for g in gaps)


def test_geometric_prices():
    prices = compute_grid_prices(100.0, 160.0, 4, geometric=True)
    assert prices[0] == 100.0
    assert prices[-1] == 160.0
    # ratios roughly equal
    ratios = [prices[i + 1] / prices[i] for i in range(len(prices) - 1)]
    assert ratios[0] == pytest.approx(ratios[1], rel=1e-6)
    assert ratios[1] == pytest.approx(ratios[2], rel=1e-6)


def test_levels_reject_bad_inputs():
    with pytest.raises(ValueError):
        compute_grid_prices(100, 90, 5)
    with pytest.raises(ValueError):
        compute_grid_prices(100, 200, 1)
    with pytest.raises(ValueError):
        compute_grid_prices(-1, 200, 5)


def test_nearest_level():
    levels = build_levels(90_000, 110_000, 11)
    assert nearest_level_index(100_000, levels) == 5
    assert nearest_level_index(90_100, levels) == 0


def test_initial_orders_skip_mid():
    levels = build_levels(90_000, 110_000, 11)
    orders = initial_orders(100_000, levels, 0.001)
    assert len(orders) == 10  # skipped mid
    mids = [o for o in orders if o["level_index"] == 5]
    assert mids == []
    buys = [o for o in orders if o["side"] == "buy"]
    sells = [o for o in orders if o["side"] == "sell"]
    assert all(o["price"] < 100_000 for o in buys)
    assert all(o["price"] > 100_000 for o in sells)


def test_paired_after_buy_and_sell():
    levels = build_levels(90_000, 110_000, 11)
    sell = paired_order_after_fill("buy", 4, levels, 0.001)
    assert sell is not None
    assert sell["side"] == "sell"
    assert sell["level_index"] == 5

    buy = paired_order_after_fill("sell", 5, levels, 0.001)
    assert buy is not None
    assert buy["side"] == "buy"
    assert buy["level_index"] == 4


def test_paired_at_edges_returns_none():
    levels = build_levels(90_000, 110_000, 11)
    assert paired_order_after_fill("buy", 10, levels, 0.001) is None
    assert paired_order_after_fill("sell", 0, levels, 0.001) is None


def test_grid_spacing():
    levels = build_levels(100.0, 200.0, 5)
    assert grid_spacing(levels) == pytest.approx(25.0)
