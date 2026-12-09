"""Step 6.5 — Trade Execution Safety preflight + confirmation gate."""

from ai_futures_pro.execution.safety import (
    SAFETY_CHECKS,
    TradeExecutionSafety,
    round_down_to_step,
)
from ai_futures_pro.execution.engine import ExecutionEngine
from ai_futures_pro.engine.paper_broker import PaperBroker


def _base_kwargs(**over):
    kw = dict(
        symbol="BTCUSDT",
        side="LONG",
        price=100.0,
        qty=0.1,
        notional=10.0,
        mark_price=100.0,
        available_margin=50.0,
        required_margin=2.0,
        position_mode="ONE_WAY",
        leverage=5.0,
        max_leverage=20.0,
        filters={
            "tick_size": 0.01,
            "step_size": 0.001,
            "min_qty": 0.001,
            "min_notional": 5.0,
            "source": "test",
        },
        existing_positions=[],
        existing_orders=[],
    )
    kw.update(over)
    return kw


def test_all_nine_checks_listed():
    assert SAFETY_CHECKS == (
        "available_margin",
        "position_mode",
        "leverage",
        "tick_size",
        "lot_size",
        "minimum_notional",
        "slippage",
        "existing_position",
        "existing_orders",
    )


def test_preflight_passes_clean_order():
    eng = TradeExecutionSafety()
    out = eng.preflight(**_base_kwargs())
    assert out["ok"] is True
    assert out["failed"] == []
    assert out["confirmation_required"] is True
    assert all(out["checks"][c]["ok"] for c in SAFETY_CHECKS)


def test_insufficient_margin_blocks():
    eng = TradeExecutionSafety()
    out = eng.preflight(**_base_kwargs(available_margin=1.0, required_margin=5.0))
    assert out["ok"] is False
    assert "available_margin" in out["failed"]


def test_slippage_exceeded_blocks():
    eng = TradeExecutionSafety(max_slippage_pct=0.1)
    out = eng.preflight(**_base_kwargs(price=101.0, mark_price=100.0))
    assert out["ok"] is False
    assert "slippage" in out["failed"]


def test_min_notional_blocks():
    eng = TradeExecutionSafety()
    out = eng.preflight(
        **_base_kwargs(price=100.0, qty=0.01, notional=1.0)  # $1 < $5
    )
    assert out["ok"] is False
    assert "minimum_notional" in out["failed"]


def test_existing_open_orders_block():
    eng = TradeExecutionSafety(block_if_open_orders=True)
    out = eng.preflight(
        **_base_kwargs(
            existing_orders=[
                {"symbol": "BTCUSDT", "status": "NEW", "order_id": "x1"}
            ]
        )
    )
    assert out["ok"] is False
    assert "existing_orders" in out["failed"]


def test_opposite_position_blocks():
    eng = TradeExecutionSafety(block_opposite_position=True)
    out = eng.preflight(
        **_base_kwargs(
            existing_positions=[
                {"symbol": "BTCUSDT", "side": "SHORT", "status": "open"}
            ]
        )
    )
    assert out["ok"] is False
    assert "existing_position" in out["failed"]


def test_no_success_without_confirmation():
    eng = TradeExecutionSafety()
    pre = eng.preflight(**_base_kwargs())
    ack = eng.acknowledge(preflight=pre, exchange_response=None)
    assert ack["ok"] is False
    assert ack["confirmed"] is False
    assert ack["assumed_success"] is False
    assert ack["error"] == "awaiting_exchange_confirmation"

    ack2 = eng.acknowledge(
        preflight=pre,
        exchange_response={"confirmed": False, "status": "PENDING"},
    )
    assert ack2["ok"] is False
    assert ack2["assumed_success"] is False

    ack3 = eng.acknowledge(
        preflight=pre,
        exchange_response={"confirmed": True, "order_id": "abc", "status": "FILLED"},
    )
    assert ack3["ok"] is True
    assert ack3["confirmed"] is True
    assert ack3["assumed_success"] is False
    assert ack3["order_id"] == "abc"


def test_execution_engine_requires_confirmation():
    broker = PaperBroker(capital=300.0, paper_mode=True, leverage=5.0)
    engine = ExecutionEngine(broker, live_armed=False)
    result = engine.place(
        symbol="ETHUSDT",
        side="LONG",
        entry=100.0,
        stop=98.0,
        tps=[{"label": "TP1", "price": 102.0}],
        notional=20.0,
        qty=0.2,
        mark_price=100.0,
        leverage=5.0,
    )
    assert result["ok"] is True
    assert result["confirmed"] is True
    assert result["assumed_success"] is False
    assert result["safety"]["ok"] is True
    assert result["order_id"]


def test_execution_engine_blocks_on_safety():
    broker = PaperBroker(capital=300.0, paper_mode=True, leverage=5.0)
    # Plant a working order so preflight fails
    broker.open_orders.append(
        {"symbol": "ETHUSDT", "status": "NEW", "order_id": "pending-1"}
    )
    engine = ExecutionEngine(broker, live_armed=False)
    result = engine.place(
        symbol="ETHUSDT",
        side="LONG",
        entry=100.0,
        stop=98.0,
        tps=[],
        notional=20.0,
        qty=0.2,
        mark_price=100.0,
    )
    assert result["ok"] is False
    assert result["error"] == "execution_safety_blocked"
    assert result["confirmed"] is False
    assert result["assumed_success"] is False
    assert "existing_orders" in result["failed"]


def test_unconfirmed_paper_submit_not_success():
    broker = PaperBroker(capital=300.0, paper_mode=True)
    raw = broker.open_paper(
        symbol="BTCUSDT",
        side="LONG",
        entry=100.0,
        stop=98.0,
        tps=[],
        notional=20.0,
        confirm=False,
    )
    assert raw["ok"] is False
    assert raw["confirmation"]["confirmed"] is False
    eng = TradeExecutionSafety()
    pre = eng.preflight(**_base_kwargs())
    ack = eng.acknowledge(preflight=pre, exchange_response=raw["confirmation"])
    assert ack["ok"] is False
    assert ack["assumed_success"] is False


def test_round_down_to_step():
    assert round_down_to_step(1.239, 0.01) == 1.23
    assert abs(round_down_to_step(0.0019, 0.001) - 0.001) < 1e-12
