"""Step 7.3 — Live Trading Page (paper open-position control)."""

from ai_futures_pro import __version__
from ai_futures_pro.dashboard.live_trading import (
    LIVE_TRADING_ACTIONS,
    LIVE_TRADING_FIELDS,
    build_live_trading_page,
    enrich_position,
    estimate_liquidation_price,
)
from ai_futures_pro.engine.paper_broker import PaperBroker


def test_version_at_least_072():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 2]


def test_fields_and_actions():
    for f in (
        "entry_average_price",
        "mark_price",
        "liquidation_price",
        "current_pnl",
        "current_sl",
        "active_tp",
        "remaining_quantity",
        "leverage",
        "margin_used",
    ):
        assert f in LIVE_TRADING_FIELDS
    assert "manual_close" in LIVE_TRADING_ACTIONS
    assert "partial_close" in LIVE_TRADING_ACTIONS
    assert "modify_sl_tp" in LIVE_TRADING_ACTIONS


def test_liquidation_proxy():
    long_liq = estimate_liquidation_price(side="LONG", entry=100.0, leverage=5.0)
    short_liq = estimate_liquidation_price(side="SHORT", entry=100.0, leverage=5.0)
    assert long_liq["estimated"] is True
    assert long_liq["price"] == 80.0  # 100 * (1 - 1/5)
    assert short_liq["price"] == 120.0


def test_build_live_trading_page():
    positions = [
        {
            "id": "p1",
            "symbol": "BTCUSDT",
            "side": "LONG",
            "qty": 1.0,
            "entry": 100.0,
            "stop": 95.0,
            "status": "open",
            "tps": [{"label": "TP1", "price": 110.0, "status": "pending"}],
            "multi_tp": {
                "targets": [
                    {"label": "TP1", "price": 110.0, "exit_pct": 30, "status": "pending"},
                    {"label": "TP2", "price": 120.0, "exit_pct": 30, "status": "pending"},
                ]
            },
            "realized_pnl": 0.0,
        }
    ]
    page = build_live_trading_page(
        open_positions=positions,
        leverage=5.0,
        mark_fn=lambda _s: 110.0,
        paper_mode=True,
    )
    assert page["step"] == "7.3"
    assert page["engine"] == "live_trading_page_v1"
    assert page["position_count"] == 1
    row = page["open_positions"][0]
    assert row["entry_average_price"] == 100.0
    assert row["mark_price"] == 110.0
    assert row["liquidation_price"] == 80.0
    assert row["current_pnl"] == 10.0
    assert row["current_sl"] == 95.0
    assert row["remaining_quantity"] == 1.0
    assert row["leverage"] == 5.0
    assert row["margin_used"] == 20.0
    assert row["active_tp"]["next"]["price"] == 110.0
    assert row["actions"]["manual_close"] is True
    assert page["fills_invented"] is not True  # may be absent; never invent
    assert page["hidden_from_admin"] is False


def test_paper_broker_manual_partial_and_modify():
    broker = PaperBroker(capital=300.0, paper_mode=True, leverage=5.0)
    opened = broker.open_paper(
        symbol="ETHUSDT",
        side="LONG",
        entry=2000.0,
        stop=1900.0,
        tps=[{"label": "TP1", "price": 2100.0, "close_pct": 50}],
        qty=1.0,
    )
    assert opened["ok"] is True
    pid = opened["position"]["id"]

    mod = broker.modify_sl_tp(
        pid,
        stop=1920.0,
        take_profits=[{"label": "TP1", "price": 2150.0, "close_pct": 50}],
    )
    assert mod["ok"] is True
    assert mod["position"]["stop"] == 1920.0
    assert mod["position"]["tps"][0]["price"] == 2150.0

    # Partial: close 0.4 at mark 2100 → pnl = 100 * 0.4 = 40
    part = broker.apply_partial_close(
        pid,
        closed_qty=0.4,
        fill_price=2100.0,
        realized_pnl_delta=40.0,
    )
    assert part["ok"] is True
    assert abs(part["position"]["qty"] - 0.6) < 1e-9

    full = broker.apply_partial_close(
        pid,
        closed_qty=0.6,
        fill_price=2100.0,
        realized_pnl_delta=60.0,
        close_all=True,
    )
    assert full["ok"] is True
    assert full["position"]["status"] == "closed"

    enriched = enrich_position(
        {
            "id": "x",
            "symbol": "ETHUSDT",
            "side": "LONG",
            "qty": 0.6,
            "entry": 2000.0,
            "stop": 1920.0,
            "status": "open",
            "tps": [],
        },
        leverage=5.0,
        mark_fn=lambda _s: 2050.0,
    )
    assert enriched["current_pnl"] == 30.0  # (2050-2000)*0.6
    assert enriched["fills_invented"] is False
