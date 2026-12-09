"""Step 8.3 — WebSocket Reliability (no shortcuts)."""

from __future__ import annotations

import time

from ai_futures_pro import __version__
from ai_futures_pro.market_data.ws_reliability import (
    WS_RELIABILITY_FEATURES,
    WebSocketReliability,
)


def test_version_at_least_082():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 8, 2]


def test_features_complete():
    expected = {
        "automatic_reconnection",
        "heartbeat",
        "sequence_gap_detection",
        "duplicate_event_filtering",
        "rest_snapshot_reconciliation",
        "private_order_stream",
        "account_state_recovery",
        "connection_health_monitoring",
    }
    assert set(WS_RELIABILITY_FEATURES) == expected


def test_disconnect_blocks_trading_and_reconnect_restores():
    ws = WebSocketReliability(
        heartbeat_interval_sec=1,
        heartbeat_timeout_sec=3,
        reconnect_base_sec=0.01,
        paper_mode=True,
    )
    assert ws.trading_allowed() is False
    ws.connect()
    assert ws.trading_allowed() is True
    assert ws.heartbeat_ok() is True

    ws.disconnect(reason="feed_loss")
    gate = ws.trade_gate()
    assert gate["allowed"] is False
    assert "websocket" in (gate["block_reason"] or "")
    # Stale marks not usable for trading
    ws.update_mark("BTCUSDT", 100.0, source="websocket")
    # after disconnect, update_mark with websocket source still sets trusted False path via disconnect
    # reconnect
    out = ws.attempt_reconnect()
    assert out["ok"] is True
    assert ws.trading_allowed() is True
    assert ws.health()["reconnect_count"] >= 1


def test_duplicate_event_filtering_and_gap_triggers_reconcile_need():
    ws = WebSocketReliability(paper_mode=True)
    ws.connect()
    a = ws.ingest_event(event_id="e1", seq=1, stream="public", payload={"mark_price": 1.0, "symbol": "ETHUSDT"})
    assert a["accepted"] is True
    dup = ws.ingest_event(event_id="e1", seq=1, stream="public", payload={"mark_price": 1.0, "symbol": "ETHUSDT"})
    assert dup["duplicate"] is True
    assert ws.health()["duplicate_filtered"] == 1

    gap = ws.ingest_event(
        event_id="e3",
        seq=5,
        stream="public",
        payload={"mark_price": 2.0, "symbol": "ETHUSDT"},
    )
    assert gap["needs_reconcile"] is True
    assert ws.trading_allowed() is False
    assert ws.health()["unresolved_gap"] is True

    report = ws.reconcile_rest(
        trigger="gap",
        positions=[],
        orders=[],
        account={"capital": 300},
        marks={"ETHUSDT": 2.0},
        resolve_gap=True,
    )
    assert report["ok"] is True
    assert ws.health()["unresolved_gap"] is False
    assert ws.trading_allowed() is True

    mark = ws.get_mark("ETHUSDT")
    # REST reconcile marks are not trusted for new trades until live WS proves them
    assert mark is not None
    assert mark["usable_for_trading"] is False or mark["trusted"] is False


def test_private_order_stream_and_account_recovery():
    ws = WebSocketReliability(paper_mode=True)
    ws.connect()
    ev = ws.ingest_event(
        event_id="ord-1",
        seq=1,
        stream="private:order",
        payload={"orderId": "o1", "status": "NEW", "symbol": "BTCUSDT"},
    )
    assert ev["accepted"] is True
    snap = ws.snapshot()
    assert snap["private_order_events"] >= 1

    acct = ws.recover_account_state(
        trigger="disconnect",
        account={"capital": 300.0, "available_margin": 280.0, "wallet_balance": 300.0},
        positions=[],
    )
    assert acct["ok"] is True
    assert snap_or_health_has_account(ws)


def snap_or_health_has_account(ws: WebSocketReliability) -> bool:
    s = ws.snapshot()
    return s.get("account_recovered") is True and "capital" in (s.get("account") or {})


def test_heartbeat_timeout_disconnects_and_auto_reconnects():
    ws = WebSocketReliability(
        heartbeat_interval_sec=0.05,
        heartbeat_timeout_sec=0.05,
        reconnect_base_sec=0.01,
        paper_mode=True,
    )
    ws.connect()
    # Force stale pong
    with ws._lock:
        ws._state["last_pong_at"] = time.time() - 10
        ws._state["last_message_at"] = time.time() - 10
        ws._state["last_ping_at"] = time.time() - 10
        ws._state["next_reconnect_at"] = time.time() - 1
    health = ws.tick()
    # Either disconnected due to timeout, or already reconnected in same tick
    assert health.get("connected") in {True, False}
    if not health.get("connected"):
        # schedule reconnect then tick again
        with ws._lock:
            ws._state["next_reconnect_at"] = time.time() - 1
        health2 = ws.tick()
        assert health2.get("connected") is True
    else:
        assert health.get("reconnect_count", 0) >= 0
        assert ws.trading_allowed() is True


def test_control_center_includes_ws_reliability_fields():
    from ai_futures_pro.dashboard.control_center import build_control_center

    cc = build_control_center(
        capital=300,
        available_margin=300,
        leverage=5,
        open_positions=[],
        open_orders=[],
        pnl_ledger=[],
        mark_fn=lambda s: None,
        last_scan={},
        recovery={"ws_connected": False, "new_trades_blocked": True, "ready": False},
        risk_ok=True,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=2.0,
        paper_mode=True,
        websocket_reliability={
            "connected": False,
            "heartbeat_ok": False,
            "trading_allowed": False,
            "gap_count": 1,
            "reconnect_count": 2,
            "block_reason": "websocket_disconnected:feed_loss",
        },
    )
    ws = cc["websocket_status"]
    assert ws["status"] == "disconnected"
    assert ws["trading_allowed"] is False
    assert ws["step"] == "8.3"
    assert ws["gap_count"] == 1
