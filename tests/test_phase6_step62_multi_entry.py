"""Step 6.2 — Multi-Entry Engine with remaining-risk recalculation."""

from ai_futures_pro.execution.multi_entry import MultiEntryEngine, DEFAULT_ALLOCATIONS


def test_default_allocations_40_35_25():
    assert DEFAULT_ALLOCATIONS == (0.40, 0.35, 0.25)
    eng = MultiEntryEngine()
    assert abs(sum(eng.allocations) - 1.0) < 1e-9
    assert abs(eng.allocations[0] - 0.40) < 1e-9
    assert abs(eng.allocations[1] - 0.35) < 1e-9
    assert abs(eng.allocations[2] - 0.25) < 1e-9


def test_build_plan_example_pullback_ladder():
    eng = MultiEntryEngine()
    plan = eng.build_plan(
        side="LONG",
        entry_prices=[100.0, 99.0, 98.0],
        stop_loss=96.0,
        capital=300.0,
        risk_per_trade_pct=0.5,
    )
    assert plan["step"] == "6.2"
    assert plan["fills_guaranteed"] is False
    assert plan["total_risk_budget_usdt"] == 1.5
    assert plan["remaining_risk_usdt"] == 1.5
    assert plan["committed_risk_usdt"] == 0.0
    assert [e["label"] for e in plan["entries"]] == ["E1", "E2", "E3"]
    assert [e["price"] for e in plan["entries"]] == [100.0, 99.0, 98.0]
    assert [e["allocation_pct"] for e in plan["entries"]] == [40.0, 35.0, 25.0]
    # Planned risks are informative only (40/35/25 of $1.50)
    assert abs(plan["entries"][0]["planned_risk_usdt"] - 0.6) < 1e-6
    assert abs(plan["entries"][1]["planned_risk_usdt"] - 0.525) < 1e-6
    assert abs(plan["entries"][2]["planned_risk_usdt"] - 0.375) < 1e-6


def test_size_next_entry_uses_full_remaining_on_first_leg():
    eng = MultiEntryEngine()
    plan = eng.build_plan(
        side="LONG",
        entry_prices=[100.0, 99.0, 98.0],
        stop_loss=96.0,
        capital=300.0,
        risk_per_trade_pct=0.5,
    )
    nxt = eng.size_next_entry(plan)
    assert nxt["ok"] is True
    assert nxt["label"] == "E1"
    # Remaining $1.50 · E1 weight 0.40 / 1.0 = 40% → $0.60 · dist 4 → qty 0.15
    assert abs(nxt["risk_usdt"] - 0.6) < 1e-6
    assert abs(nxt["qty"] - 0.15) < 1e-6
    assert nxt["fills_guaranteed"] is False
    assert nxt["rule"] == "recalc_remaining_risk_before_each_entry"


def test_remaining_risk_redistributes_when_e1_skipped_conceptually():
    """If only E2/E3 remain, their weights renormalize over remaining risk."""
    eng = MultiEntryEngine()
    plan = eng.build_plan(
        side="LONG",
        entry_prices=[100.0, 99.0, 98.0],
        stop_loss=96.0,
        capital=300.0,
        risk_per_trade_pct=0.5,
    )
    # Mark E1 as cancelled/skipped (not filled) by removing it from pending via status
    plan["entries"][0]["status"] = "skipped"
    nxt = eng.size_next_entry(plan)
    assert nxt["ok"] is True
    assert nxt["label"] == "E2"
    # Remaining still $1.50 · E2 share = 0.35/(0.35+0.25) = 0.5833… → risk ≈ 0.875
    assert abs(nxt["risk_usdt"] - 1.5 * (0.35 / 0.60)) < 1e-6
    assert abs(nxt["remaining_weight_share"] - (0.35 / 0.60)) < 1e-6


def test_apply_fill_then_recalc_next_leg():
    eng = MultiEntryEngine()
    plan = eng.build_plan(
        side="LONG",
        entry_prices=[100.0, 99.0, 98.0],
        stop_loss=96.0,
        capital=300.0,
        risk_per_trade_pct=0.5,
    )
    e1 = eng.size_next_entry(plan)
    filled = eng.apply_fill(
        e1["plan"],
        label="E1",
        fill_price=100.0,
        qty=e1["qty"],
        stop_loss=96.0,
    )
    assert filled["ok"] is True
    plan2 = filled["plan"]
    assert plan2["entries"][0]["status"] == "filled"
    assert abs(plan2["committed_risk_usdt"] - 0.6) < 1e-6
    assert abs(plan2["remaining_risk_usdt"] - 0.9) < 1e-6

    e2 = eng.size_next_entry(plan2)
    assert e2["ok"] is True
    assert e2["label"] == "E2"
    # Remaining $0.90 · E2 share = 0.35/(0.35+0.25) → $0.525
    assert abs(e2["risk_usdt"] - 0.9 * (0.35 / 0.60)) < 1e-6
    assert abs(e2["remaining_risk_before"] - 0.9) < 1e-6


def test_fills_not_guaranteed_blocks_when_no_remaining_risk():
    eng = MultiEntryEngine()
    plan = eng.build_plan(
        side="LONG",
        entry_prices=[100.0, 99.0, 98.0],
        stop_loss=96.0,
        capital=300.0,
        risk_per_trade_pct=0.5,
    )
    # Over-commit E1 manually so remaining is zero
    plan["entries"][0]["status"] = "filled"
    plan["entries"][0]["filled_qty"] = 1.0
    plan["entries"][0]["filled_price"] = 100.0
    plan["entries"][0]["filled_risk_usdt"] = 1.5
    nxt = eng.size_next_entry(plan)
    assert nxt["ok"] is False
    assert nxt["error"] == "no_remaining_risk"


def test_pyramid_mode_prices_scale_with_trend():
    eng = MultiEntryEngine()
    plan = eng.build_plan(
        side="LONG",
        reference_price=1.10,
        stop_loss=1.09,
        capital=300.0,
        atr=0.04,
        mode="pyramid_scale_in",
    )
    prices = [e["price"] for e in plan["entries"]]
    assert prices[0] == 1.10
    assert prices[1] > prices[0]
    assert prices[2] > prices[1]
