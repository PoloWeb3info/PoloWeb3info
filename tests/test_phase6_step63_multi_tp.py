"""Step 6.3 — Multi-TP Engine: partial close, PnL, remaining risk, SL adjust."""

from ai_futures_pro.execution.multi_tp import MultiTPEngine, DEFAULT_TP_WEIGHTS
from ai_futures_pro.engine.paper_broker import PaperBroker
from ai_futures_pro.positions.manager import PositionManager


def test_default_tp_weights_30_30_25_15():
    assert DEFAULT_TP_WEIGHTS == (0.30, 0.30, 0.25, 0.15)
    eng = MultiTPEngine()
    assert abs(sum(eng.exit_weights) - 1.0) < 1e-9


def test_build_plan_allocations():
    eng = MultiTPEngine()
    plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        stop_loss=98.0,
        quantity=1.0,
        take_profits=[
            {"label": "TP1", "price": 102.0},
            {"label": "TP2", "price": 104.0},
            {"label": "TP3", "price": 106.0},
            {"label": "TP4", "price": 108.0},
        ],
    )
    assert plan["step"] == "6.3"
    assert [t["exit_pct"] for t in plan["targets"]] == [30.0, 30.0, 25.0, 15.0]
    assert [t["planned_qty"] for t in plan["targets"]] == [0.3, 0.3, 0.25, 0.15]
    assert plan["remaining_qty"] == 1.0
    assert abs(plan["initial_risk_usdt"] - 2.0) < 1e-6  # 1.0 * |100-98|
    assert plan["remaining_risk_usdt"] == plan["initial_risk_usdt"]


def test_tp1_hit_partial_close_pnl_risk_sl_breakeven():
    eng = MultiTPEngine()
    plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        stop_loss=98.0,
        quantity=1.0,
        take_profits=[
            {"price": 102.0},
            {"price": 104.0},
            {"price": 106.0},
            {"price": 108.0},
        ],
    )
    out = eng.apply_tp_hit(plan, label="TP1", fill_price=102.0)
    assert out["ok"] is True
    assert out["label"] == "TP1"
    assert abs(out["closed_qty"] - 0.3) < 1e-9
    # PnL = (102-100)*0.3 = 0.6
    assert abs(out["realized_pnl_delta"] - 0.6) < 1e-6
    assert abs(out["remaining_qty"] - 0.7) < 1e-9
    # SL moved to breakeven (entry)
    assert out["stop_loss"] == 100.0
    assert out["stop_adjusted"] is True
    # Remaining risk = 0.7 * |100-100| = 0
    assert abs(out["remaining_risk_usdt"] - 0.0) < 1e-9
    assert set(out["actions"]) == {
        "partial_position_close",
        "realized_pnl_update",
        "remaining_position_risk_recalculate",
        "stop_loss_adjust",
    }
    assert out["plan"]["targets"][0]["status"] == "hit"
    assert out["plan"]["targets"][1]["status"] == "pending"


def test_tp2_trails_stop_to_tp1():
    eng = MultiTPEngine()
    plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        stop_loss=98.0,
        quantity=1.0,
        take_profits=[
            {"price": 102.0},
            {"price": 104.0},
            {"price": 106.0},
            {"price": 108.0},
        ],
    )
    after1 = eng.apply_tp_hit(plan, label="TP1", fill_price=102.0)["plan"]
    after2 = eng.apply_tp_hit(after1, label="TP2", fill_price=104.0)
    assert after2["ok"] is True
    assert abs(after2["closed_qty"] - 0.3) < 1e-9
    assert abs(after2["remaining_qty"] - 0.4) < 1e-9
    # Trail SL to TP1 price
    assert after2["stop_loss"] == 102.0
    # Remaining risk = 0.4 * |100-102| = 0.8 (stop above entry → locked)
    assert abs(after2["remaining_risk_usdt"] - 0.8) < 1e-6


def test_final_tp_closes_position():
    eng = MultiTPEngine()
    plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        stop_loss=98.0,
        quantity=1.0,
        take_profits=[
            {"price": 102.0},
            {"price": 104.0},
            {"price": 106.0},
            {"price": 108.0},
        ],
    )
    out = {"plan": plan}
    for px, label in zip((102.0, 104.0, 106.0, 108.0), ("TP1", "TP2", "TP3", "TP4")):
        out = eng.apply_tp_hit(out["plan"], label=label, fill_price=px)
    assert out["closed"] is True
    assert out["remaining_qty"] == 0.0
    assert abs(out["realized_pnl"] - (0.3 * 2 + 0.3 * 4 + 0.25 * 6 + 0.15 * 8)) < 1e-6


def test_position_manager_partial_tp_then_remaining_open():
    broker = PaperBroker(capital=300.0, paper_mode=True)
    eng = MultiTPEngine()
    tp_plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        stop_loss=98.0,
        quantity=1.0,
        take_profits=[
            {"price": 102.0},
            {"price": 104.0},
            {"price": 106.0},
            {"price": 108.0},
        ],
    )
    opened = broker.open_paper(
        symbol="BTCUSDT",
        side="LONG",
        entry=100.0,
        stop=98.0,
        tps=[{"label": "TP1", "price": 102.0, "close_pct": 30}],
        notional=100.0,  # qty=1
        multi_tp=tp_plan,
    )
    assert opened["ok"]
    marks = {"BTCUSDT": 102.0}
    mgr = PositionManager(broker, lambda s: marks.get(s), multi_tp=eng)
    fired = mgr.check_exits()
    assert len(fired) == 1
    assert fired[0]["event"] == "partial_take_profit"
    assert fired[0]["label"] == "TP1"
    pos = broker.positions[0]
    assert pos.status == "open"
    assert abs(pos.qty - 0.7) < 1e-9
    # TP1 moves SL to breakeven; Step 6.4 may then trail further on same mark
    assert pos.stop >= 100.0
    assert abs(pos.realized_pnl - 0.6) < 1e-6
