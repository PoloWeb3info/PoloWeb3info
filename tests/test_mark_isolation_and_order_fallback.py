"""Permanent live invariants: mark isolation + buy→order fallback."""

from __future__ import annotations

from spot_ta_bot.modules.execution.engine import ExecutionEngine, OpenPosition, PendingOrder
from spot_ta_bot.modules.trade_placement.order_placement import OrderPlacementConfig, plan_order_placement


def test_mark_without_symbol_does_not_contaminate_multi_pair_book() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.position = OpenPosition(
        symbol="JUP/USDT", qty=10.0, entry_px=0.2, stop_px=0.198, take_px=0.203, opened_at=0.0, size_usdt=2.0
    )
    exe.portfolio.position = OpenPosition(
        symbol="APT/USDT", qty=5.0, entry_px=0.37, stop_px=0.366, take_px=0.375, opened_at=0.0, size_usdt=1.85
    )
    exe.mark(0.21, symbol="JUP/USDT")
    exe.mark(0.37, symbol="APT/USDT")
    # ETH cycle price must NOT rewrite JUP/APT marks.
    exe.mark(1439.0)
    assert abs(exe.portfolio.mark_prices["JUPUSDT"] - 0.21) < 1e-12
    assert abs(exe.portfolio.mark_prices["APTUSDT"] - 0.37) < 1e-12
    assert abs(exe.portfolio.mark_px - 1439.0) < 1e-12


def test_order_plan_allows_spread_within_max_spread_bps(monkeypatch) -> None:
    monkeypatch.setenv("MAX_SPREAD_BPS", "40")
    monkeypatch.setenv("STRATEGY_SLIPPAGE_LIMIT_BPS", "40")
    plan = plan_order_placement(
        entry_price=0.01,
        quantity=1000.0,
        position_size_usdt=10.0,
        order_book={"best_bid": 0.00998, "best_ask": 0.01002, "spread_bps": 22.5, "depth_quote": 5000.0},
        cfg=OrderPlacementConfig(),
        allow_trade=True,
    )
    assert plan.ok is True
    assert plan.style in {"post_only_limit", "limit", "marketable_limit"}


def test_process_pending_entries_does_not_retarget_marks(monkeypatch) -> None:
    monkeypatch.setattr(
        "spot_ta_bot.modules.execution.engine.security_state",
        lambda: type("S", (), {"live_orders_allowed": True, "reason": "authorized"})(),
    )
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
    exe.portfolio.position = OpenPosition(
        symbol="JUP/USDT", qty=10.0, entry_px=0.2, stop_px=0.198, take_px=0.203, opened_at=0.0, size_usdt=2.0
    )
    exe.mark(0.21, symbol="JUP/USDT")
    exe.portfolio.pending_orders = [
        PendingOrder(
            order_id="1",
            symbol="APT/USDT",
            side="buy",
            order_type="entry",
            qty=1.0,
            price=0.37,
            status="open",
            created_at=0.0,
            meta={"live": True, "exchange_order_id": 1, "entry_timeout_sec": 600, "filled_qty": 0.0},
        )
    ]

    class _Api:
        def query_order(self, *a, **k):  # noqa: ANN002, ANN003
            return {"ok": True, "order": {"status": "NEW", "executedQty": "0"}}

    exe._live_client = _Api()
    exe.process_pending_entries(1439.0, now=10.0)
    assert abs(exe.portfolio.mark_prices["JUPUSDT"] - 0.21) < 1e-12
