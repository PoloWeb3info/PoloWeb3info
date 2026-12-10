"""Step 6.6 — Position Recovery after restart / websocket disconnect."""

from pathlib import Path

from ai_futures_pro.execution.position_recovery import (
    RECOVERY_ACTIONS,
    PositionRecovery,
)
from ai_futures_pro.engine.paper_broker import PaperBroker
from ai_futures_pro.storage.db import SqliteStore


def test_recovery_actions_listed():
    assert "reload_open_positions" in RECOVERY_ACTIONS
    assert "temporary_new_trade_block" in RECOVERY_ACTIONS


def test_new_trades_blocked_until_recovery_ready():
    rec = PositionRecovery(block_new_trades_until_ready=True)
    assert rec.new_trades_allowed() is False
    assert rec.trade_block_status()["block_reason"] == "awaiting_initial_recovery"

    report = rec.recover(
        trigger="server_restart",
        exchange_positions=[],
        exchange_orders=[],
    )
    assert report["ready"] is True
    assert rec.new_trades_allowed() is True


def test_reload_positions_and_sync_orders():
    rec = PositionRecovery()
    applied = {"positions": None, "orders": None}

    def apply_p(rows):
        applied["positions"] = rows

    def apply_o(orders):
        applied["orders"] = orders

    report = rec.recover(
        trigger="server_restart",
        exchange_positions=[
            {
                "id": "p1",
                "symbol": "BTCUSDT",
                "side": "LONG",
                "qty": 0.5,
                "entry": 100.0,
                "stop": 98.0,
            }
        ],
        exchange_orders=[
            {
                "orderId": "o1",
                "clientOrderId": "c1",
                "symbol": "BTCUSDT",
                "type": "STOP_MARKET",
                "status": "NEW",
                "stopPrice": 98.0,
                "origQty": 0.5,
                "reduceOnly": True,
            },
            # duplicate
            {
                "order_id": "o1",
                "client_order_id": "c1",
                "symbol": "BTCUSDT",
                "type": "STOP_MARKET",
                "status": "NEW",
                "price": 98.0,
                "qty": 0.5,
                "reduce_only": True,
                "protective": True,
            },
        ],
        apply_positions=apply_p,
        apply_orders=apply_o,
    )
    assert report["reload_open_positions"]["count"] == 1
    assert applied["positions"][0]["symbol"] == "BTCUSDT"
    assert report["sync_existing_orders"]["duplicates_removed"] == 1
    assert report["missing_protective_orders"] == []
    assert report["ready"] is True


def test_missing_protective_blocks_new_trades_without_restore():
    rec = PositionRecovery(block_new_trades_until_ready=True)
    report = rec.recover(
        trigger="server_restart",
        exchange_positions=[
            {
                "id": "p2",
                "symbol": "ETHUSDT",
                "side": "LONG",
                "qty": 1.0,
                "entry": 2000.0,
                "stop": 1950.0,
            }
        ],
        exchange_orders=[],  # no protective
    )
    assert report["missing_protective_before_restore"]
    assert report["missing_protective_orders"]
    assert report["temporary_new_trade_block"]["blocked"] is True
    assert rec.new_trades_allowed() is False


def test_ensure_protective_unblocks():
    rec = PositionRecovery(block_new_trades_until_ready=True)
    restored = []

    def ensure(miss):
        order = {
            "order_id": "prot-1",
            "client_order_id": "prot-p2",
            "symbol": miss["symbol"],
            "type": "STOP_MARKET",
            "status": "NEW",
            "price": miss["expected_stop"],
            "qty": miss["qty"],
            "reduce_only": True,
            "protective": True,
        }
        restored.append(order)
        return {"ok": True, "order": order, "action": "restored_protective_order"}

    report = rec.recover(
        trigger="websocket_disconnect",
        exchange_positions=[
            {
                "id": "p2",
                "symbol": "ETHUSDT",
                "side": "LONG",
                "qty": 1.0,
                "entry": 2000.0,
                "stop": 1950.0,
            }
        ],
        exchange_orders=[],
        ensure_protective=ensure,
    )
    assert restored
    assert report["missing_protective_orders"] == []
    assert report["ready"] is True
    assert rec.new_trades_allowed() is True


def test_duplicate_client_order_id_rejected():
    rec = PositionRecovery()
    assert rec.register_client_order_id("abc-1")["ok"] is True
    again = rec.register_client_order_id("abc-1")
    assert again["ok"] is False
    assert again["error"] == "duplicate_client_order_id"


def test_websocket_disconnect_blocks_then_recovery():
    rec = PositionRecovery()
    rec.unblock_new_trades()
    assert rec.new_trades_allowed() is True
    ev = rec.on_websocket_disconnect()
    assert ev["new_trades_blocked"] is True
    assert rec.new_trades_allowed() is False
    rec.recover(trigger="websocket_disconnect", exchange_positions=[], exchange_orders=[])
    assert rec.new_trades_allowed() is True


def test_sqlite_list_open_positions_and_broker_replace(tmp_path: Path):
    store = SqliteStore(tmp_path / "t.sqlite3")
    store.upsert_position(
        "px1",
        "BTCUSDT",
        "LONG",
        "open",
        {"id": "px1", "symbol": "BTCUSDT", "side": "LONG", "qty": 0.2, "entry": 100, "stop": 98},
    )
    rows = store.list_open_positions()
    assert len(rows) == 1
    assert rows[0]["id"] == "px1"

    broker = PaperBroker(capital=300.0, paper_mode=True)
    broker.replace_open_positions(rows)
    assert len(broker.open_positions_dicts()) == 1
    broker.replace_open_orders(
        [{"order_id": "o1", "symbol": "BTCUSDT", "status": "NEW", "protective": True}]
    )
    assert len(broker.working_orders()) == 1
    store.close()
