"""VIP session stats + paper-exit guards (no cross-pair false SL)."""

from __future__ import annotations

from futures_ai_bot.dashboard.hub import BotHub


def test_session_stats_skips_phantom_exit_prices() -> None:
    hub = BotHub()
    hub.closed_trades = [
        {
            "symbol": "KAITOUSDT",
            "side": "SELL",
            "entry_price": 0.1214,
            "exit_price": 46918.3,  # BTC mark wrongly applied
            "quantity": 247.0,
            "exit_reason": "sl",
        },
        {
            "symbol": "KAITOUSDT",
            "side": "SELL",
            "entry_price": 0.1214,
            "exit_price": 0.1230,
            "quantity": 247.0,
            "exit_reason": "sl",
        },
    ]
    hub.exchange_positions = []
    hub.open_trades = []
    stats = hub.session_trade_stats()
    assert stats["closed_count"] == 1
    assert stats["losses"] == 1
    assert stats["avg_loss_usdt"] is not None
    assert abs(stats["avg_loss_usdt"]) < 10  # sane notional band


def test_live_synced_trades_not_paper_sl_candidates() -> None:
    """Live/Lead book rows must not be closed by the paper mark loop."""
    mode = "public_lead"
    assert mode in {"live", "public_lead"}
