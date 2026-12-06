"""PRD §13 — Fee and Net Profit Engine."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines.fee_engine import FeeCalculationEngine
from spot_ta_bot.modules.fee_net_profit import (
    REQUIRED_DATA,
    FeeNetProfitConfig,
    evaluate_fee_net_profit,
)
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_fee_stage_still_in_workflow() -> None:
    assert "fee_and_risk_calculation" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("fee_and_risk_calculation") < WORKFLOW_STAGES.index("risk_approval")


def test_required_data_catalog() -> None:
    assert len(REQUIRED_DATA) == 8
    assert "actual_account_commission_rate" in REQUIRED_DATA
    assert "commission_asset_conversion" in REQUIRED_DATA


def test_net_formula_and_three_x_rule_passes() -> None:
    # Large move vs tiny fees → ratio >> 3
    result = evaluate_fee_net_profit(
        entry_price=100.0,
        exit_price=110.0,
        quantity=1.0,
        position_size_usdt=100.0,
        order_book={"best_bid": 99.99, "best_ask": 100.01, "spread_bps": 2.0},
        is_maker=True,
        cfg=FeeNetProfitConfig(maker_rate=0.001, taker_rate=0.001, slippage_bps_one_way=1.0),
    )
    assert result.ok is True
    assert result.gross_pnl_usdt == pytest.approx(10.0)
    assert result.net_pnl_usdt > 0
    assert result.total_transaction_cost_usdt > 0
    assert result.net_to_cost_ratio is not None
    assert result.net_to_cost_ratio >= 3.0
    assert result.allow_entry is True
    assert result.rejected is False
    assert abs(result.net_pnl_usdt - (
        result.gross_pnl_usdt
        - result.entry_fee_usdt
        - result.exit_fee_usdt
        - result.other_execution_costs_usdt
    )) < 1e-9


def test_reject_insufficient_net_despite_positive_move() -> None:
    # Tiny TP vs fees/slip → positive gross but fails 3× rule
    result = evaluate_fee_net_profit(
        entry_price=100.0,
        exit_price=100.15,  # +0.15%
        quantity=1.0,
        position_size_usdt=100.0,
        order_book={"spread_bps": 10.0},
        is_maker=False,
        cfg=FeeNetProfitConfig(
            maker_rate=0.001,
            taker_rate=0.001,
            slippage_bps_one_way=5.0,
            min_net_to_cost_ratio=3.0,
        ),
    )
    assert result.gross_pnl_usdt > 0
    assert result.allow_entry is False
    assert result.rejected is True
    assert "positive_price_move_alone_insufficient" in result.reasons or any(
        "below_min" in r for r in result.reasons
    )
    d = result.as_dict()
    assert d["hard_rule"] == "reject_insufficient_expected_net;not_positive_move_alone"
    assert d["initial_rule"] == "expected_net_profit >= 3x_estimated_total_transaction_cost"


def test_maker_discount_and_asset_conversion() -> None:
    result = evaluate_fee_net_profit(
        entry_price=100.0,
        exit_price=105.0,
        quantity=1.0,
        position_size_usdt=100.0,
        is_maker=True,
        cfg=FeeNetProfitConfig(
            maker_rate=0.001,
            discount_pct=25.0,
            commission_asset="BNB",
            commission_asset_rate_to_usdt=600.0,  # absurd rate only for unit shape
        ),
    )
    # With conversion rate 600, fees in USDT would be huge and reject — use rate 1 for conversion test
    result2 = evaluate_fee_net_profit(
        entry_price=100.0,
        exit_price=105.0,
        quantity=1.0,
        position_size_usdt=100.0,
        is_maker=True,
        cfg=FeeNetProfitConfig(
            maker_rate=0.001,
            discount_pct=25.0,
            commission_asset="BNB",
            commission_asset_rate_to_usdt=1.0,
        ),
    )
    assert result2.classification == "maker"
    assert result2.actual_commission_rate == pytest.approx(0.00075)
    assert result2.commission_asset_conversion["asset"] == "BNB"
    assert result2.discount_pct == 25.0


def test_fee_engine_evaluate_entry_wrapper() -> None:
    eng = FeeCalculationEngine()
    out = eng.evaluate_entry(
        entry_price=100.0,
        exit_price=103.0,
        quantity=0.5,
        position_size_usdt=50.0,
        is_maker=True,
        order_style="post_only_limit",
    )
    assert out["engine"] == "fee_engine"
    assert out["section"] == "13_fee_and_net_profit_engine"
    assert "net_pnl_usdt" in out
    assert out["places_order"] is False


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_fee_net_profit(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/fee-net-profit/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "13_fee_and_net_profit_engine"
    assert len(body["required_data"]) == 8
    assert body["config"]["min_net_to_cost_ratio"] == 3.0
    assert "min_net_three_times_cost" in body["features"]
    assert body["hard_rule"] == "reject_insufficient_expected_net;not_positive_move_alone"

    r2 = client.get("/api/admin/fee-net-profit/evaluate", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    assert r2.json()["places_order"] is False
    assert "evaluation" in r2.json()
