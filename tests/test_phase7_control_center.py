"""Phase 7 — Admin Control Center first-page KPIs."""

from ai_futures_pro import __version__
from ai_futures_pro.dashboard.control_center import CONTROL_CENTER_FIELDS, build_control_center
from ai_futures_pro.engine.paper_broker import PaperBroker


REQUIRED = (
    "total_account_balance",
    "available_balance",
    "used_margin",
    "unrealized_pnl",
    "realized_pnl",
    "daily_profit_loss",
    "weekly_profit_loss",
    "monthly_profit_loss",
    "active_positions",
    "open_orders",
    "ai_scanner_status",
    "websocket_status",
    "exchange_api_status",
    "current_risk_status",
)


def test_version_phase7():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 0]


def test_control_center_fields_complete():
    for f in REQUIRED:
        assert f in CONTROL_CENTER_FIELDS


def test_build_control_center_exposes_all_kpis():
    marks = {"BTCUSDT": 105.0}

    def mark_fn(sym: str):
        return marks.get(sym)

    now = 1_700_000_000.0
    ledger = [
        {"ts": now - 1000, "pnl": 1.5, "symbol": "BTCUSDT"},
        {"ts": now - 2 * 86400, "pnl": -0.5, "symbol": "ETHUSDT"},
        {"ts": now - 10 * 86400, "pnl": 2.0, "symbol": "SOLUSDT"},
    ]
    positions = [
        {
            "id": "p1",
            "symbol": "BTCUSDT",
            "side": "LONG",
            "qty": 1.0,
            "entry": 100.0,
            "stop": 95.0,
            "realized_pnl": 0.0,
        }
    ]
    orders = [
        {
            "order_id": "o1",
            "symbol": "BTCUSDT",
            "status": "NEW",
            "type": "STOP_MARKET",
        }
    ]
    cc = build_control_center(
        capital=300.0,
        available_margin=280.0,
        leverage=5.0,
        open_positions=positions,
        open_orders=orders,
        pnl_ledger=ledger,
        mark_fn=mark_fn,
        last_scan={
            "ok": True,
            "ts": now - 12,
            "watchlist": [{"symbol": "BTCUSDT"}],
            "trade_candidates": [{"symbol": "BTCUSDT"}],
            "universe_n": 120,
        },
        recovery={"ws_connected": True, "ready": True, "new_trades_blocked": False},
        risk_ok=True,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=2.0,
        paper_mode=True,
        exchange_api_ok=True,
        now=now,
    )
    for f in REQUIRED:
        assert f in cc, f"missing {f}"
    assert cc["phase"] == 7
    assert cc["engine"] == "admin_control_center_v1"
    assert cc["active_positions"] == 1
    assert cc["open_orders"] == 1
    assert cc["used_margin"] == 20.0  # 100*1 / 5
    assert cc["unrealized_pnl"] == 5.0  # (105-100)*1
    assert cc["total_account_balance"] == 305.0  # 300 + 5
    assert cc["realized_pnl"] == 3.0  # 1.5 - 0.5 + 2.0
    assert cc["daily_profit_loss"] == 1.5
    assert cc["weekly_profit_loss"] == 1.0  # 1.5 - 0.5
    assert cc["monthly_profit_loss"] == 3.0
    assert cc["ai_scanner_status"]["status"] == "ok"
    assert cc["ai_scanner_status"]["watchlist_n"] == 1
    assert cc["websocket_status"]["status"] == "connected"
    assert cc["exchange_api_status"]["status"] == "ok"
    assert cc["exchange_api_status"]["mode"] == "paper"
    assert cc["current_risk_status"]["status"] == "normal"
    assert cc["hidden_from_admin"] is False


def test_realized_not_double_counted_with_position_field():
    """Ledger already records partial-close PnL — position.realized_pnl must not add again."""
    now = 1_700_000_000.0
    cc = build_control_center(
        capital=301.5,
        available_margin=301.5,
        leverage=5.0,
        open_positions=[
            {
                "id": "p1",
                "symbol": "BTCUSDT",
                "side": "LONG",
                "qty": 0.7,
                "entry": 100.0,
                "stop": 95.0,
                "realized_pnl": 1.5,  # already in ledger
            }
        ],
        open_orders=[],
        pnl_ledger=[{"ts": now - 10, "pnl": 1.5, "symbol": "BTCUSDT"}],
        mark_fn=lambda _s: 100.0,
        last_scan={},
        recovery={},
        risk_ok=True,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=2.0,
        paper_mode=True,
        exchange_api_ok=True,
        now=now,
    )
    assert cc["realized_pnl"] == 1.5


def test_paper_broker_ledger_feeds_control_center():
    broker = PaperBroker(capital=300.0, paper_mode=True, leverage=5.0)
    opened = broker.open_paper(
        symbol="BTCUSDT",
        side="LONG",
        entry=100.0,
        stop=95.0,
        tps=[],
        qty=1.0,
    )
    assert opened["ok"] is True
    pid = opened["position"]["id"]
    closed = broker.apply_partial_close(
        pid,
        closed_qty=0.3,
        fill_price=110.0,
        realized_pnl_delta=3.0,
    )
    assert closed["ok"] is True
    assert len(broker.pnl_ledger) == 1
    assert broker.capital == 303.0

    cc = build_control_center(
        capital=broker.capital,
        available_margin=broker.available_margin(),
        leverage=broker.leverage,
        open_positions=broker.open_positions_dicts(),
        open_orders=broker.working_orders(),
        pnl_ledger=broker.pnl_ledger,
        mark_fn=lambda _s: 110.0,
        last_scan={"ok": True, "ts": 1.0},
        recovery={"ws_connected": False, "ready": False, "new_trades_blocked": True, "block_reason": "ws"},
        risk_ok=False,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=2.0,
        paper_mode=True,
        exchange_api_ok=False,
        exchange_api_error="timeout",
        now=2.0,
    )
    assert cc["realized_pnl"] == 3.0
    assert cc["active_positions"] == 1
    assert cc["websocket_status"]["status"] == "disconnected"
    assert cc["current_risk_status"]["status"] == "halted_daily_loss"
    assert cc["exchange_api_status"]["status"] == "error"
