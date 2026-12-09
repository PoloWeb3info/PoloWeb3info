"""Step 6.1 — Position sizing from capital risk % and stop-loss distance."""

from ai_futures_pro.risk.position_sizing import (
    DEFAULT_RISK_PER_TRADE_PCT,
    EXAMPLE_RISK_TABLE,
    dollar_risk,
    risk_table_for_capital,
    size_from_stop,
)
from ai_futures_pro.risk.engine import RiskEngine


def test_default_paper_risk_is_half_percent():
    assert DEFAULT_RISK_PER_TRADE_PCT == 0.5


def test_example_table_for_300_capital():
    assert EXAMPLE_RISK_TABLE[0] == {"risk_pct": 0.25, "dollar_risk": 0.75}
    assert EXAMPLE_RISK_TABLE[1] == {"risk_pct": 0.50, "dollar_risk": 1.50}
    assert EXAMPLE_RISK_TABLE[2] == {"risk_pct": 0.75, "dollar_risk": 2.25}
    assert EXAMPLE_RISK_TABLE[3] == {"risk_pct": 1.00, "dollar_risk": 3.00}
    table = risk_table_for_capital(300.0)
    assert table[1]["dollar_risk"] == 1.5
    assert dollar_risk(300.0, 0.5) == 1.5


def test_size_from_stop_matches_risk_budget():
    # $300 · 0.5% = $1.50 risk · entry 100 · stop 98 → dist 2 → qty 0.75 · notional 75
    out = size_from_stop(
        capital=300.0,
        entry=100.0,
        stop=98.0,
        risk_per_trade_pct=0.5,
        leverage=5.0,
    )
    assert out["ok"] is True
    assert out["risk_budget_usdt"] == 1.5
    assert abs(out["risk_usdt"] - 1.5) < 1e-6
    assert abs(out["qty"] - 0.75) < 1e-6
    assert abs(out["notional"] - 75.0) < 1e-4
    assert out["leverage_increases_risk"] is False
    assert out["step"] == "6.1"


def test_leverage_does_not_increase_risk():
    base = size_from_stop(
        capital=300.0, entry=100.0, stop=98.0, risk_per_trade_pct=0.5, leverage=1.0
    )
    lev = size_from_stop(
        capital=300.0, entry=100.0, stop=98.0, risk_per_trade_pct=0.5, leverage=10.0
    )
    assert abs(base["risk_usdt"] - lev["risk_usdt"]) < 1e-6
    assert lev["margin_usdt"] < base["margin_usdt"]


def test_risk_engine_uses_half_percent_default():
    risk = RiskEngine(capital=300.0)
    assert risk.risk_per_trade_pct == 0.5
    plan = risk.evaluate_plan(
        "LONG", 100.0, 98.0, [{"price": 104.0}], risk_class="standard"
    )
    assert plan["step"] == "6.1"
    assert plan["sizing"]["risk_usdt"] == 1.5
    assert plan["leverage_increases_risk"] is False
    assert plan["allowed"] is True
    sched = risk.risk_schedule()
    assert sched["selected_risk_per_trade_pct"] == 0.5
    assert sched["selected_dollar_risk"] == 1.5
