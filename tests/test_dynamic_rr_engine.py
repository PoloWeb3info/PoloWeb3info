"""Upgrade 3 — Dynamic RR Engine (Net RR, not ATR×2 alone)."""

from ai_futures_pro.engine.dynamic_rr import (
    MIN_GROSS_RR,
    MIN_NET_RR,
    apply_dynamic_rr_to_plan,
    gross_rr,
    partial_tp_risk_profile,
    run_dynamic_rr_engine,
)
from ai_futures_pro.engine.position_plan import build_scaled_plan
from ai_futures_pro.risk.engine import RiskEngine


def test_gross_rr_formula_depends_on_sl_distance():
    # Same TP distance, wider SL → worse RR
    assert gross_rr(100, 99, 102) == 2.0  # 2/1
    assert abs(gross_rr(100, 98, 102) - 1.0) < 1e-9  # 2/2
    # TP1=2×ATR is NOT enough when SL is 1.5 ATR
    entry, atr = 100.0, 1.0
    sl = entry - 1.5 * atr
    tp = entry + 2.0 * atr
    assert gross_rr(entry, sl, tp) < MIN_GROSS_RR


def test_net_rr_subtracts_fees_funding_slippage():
    out = run_dynamic_rr_engine(
        side="LONG",
        entry=100.0,
        stop=99.0,
        take_profits=[{"label": "TP1", "price": 102.0, "close_pct": 100.0}],
        report={
            "liquidity": {"book": {"spread_bps": 2.0, "bid_notional_top": 50_000}},
            "futures_intel": {"funding": {"last_funding_rate": 0.0001}},
            "expected_slippage_bps": 5.0,
        },
        notional=1000.0,
        fee_bps_per_side=4.0,
        adjust_tp_to_meet_net=False,
    )
    assert out["gross_rr"] == 2.0
    assert out["costs"]["fee_bps_round_trip"] == 8.0
    assert out["costs"]["funding_bps"] > 0
    assert out["costs"]["total_cost_bps"] > 8.0
    assert out["net_rr"] is not None
    assert out["net_rr"] < out["gross_rr"]
    assert out["net_rr"] >= MIN_NET_RR
    assert out["ok"] is True


def test_wide_sl_stretches_tp_to_meet_net_rr():
    # SL 1.5 ATR with TP at +2 ATR → gross 1.333 — engine stretches TP1
    plan = {
        "side": "LONG",
        "stop_loss": 98.5,
        "take_profits": [
            {"label": "TP1", "price": 102.0, "close_pct": 30.0},
            {"label": "TP2", "price": 103.0, "close_pct": 30.0},
        ],
    }
    new_plan, drr = apply_dynamic_rr_to_plan(
        plan,
        entry=100.0,
        report={"expected_slippage_bps": 5.0},
        atr=1.0,
        adjust_tp_to_meet_net=True,
    )
    assert drr["tp_adjusted"] is True
    assert drr["gross_rr"] >= MIN_GROSS_RR
    assert drr["net_rr"] >= MIN_NET_RR
    assert new_plan["take_profits"][0]["price"] > 102.0


def test_partial_tp_remaining_risk():
    profile = partial_tp_risk_profile(
        100.0,
        99.0,
        [
            {"label": "TP1", "price": 102.0, "close_pct": 30.0},
            {"label": "TP2", "price": 103.0, "close_pct": 30.0},
            {"label": "TP3", "price": 104.0, "close_pct": 40.0},
        ],
    )
    assert profile["remaining_risk_pct_after_tp1"] == 70.0
    assert profile["weighted_gross_rr"] is not None
    assert profile["legs"][0]["remaining_risk_pct"] == 70.0


def test_thin_book_blocks_executable_tp():
    out = run_dynamic_rr_engine(
        side="LONG",
        entry=100.0,
        stop=99.0,
        take_profits=[{"label": "TP1", "price": 102.0, "close_pct": 100.0}],
        report={
            "liquidity": {
                "book": {
                    "spread_bps": 1.0,
                    "bid_notional_top": 50.0,  # tiny vs notional
                    "ask_notional_top": 50.0,
                }
            }
        },
        notional=5000.0,
        adjust_tp_to_meet_net=False,
    )
    assert out["liquidity_executable"]["thin_book"] is True
    assert out["ok"] is False
    assert "tp_not_liquidity_executable" in out["problems"]


def test_risk_engine_gates_on_net_rr():
    risk = RiskEngine(capital=1000.0, risk_per_trade_pct=0.5, leverage=5.0)
    # Wide SL + tight TP → should fail even after adjust if we disable adjust via prebuilt drr
    from ai_futures_pro.engine.dynamic_rr import run_dynamic_rr_engine

    drr = run_dynamic_rr_engine(
        side="LONG",
        entry=100.0,
        stop=98.0,
        take_profits=[{"label": "TP1", "price": 101.0, "close_pct": 100.0}],
        adjust_tp_to_meet_net=False,
    )
    assert drr["gross_rr"] == 0.5
    out = risk.evaluate_plan(
        "LONG",
        100.0,
        98.0,
        [{"label": "TP1", "price": 101.0, "close_pct": 100.0}],
        dynamic_rr=drr,
    )
    assert out["allowed"] is False
    assert out["reward_risk_tp1_net"] is not None
    assert out["reward_risk_tp1_net"] < MIN_NET_RR


def test_family_plan_plus_dynamic_rr_ok():
    plan = build_scaled_plan(
        "LONG", 100.0, 1.0, strategy_family="trend_pullback"
    ).to_dict()
    # SL 1 ATR, TP1 2 ATR → gross 2; net after costs should still clear 1.5
    new_plan, drr = apply_dynamic_rr_to_plan(
        plan,
        entry=100.0,
        report={"expected_slippage_bps": 5.0},
        atr=1.0,
    )
    assert drr["gross_rr"] >= MIN_GROSS_RR
    assert drr["net_rr"] >= MIN_NET_RR
    assert drr["ok"] is True
    assert "dynamic_rr" in new_plan
