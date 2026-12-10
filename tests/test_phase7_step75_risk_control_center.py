"""Step 7.5 — Risk Control Center + Emergency Control Center."""

from pathlib import Path

from ai_futures_pro import __version__
from ai_futures_pro.risk.control_center import (
    RISK_CONTROL_FIELDS,
    RiskControlCenter,
)


def test_version_at_least_074():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 4]


def test_admin_fields_present():
    expected = {
        "maximum_risk_per_trade",
        "maximum_daily_loss",
        "maximum_open_positions",
        "maximum_concurrent_exposure",
        "maximum_leverage",
        "maximum_spread",
        "maximum_slippage",
        "maximum_consecutive_losses",
        "daily_trading_limit",
        "emergency_stop",
    }
    assert set(RISK_CONTROL_FIELDS) == expected


def test_persist_limits_and_emergency_pause(tmp_path: Path):
    cc = RiskControlCenter(data_dir=tmp_path)
    snap = cc.snapshot()
    assert snap["step"] == "7.5"
    assert snap["engine"] == "risk_control_center_v1"
    assert snap["rule"] == "emergency_pause_never_cancels_protective_orders"
    assert snap["hidden_from_admin"] is False
    assert len(snap["limits_table"]) == 10

    upd = cc.update_limits(
        {
            "maximum_risk_per_trade_pct": 0.75,
            "maximum_open_positions": 2,
            "maximum_leverage": 3.0,
            "daily_trading_limit": 5,
        }
    )
    assert upd["ok"] is True
    assert upd["limits"]["maximum_risk_per_trade_pct"] == 0.75
    assert upd["limits"]["maximum_open_positions"] == 2

    pause = cc.set_emergency_pause(True)
    assert pause["ok"] is True
    assert pause["emergency_pause"] is True
    assert pause["new_order_placement"] == "paused"
    assert pause["protective_orders_cancelled"] is False
    assert pause["existing_position_protection"] == "always_protected"

    gate = cc.new_entries_allowed()
    assert gate["allowed"] is False
    assert "emergency_pause_new_entries" in gate["reasons"]
    assert gate["protective_orders_cancelled"] is False

    # Reload from disk — pause still set, protective flag false
    cc2 = RiskControlCenter(data_dir=tmp_path)
    assert cc2.emergency["emergency_pause"] is True
    assert cc2.limits["maximum_risk_per_trade_pct"] == 0.75
    resume = cc2.set_emergency_pause(False)
    assert resume["protective_orders_cancelled"] is False
    assert cc2.new_entries_allowed()["allowed"] is True


def test_bot_trading_and_emergency_stop(tmp_path: Path):
    cc = RiskControlCenter(data_dir=tmp_path)
    off = cc.set_bot_trading(False)
    assert off["bot_trading"] == "disabled"
    assert off["emergency_pause"] is True
    assert off["protective_orders_cancelled_by_pause"] is False

    stop = cc.set_emergency_stop(True)
    assert stop["emergency_stop"] is True
    assert stop["protective_orders_cancelled"] is False
    assert cc.new_entries_allowed()["allowed"] is False

    # Clearing stop alone does not auto-resume if bot still disabled
    cc.set_emergency_stop(False)
    assert cc.limits["emergency_stop"] is False
    # re-enable bot trading clears pause
    on = cc.set_bot_trading(True)
    assert on["bot_trading"] == "enabled"
    assert on["emergency_pause"] is False


def test_pretrade_gate_open_positions_and_exposure(tmp_path: Path):
    cc = RiskControlCenter(data_dir=tmp_path)
    cc.update_limits(
        {
            "maximum_open_positions": 1,
            "maximum_concurrent_exposure_pct": 40.0,
            "maximum_leverage": 5.0,
        }
    )
    blocked = cc.pretrade_gate(
        open_positions=1,
        used_margin=50.0,
        capital=100.0,
        leverage=5.0,
        equity=100.0,
        start_equity=100.0,
    )
    assert blocked["ok"] is False
    assert blocked["protective_orders_cancelled"] is False
    assert blocked["checks"]["maximum_open_positions"]["ok"] is False
    assert blocked["checks"]["maximum_concurrent_exposure"]["ok"] is False

    ok = cc.pretrade_gate(
        open_positions=0,
        used_margin=10.0,
        capital=100.0,
        leverage=5.0,
        equity=100.0,
        start_equity=100.0,
    )
    assert ok["ok"] is True


def test_consecutive_losses_and_daily_limit(tmp_path: Path):
    cc = RiskControlCenter(data_dir=tmp_path)
    cc.update_limits(
        {"maximum_consecutive_losses": 2, "daily_trading_limit": 2}
    )
    cc.record_trade_result(win=False, realized_pnl=-0.5, trade_key="l1")
    cc.record_trade_result(win=False, realized_pnl=-0.6, trade_key="l2")
    gate = cc.new_entries_allowed()
    assert gate["allowed"] is False
    assert "maximum_consecutive_losses" in gate["reasons"]
    assert "daily_trading_limit" in gate["reasons"]


def test_none_and_dust_pnl_do_not_inflate_counters(tmp_path: Path):
    cc = RiskControlCenter(data_dir=tmp_path)
    cc.update_limits(
        {"maximum_consecutive_losses": 2, "daily_trading_limit": 2}
    )
    cc.record_trade_result(win=False, realized_pnl=None, trade_key="none")
    cc.record_trade_result(win=False, realized_pnl=-0.01, trade_key="dust")
    cc.record_trade_result(
        win=False,
        realized_pnl=-1.0,
        trade_key="recon",
        close_reason="exchange_flat_reconcile",
    )
    assert cc.daily_trades == 0
    assert cc.consecutive_losses == 0
    assert cc.new_entries_allowed()["allowed"] is True


def test_heal_clears_over_limit_inflation(tmp_path: Path):
    cc = RiskControlCenter(data_dir=tmp_path)
    cc.update_limits(
        {"maximum_consecutive_losses": 3, "daily_trading_limit": 10}
    )
    cc.consecutive_losses = 14
    cc.daily_trades = 22
    out = cc.heal_runtime_counters(force_clear_if_over_limit=True)
    assert out["healed"] is True
    assert cc.consecutive_losses == 0
    assert cc.daily_trades == 0
    assert cc.new_entries_allowed()["allowed"] is True
