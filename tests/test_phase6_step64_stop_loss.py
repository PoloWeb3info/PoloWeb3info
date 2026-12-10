"""Step 6.4 — Stop Loss Management with order synchronization."""

from ai_futures_pro.execution.stop_loss import (
    OrderSyncRegistry,
    StopLossManager,
)
from ai_futures_pro.engine.paper_broker import PaperBroker
from ai_futures_pro.positions.manager import PositionManager
from ai_futures_pro.execution.multi_tp import MultiTPEngine


def test_six_rules_listed():
    eng = StopLossManager()
    assert eng.RULES == (
        "initial_structural_sl",
        "atr_based_sl_validation",
        "exchange_side_protective_stop",
        "break_even_adjustment",
        "trailing_stop",
        "emergency_exit",
    )


def test_atr_validation_widens_too_tight_structure():
    eng = StopLossManager(atr_min_mult=0.8, atr_max_mult=2.0)
    # entry 100, structural 99.5 (0.5 dist), atr 2 → min 1.6
    out = eng.validate_atr_stop(
        side="LONG", entry=100.0, structural_stop=99.5, atr=2.0
    )
    assert out["reason"] == "widened_to_atr_min"
    assert abs(out["validated_stop"] - (100.0 - 1.6)) < 1e-6


def test_atr_validation_tightens_too_wide_structure():
    eng = StopLossManager(atr_min_mult=0.8, atr_max_mult=2.0)
    # structural 90 → dist 10, atr 2 → max 4
    out = eng.validate_atr_stop(
        side="LONG", entry=100.0, structural_stop=90.0, atr=2.0
    )
    assert out["reason"] == "tightened_to_atr_max"
    assert abs(out["validated_stop"] - 96.0) < 1e-6


def test_build_plan_creates_single_protective_order():
    eng = StopLossManager()
    plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        structural_stop=97.0,
        atr=2.0,
        quantity=1.0,
        position_id="p1",
    )
    assert plan["step"] == "6.4"
    assert plan["order_sync_required"] is True
    assert plan["protective_order"]["quantity"] == 1.0
    assert plan["protective_order"]["order_id"]
    assert plan["emergency_stop"] == round(100.0 - 2.0 * 2.5, 6)


def test_order_sync_blocks_double_close():
    sync = OrderSyncRegistry()
    sync.register_position("p1", quantity=1.0, stop_order_id="sl-a")
    sync.sync_stop_order("p1", stop_price=98.0, quantity=1.0, reason="init")
    st = sync.snapshot("p1")
    oid = st["active_stop_order_id"]
    first = sync.claim_close("p1", qty=1.0, rule="exchange_side_protective_stop", order_id=oid)
    assert first["ok"] is True
    assert first["fully_closed"] is True
    second = sync.claim_close(
        "p1", qty=1.0, rule="emergency_exit", order_id=oid
    )
    assert second["ok"] is False
    assert second["error"] == "already_fully_closed"
    assert second["claimed_qty"] == 0.0


def test_stale_stop_order_rejected():
    sync = OrderSyncRegistry()
    sync.register_position("p1", quantity=1.0, stop_order_id="old")
    sync.sync_stop_order("p1", stop_price=99.0, quantity=1.0, reason="replace")
    rejected = sync.claim_close(
        "p1", qty=1.0, rule="exchange_side_protective_stop", order_id="old"
    )
    assert rejected["ok"] is False
    assert rejected["error"] == "stale_stop_order_rejected"


def test_breakeven_and_trailing_on_favorable_mark():
    eng = StopLossManager(breakeven_r_trigger=1.0, trail_atr_mult=1.0)
    plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        structural_stop=98.0,
        atr=2.0,
        quantity=1.0,
        position_id="p2",
    )
    # Favorable +2R (extreme 104, init risk ~2)
    upd = eng.update_mark(plan, mark=104.0)
    assert upd["break_even_armed"] is True
    assert upd["trailing_active"] is True
    # Trail = 104 - 2 = 102; BE = 100 → effective max = 102
    assert abs(upd["effective_stop"] - 102.0) < 1e-6
    assert upd["plan"]["protective_order"]["price"] == upd["effective_stop"]


def test_emergency_exit_claims_once():
    eng = StopLossManager(emergency_atr_mult=2.5)
    plan = eng.build_plan(
        side="LONG",
        entry=100.0,
        structural_stop=98.0,
        atr=2.0,
        quantity=1.0,
        position_id="p3",
    )
    # Emergency at 100 - 5 = 95
    hit = eng.check_exit(plan, mark=94.0)
    assert hit is not None
    assert hit["ok"] is True
    assert hit["rule"] == "emergency_exit"
    assert hit["closed_qty"] == 1.0
    again = eng.check_exit(hit["plan"], mark=90.0)
    assert again is not None
    assert again["ok"] is False
    assert again["error"] in {"already_fully_closed", "unknown_position"} or again.get(
        "event"
    ) == "stop_close_rejected_sync"


def test_position_manager_stop_uses_sync():
    broker = PaperBroker(capital=300.0, paper_mode=True)
    sl = StopLossManager()
    plan = sl.build_plan(
        side="LONG",
        entry=100.0,
        structural_stop=98.0,
        atr=2.0,
        quantity=1.0,
        position_id="will-rebind",
    )
    opened = broker.open_paper(
        symbol="ETHUSDT",
        side="LONG",
        entry=100.0,
        stop=float(plan["effective_stop"]),
        tps=[],
        notional=100.0,
        stop_mgmt=plan,
    )
    pid = opened["position"]["id"]
    # Rebind sync to real id like orchestrator does
    plan["position_id"] = pid
    sl.sync.register_position(
        pid,
        quantity=1.0,
        stop_order_id=plan["protective_order"]["order_id"],
    )
    synced = sl.sync.sync_stop_order(
        pid, stop_price=plan["effective_stop"], quantity=1.0, reason="bind"
    )
    plan["protective_order"] = synced["order"]
    broker.positions[0].stop_mgmt = plan

    marks = {"ETHUSDT": 90.0}  # through emergency
    mgr = PositionManager(broker, lambda s: marks.get(s), multi_tp=MultiTPEngine(), stop_loss=sl)
    fired = mgr.check_exits()
    assert any(e.get("step") == "6.4" for e in fired)
    assert broker.positions[0].status == "closed"
    # Second mark must not double-close qty
    fired2 = mgr.check_exits()
    assert fired2 == [] or all(
        e.get("event") != "emergency_exit" or e.get("ok") is False for e in fired2
    )
