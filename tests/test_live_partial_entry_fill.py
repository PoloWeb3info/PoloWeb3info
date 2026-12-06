"""Live pending entries must apply PARTIALLY_FILLED deltas and keep polling."""

from __future__ import annotations

from spot_ta_bot.modules.execution.engine import ExecutionEngine, PendingOrder
from spot_ta_bot.modules.multi_pair import select_cycle_symbol


class _FakeApi:
    def __init__(self, statuses: list[dict]) -> None:
        self._statuses = list(statuses)
        self.canceled = False

    def query_order(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raw = self._statuses.pop(0) if self._statuses else {"status": "NEW", "executedQty": "0"}
        return {"ok": True, "order": raw}

    def cancel_order(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.canceled = True
        return {"ok": True}


def test_live_partial_then_full_entry_fill(monkeypatch) -> None:
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "true")
    monkeypatch.setenv("PRD2_ALLOW_LIVE_UNLOCK", "true")
    from spot_ta_bot.security import security_state

    # Force live gate open for this unit test.
    st = security_state()
    object.__setattr__(st, "live_orders_allowed", True) if False else None
    monkeypatch.setattr(
        "spot_ta_bot.modules.execution.engine.security_state",
        lambda: type("S", (), {"live_orders_allowed": True, "reason": "authorized"})(),
    )

    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
    api = _FakeApi(
        [
            {
                "status": "PARTIALLY_FILLED",
                "executedQty": "100",
                "cummulativeQuoteQty": "1.0",
                "price": "0.01",
            },
            {
                "status": "FILLED",
                "executedQty": "250",
                "cummulativeQuoteQty": "2.5",
                "price": "0.01",
            },
        ]
    )
    exe._live_client = api
    order = PendingOrder(
        order_id="1",
        symbol="VET/USDT",
        side="buy",
        order_type="entry",
        qty=250.0,
        price=0.01,
        status="open",
        created_at=0.0,
        meta={
            "live": True,
            "exchange_order_id": 1,
            "client_order_id": "c1",
            "entry_timeout_sec": 600.0,
            "filled_qty": 0.0,
            "style": "post_only_limit",
        },
    )
    exe.portfolio.pending_orders = [order]

    t1 = exe.process_pending_entries(0.01, now=10.0)
    assert len(t1["filled"]) == 1
    assert abs(float(t1["filled"][0]["qty"]) - 100.0) < 1e-9
    pos = exe.portfolio.position_for("VET/USDT")
    assert pos is not None and abs(pos.qty - 100.0) < 1e-9
    assert order.status == "partial"
    assert t1["open_entries"] == 1

    t2 = exe.process_pending_entries(0.01, now=20.0)
    assert len(t2["filled"]) == 1
    assert abs(float(t2["filled"][0]["qty"]) - 150.0) < 1e-9
    pos2 = exe.portfolio.position_for("VET/USDT")
    assert pos2 is not None and abs(pos2.qty - 250.0) < 1e-9
    assert order.status == "filled"
    assert t2["open_entries"] == 0


def test_select_cycle_prefers_pending_entry_symbol() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[
            {"symbol": "ETHUSDT", "signal_score": 90, "quote_volume_24h": 1e9},
            {"symbol": "VETUSDT", "signal_score": 70, "quote_volume_24h": 1e6},
        ],
        open_position_symbol=None,
        pending_entry_symbols=["VET/USDT"],
        cycle_index=0,
    )
    assert out["active_symbol"] == "VET/USDT"
    assert out["reason"] == "pending_entry_management"
