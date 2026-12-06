"""Permanent live invariants: signal → real exchange entry (no fake fills)."""

from __future__ import annotations

import time

from spot_ta_bot.modules.execution.engine import ExecutionEngine, PendingOrder
from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal


def _buy_signal(symbol: str = "WOO/USDT") -> TradeSignal:
    return TradeSignal(
        symbol=symbol,
        action="buy",
        confidence=0.7,
        allow_trade=True,
        confirmations=("ema", "rsi"),
        required_confirmations=2,
        reasons=("test",),
    )


def _risk(size: float = 15.0) -> RiskDecision:
    return RiskDecision(
        allow=True,
        reason="ok",
        equity_usdt=100.0,
        starting_capital_usdt=100.0,
        drawdown_pct=0.0,
        position_size_usdt=size,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
    )


def test_live_execute_refuses_fake_local_buy(monkeypatch) -> None:
    monkeypatch.setattr(
        "spot_ta_bot.modules.execution.engine.security_state",
        lambda: type("S", (), {"live_orders_allowed": True, "reason": "authorized"})(),
    )
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
    out = exe.execute(_buy_signal(), _risk(), price=0.01)
    assert out.get("executed") is False
    assert "live_buy_requires_exchange" in str(out.get("reason") or "")


def test_stale_maker_upgrades_to_marketable(monkeypatch) -> None:
    monkeypatch.setattr(
        "spot_ta_bot.modules.execution.engine.security_state",
        lambda: type("S", (), {"live_orders_allowed": True, "reason": "authorized"})(),
    )
    monkeypatch.setenv("LIVE_PREFER_MARKETABLE", "1")
    monkeypatch.setenv("ENTRY_STALE_MAKER_SEC", "10")

    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
    now = time.time()
    exe.portfolio.pending_orders = [
        PendingOrder(
            order_id="111",
            symbol="WOO/USDT",
            side="buy",
            order_type="entry",
            qty=1000.0,
            price=0.00865,
            status="open",
            created_at=now - 60,
            meta={
                "live": True,
                "post_only": True,
                "style": "post_only_limit",
                "exchange_order_id": 111,
                "client_order_id": "c111",
                "entry_timeout_sec": 600,
                "filled_qty": 0.0,
            },
        )
    ]

    calls: dict[str, list] = {"cancel": [], "new": [], "query": []}
    state = {"phase": "maker"}

    class _Api:
        def query_order(self, *a, **k):  # noqa: ANN002, ANN003
            calls["query"].append(k)
            if state["phase"] == "maker":
                return {"ok": True, "order": {"status": "NEW", "executedQty": "0", "price": "0.00865"}}
            # After marketable submit, immediate poll reports fill.
            px = float((calls["new"][-1] or {}).get("price") or 0.00872)
            qty = float((calls["new"][-1] or {}).get("quantity") or 1000)
            return {
                "ok": True,
                "order": {
                    "status": "FILLED",
                    "executedQty": str(qty),
                    "cummulativeQuoteQty": str(qty * px),
                    "price": str(px),
                },
            }

        def cancel_order(self, *a, **k):  # noqa: ANN002, ANN003
            calls["cancel"].append(k)
            return {"ok": True}

        def best_bid_ask(self, *a, **k):  # noqa: ANN002, ANN003
            return {"bidPrice": "0.00870", "askPrice": "0.00872"}

        def new_order(self, params, force=False):  # noqa: ANN001
            calls["new"].append(params)
            state["phase"] = "marketable"
            return {
                "ok": True,
                "order": {
                    "orderId": 222,
                    "status": "NEW",
                    "executedQty": "0",
                    "price": params.get("price"),
                },
            }

    exe._live_client = _Api()
    tick = exe.process_pending_entries(0.00872, now=now)
    assert calls["cancel"], "stale maker must be canceled"
    assert calls["new"], "marketable replacement must be submitted"
    assert calls["new"][0].get("type") == "LIMIT"
    assert "LIMIT_MAKER" not in str(calls["new"][0].get("type"))
    assert tick.get("filled") or exe.portfolio.position_for("WOO/USDT") is not None


def test_protective_stop_clamped_below_bid(monkeypatch) -> None:
    monkeypatch.setattr(
        "spot_ta_bot.modules.execution.engine.security_state",
        lambda: type("S", (), {"live_orders_allowed": True, "reason": "authorized"})(),
    )
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
    from spot_ta_bot.modules.execution.engine import OpenPosition

    exe.portfolio.position = OpenPosition(
        symbol="WOO/USDT",
        qty=1000.0,
        entry_px=0.00876,
        stop_px=0.00875,  # already through / too tight vs market
        take_px=0.0089,
        opened_at=time.time(),
        size_usdt=8.76,
    )

    class _Api:
        def best_bid_ask(self, *a, **k):  # noqa: ANN002, ANN003
            return {"bidPrice": "0.00870", "askPrice": "0.00872"}

        def open_orders(self, *a, **k):  # noqa: ANN002, ANN003
            return {"ok": True, "orders": []}

        def place_protective_oco(self, params, force=False):  # noqa: ANN001
            return {"ok": False, "reason": "skip_for_test"}

        def new_order(self, params, force=False):  # noqa: ANN001
            return {"ok": True, "order": {"orderId": 1, **params}}

        def supported_protective_orders(self, *a, **k):  # noqa: ANN002, ANN003
            return {"oco": False, "stop_loss_limit": True, "limit_maker": True}

    exe._live_client = _Api()
    out = exe.place_protective_exits(symbol="WOO/USDT", stop_px=0.00875, take_px=0.0089, qty=1000.0)
    pos = exe.portfolio.position_for("WOO/USDT")
    assert pos is not None
    # Stop must sit under current bid * 0.992 and under entry*0.99
    assert pos.stop_px < 0.00870
    assert pos.stop_px <= 0.00876 * 0.99 + 1e-12
    assert out.get("reason") != "invalid_protective_levels"
