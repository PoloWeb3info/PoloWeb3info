"""PRD §15 — Admin Signal Management page."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.signal_management import (
    DISPLAY_FIELDS,
    SIGNAL_STATUSES,
    SignalManagementConfig,
    SignalManagementEngine,
    build_managed_signal,
)


@pytest.fixture()
def eng(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SignalManagementEngine:
    monkeypatch.setenv("SIGNAL_MANAGEMENT_PATH", str(tmp_path / "sig.json"))
    return SignalManagementEngine(SignalManagementConfig(default_expiry_sec=3600))


def test_statuses_and_display_fields() -> None:
    assert len(SIGNAL_STATUSES) == 7
    assert "Detected" in SIGNAL_STATUSES
    assert "Paper Executed" in SIGNAL_STATUSES
    assert "signal_id" in DISPLAY_FIELDS
    assert "expected_net_reward" in DISPLAY_FIELDS
    assert "signal_status" in DISPLAY_FIELDS
    assert len(DISPLAY_FIELDS) == 20


def test_build_and_inspect_rejection(eng: SignalManagementEngine) -> None:
    scored = {
        "signal_id": "sig-rej-1",
        "symbol": "BTC/USDT",
        "action": "hold",
        "allow_trade": False,
        "score": 42,
        "classification": "reject",
        "reasons": ["mandatory_conditions_failed", "mandatory:regression_trend"],
        "mandatory_conditions": {
            "all_passed": False,
            "failed": ["regression_trend"],
            "passed": ["rsi"],
        },
        "executable_buy_candidate": False,
        "analysis_snapshot": {
            "signal_id": "sig-rej-1",
            "symbol": "BTC/USDT",
            "price": 100.0,
            "indicators": {"values": {"rsi": 55.0, "ema_fast": 101, "ema_slow": 99, "macd_hist": 0.1}},
            "regression": {"classification": "down", "slope": -0.02},
            "market": {"volume": {"relative_volume": 1.2}, "market_structure_trend": "bearish"},
        },
    }
    record = build_managed_signal(scored=scored, price=100.0, risk={"stop_loss_pct": 1.0, "take_profit_pct": 1.5})
    assert record["signal_status"] == "Rejected"
    assert record["direction"] == "HOLD"
    assert record["rsi"] == 55.0
    upsert = eng.upsert(record)
    assert upsert["ok"] is True
    decision = eng.inspect_decision("sig-rej-1")
    assert decision["ok"] is True
    assert decision["rejected"] is True
    assert "regression_trend" in decision["why"]["mandatory_failed"]
    assert "Rejected" in decision["summary"]


def test_immutable_after_paper_execution(eng: SignalManagementEngine) -> None:
    scored = {
        "signal_id": "sig-exec-1",
        "symbol": "ETH/USDT",
        "action": "buy",
        "allow_trade": True,
        "score": 80,
        "classification": "strong",
        "executable_buy_candidate": True,
        "mandatory_conditions": {"all_passed": True, "failed": [], "passed": ["a"]},
        "reasons": ["mandatory_conditions_passed"],
        "strategy_id": "strategy_a",
        "analysis_snapshot": {
            "price": 200.0,
            "indicators": {"values": {"rsi": 48}},
            "regression": {"classification": "up", "slope": 0.01},
            "market": {"volume": {"relative_volume": 2.0}, "market_structure_trend": "bullish"},
        },
    }
    record = build_managed_signal(
        scored=scored,
        price=200.0,
        exec_result={"executed": True},
        risk={"stop_loss_pct": 1.0, "take_profit_pct": 2.0},
    )
    assert record["signal_status"] == "Paper Executed"
    assert record["immutable"] is True
    eng.upsert(record)

    # Silent/core edit must fail and be audited
    blocked = eng.admin_change(
        signal_id="sig-exec-1",
        actor="admin",
        action="edit",
        note="trying to rewrite history",
        fields={"signal_score": 1, "direction": "SELL"},
    )
    assert blocked["ok"] is False
    assert blocked["reason"] == "historical_signal_immutable_after_execution"
    assert blocked["audit"]["allowed"] is False

    # Annotate still allowed (logged note only)
    note = eng.admin_change(
        signal_id="sig-exec-1",
        actor="admin",
        action="annotate",
        note="review note after fill",
    )
    assert note["ok"] is True
    assert len(note["signal"]["change_log"]) >= 1

    audit = eng.audit_log(signal_id="sig-exec-1")
    assert audit["count"] >= 2
    assert any(e.get("allowed") is False for e in audit["entries"])


def test_cancel_before_execution_is_logged(eng: SignalManagementEngine) -> None:
    record = build_managed_signal(
        scored={
            "signal_id": "sig-q-1",
            "symbol": "BTC/USDT",
            "action": "buy",
            "allow_trade": True,
            "score": 70,
            "executable_buy_candidate": True,
            "mandatory_conditions": {"all_passed": True, "failed": [], "passed": []},
            "reasons": [],
            "analysis_snapshot": {"price": 50, "indicators": {"values": {}}, "regression": {}, "market": {}},
        },
        price=50.0,
    )
    assert record["signal_status"] == "Qualified"
    eng.upsert(record)
    out = eng.admin_change(
        signal_id="sig-q-1",
        actor="admin",
        action="cancel",
        note="operator cancelled before entry",
    )
    assert out["ok"] is True
    assert out["signal"]["signal_status"] == "Cancelled"
    assert out["audit"]["allowed"] is True


def test_admin_signal_management_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("SIGNAL_MANAGEMENT_PATH", str(tmp_path / "mgmt.json"))
    eng = SignalManagementEngine()
    eng.upsert(
        build_managed_signal(
            scored={
                "signal_id": "sig-api-1",
                "symbol": "BTC/USDT",
                "action": "hold",
                "allow_trade": False,
                "score": 30,
                "classification": "reject",
                "reasons": ["low_score"],
                "mandatory_conditions": {"failed": ["score"], "passed": []},
                "analysis_snapshot": {
                    "price": 1,
                    "indicators": {"values": {"rsi": 40}},
                    "regression": {"classification": "flat", "slope": 0},
                    "market": {},
                },
            },
            price=1.0,
        )
    )
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me"}
    r = client.get("/api/admin/signal-management/", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["prd_section"] == 15
    assert len(body["statuses"]) == 7
    assert len(body["display_fields"]) == 20

    listed = client.get("/api/admin/signal-management/signals", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["count"] >= 1

    dec = client.get("/api/admin/signal-management/signals/sig-api-1/decision", headers=headers)
    assert dec.status_code == 200
    assert dec.json()["ok"] is True

    # Attempt silent mutate after forcing paper executed
    eng.upsert(
        build_managed_signal(
            scored={
                "signal_id": "sig-api-1",
                "symbol": "BTC/USDT",
                "action": "buy",
                "allow_trade": True,
                "score": 90,
                "executable_buy_candidate": True,
                "mandatory_conditions": {"all_passed": True, "failed": [], "passed": []},
                "reasons": [],
                "analysis_snapshot": {"price": 1, "indicators": {"values": {}}, "regression": {}, "market": {}},
            },
            exec_result={"executed": True},
            existing=eng.get_signal("sig-api-1"),
        )
    )
    blocked = client.post(
        "/api/admin/signal-management/signals/sig-api-1/change",
        headers=headers,
        json={"action": "edit", "note": "rewrite score", "fields": {"signal_score": 0}},
    )
    assert blocked.status_code == 200
    assert blocked.json()["ok"] is False
    assert "immutable" in blocked.json()["reason"]
