"""Signal freshness: place instantly; reject signals older than 60s."""

from __future__ import annotations

from spot_ta_bot.modules.trade_placement.order_placement import OrderPlacementConfig, plan_order_placement
from spot_ta_bot.modules.trade_placement.signal_freshness import (
    evaluate_signal_freshness,
    reset_signal_freshness_for_tests,
)


def setup_function() -> None:
    reset_signal_freshness_for_tests()


def test_fresh_signal_allows_place() -> None:
    out = evaluate_signal_freshness(
        symbol="BTC/USDT",
        strategy_id="strategy_c_volume_breakout_retest",
        candle_close_ts=1_700_000_000,
        is_active_buy=True,
        now=1_700_000_010.0,
        max_age_sec=60.0,
    )
    assert out["allow_place"] is True
    assert out["fresh"] is True
    assert out["age_sec"] == 0.0


def test_signal_older_than_60s_blocks_place() -> None:
    first = evaluate_signal_freshness(
        symbol="ETH/USDT",
        strategy_id="strategy_c_volume_breakout_retest",
        candle_close_ts=1_700_000_000,
        is_active_buy=True,
        now=1_700_000_000.0,
        max_age_sec=60.0,
    )
    assert first["allow_place"] is True

    aged = evaluate_signal_freshness(
        symbol="ETH/USDT",
        strategy_id="strategy_c_volume_breakout_retest",
        candle_close_ts=1_700_000_000,
        is_active_buy=True,
        now=1_700_000_000.0 + 61.0,
        max_age_sec=60.0,
    )
    assert aged["allow_place"] is False
    assert aged["fresh"] is False
    assert "signal_too_old" in str(aged["reason"])
    assert aged["age_sec"] >= 61.0


def test_inactive_clears_episode() -> None:
    evaluate_signal_freshness(
        symbol="SOL/USDT",
        strategy_id="strategy_c",
        candle_close_ts=42,
        is_active_buy=True,
        now=100.0,
        max_age_sec=60.0,
    )
    cleared = evaluate_signal_freshness(
        symbol="SOL/USDT",
        strategy_id="strategy_c",
        candle_close_ts=42,
        is_active_buy=False,
        now=130.0,
        max_age_sec=60.0,
    )
    assert cleared["reason"] == "no_active_buy"
    # New episode after clear starts fresh
    again = evaluate_signal_freshness(
        symbol="SOL/USDT",
        strategy_id="strategy_c",
        candle_close_ts=42,
        is_active_buy=True,
        now=200.0,
        max_age_sec=60.0,
    )
    assert again["allow_place"] is True
    assert again["age_sec"] == 0.0


def test_instant_entry_prefers_marketable(monkeypatch) -> None:
    monkeypatch.setenv("INSTANT_SIGNAL_ENTRY", "1")
    monkeypatch.delenv("ENTRY_TIMEOUT_SEC", raising=False)
    plan = plan_order_placement(
        entry_price=100.0,
        quantity=1.0,
        position_size_usdt=100.0,
        order_book={"best_bid": 99.9, "best_ask": 100.1, "spread_bps": 20.0, "depth_quote": 5000},
        cfg=OrderPlacementConfig(),
        allow_trade=True,
    )
    assert plan.ok is True
    assert plan.style == "marketable_limit"
    assert plan.post_only is False
    assert "instant_signal_entry_marketable" in plan.reasons
    assert plan.entry_timeout_sec <= 60.0
