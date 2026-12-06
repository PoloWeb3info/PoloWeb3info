"""PRD §16 — Trade Management page."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.execution.engine import ExecutionEngine, OpenPosition, PendingOrder
from spot_ta_bot.modules.trade_management import (
    ADMIN_ACTIONS,
    DISPLAY_FIELDS,
    DISPLAY_SECTIONS,
    TradeManagementConfig,
    TradeManagementEngine,
    TradeManagementPermissions,
)
from spot_ta_bot.runtime_registry import clear_bot, register_bot


class _Bot:
    def __init__(self) -> None:
        self.execution = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
        self.backend = None


@pytest.fixture()
def eng(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TRADE_MANAGEMENT_PATH", str(tmp_path / "tm.json"))
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(
        '{"symbol":"BTC/USDT","price":100,"trading_mode":"simulation",'
        '"effective_execution_mode":"simulation","cycle":1,"signal":{"strategy_id":"strategy_a"}}',
        encoding="utf-8",
    )
    bot = _Bot()
    bot.execution.portfolio.position = OpenPosition(
        symbol="BTC/USDT",
        qty=0.01,
        entry_px=100.0,
        stop_px=99.0,
        take_px=101.5,
        opened_at=1.0,
        size_usdt=10.0,
        protection_meta={"entry_reason": "qualified_buy", "strategy_id": "strategy_a"},
    )
    bot.execution.portfolio.mark_px = 100.5
    bot.execution.portfolio.pending_orders.append(
        PendingOrder(
            order_id="entry_1",
            symbol="BTC/USDT",
            side="buy",
            order_type="entry",
            qty=0.02,
            price=99.5,
            status="open",
            created_at=1.0,
            meta={"style": "limit", "strategy_id": "strategy_a"},
        )
    )
    register_bot(bot)
    yield TradeManagementEngine(TradeManagementConfig())
    clear_bot()


def test_catalog_fields_and_actions() -> None:
    assert len(DISPLAY_SECTIONS) == 6
    assert len(DISPLAY_FIELDS) == 12
    assert len(ADMIN_ACTIONS) == 7
    assert "entry_price" in DISPLAY_FIELDS
    assert "net_pnl" in DISPLAY_FIELDS
    assert any(a["id"] == "export_trade_history" for a in ADMIN_ACTIONS)


def test_snapshot_sections(eng: TradeManagementEngine) -> None:
    snap = eng.snapshot()
    assert snap["ok"] is True
    assert snap["counts"]["open_positions"] == 1
    assert snap["counts"]["pending_orders"] == 1
    pos = snap["open_positions"][0]
    assert pos["entry_price"] == 100.0
    assert pos["average_entry_price"] == 100.0
    assert pos["stop_loss"] == 99.0
    assert pos["take_profit"] == 101.5
    assert pos["strategy_name"] == "strategy_a"
    assert pos["gross_pnl"] is not None
    assert snap["pending_orders"][0]["order_id"] == "entry_1"


def test_permission_denied_is_audited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADE_MANAGEMENT_PATH", str(tmp_path / "tm2.json"))
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    cfg = TradeManagementConfig(permissions=TradeManagementPermissions(cancel_pending=False))
    eng = TradeManagementEngine(cfg)
    out = eng.run_action(
        action="cancel_pending_entry",
        actor="admin",
        note="try cancel",
        order_id="x",
    )
    assert out["ok"] is False
    assert "permission_denied" in out["reason"]
    assert out["audit"]["allowed"] is False


def test_pause_and_cancel_require_note_and_audit(eng: TradeManagementEngine) -> None:
    missing = eng.run_action(action="pause_new_entries", actor="admin", note="")
    assert missing["ok"] is False
    assert missing["reason"] == "note_required_for_audit"

    paused = eng.run_action(action="pause_new_entries", actor="admin", note="pause for review")
    assert paused["ok"] is True
    assert paused["audit"]["allowed"] is True

    canceled = eng.run_action(
        action="cancel_pending_entry",
        actor="admin",
        note="cancel resting entry",
        order_id="entry_1",
    )
    assert canceled["ok"] is True
    assert "entry_1" in (canceled.get("canceled_ids") or [])

    audit = eng.audit_log(limit=20)
    assert audit["count"] >= 2


def test_export_and_details(eng: TradeManagementEngine) -> None:
    details = eng.trade_details("open_BTC/USDT")
    assert details["ok"] is True
    assert details["bucket"] == "open_positions"
    exported = eng.run_action(
        action="export_trade_history",
        actor="admin",
        note="export",
        export_format="csv",
    )
    assert exported["ok"] is True
    assert exported["format"] == "csv"
    assert "content" in exported


def test_admin_trades_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, eng: TradeManagementEngine) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me"}
    r = client.get("/api/admin/trades/", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["prd_section"] == 16
    assert "open_positions" in body
    assert len(body["actions"]) == 7

    cat = client.get("/api/admin/trades/catalog", headers=headers)
    assert cat.status_code == 200
    assert "hard_rule" in cat.json()["config"]

    act = client.post(
        "/api/admin/trades/action",
        headers=headers,
        json={"action": "view_chart", "note": "open chart", "symbol": "BTC/USDT"},
    )
    assert act.status_code == 200
    assert act.json()["ok"] is True
    assert "chart_path" in act.json()
