"""Upgrade 6 — Gate Intelligence board + attribution store."""

from pathlib import Path

from ai_futures_pro.decision.gate_intelligence import (
    GATE_RULE_VERSION,
    GateIntelligenceStore,
    build_gate_intelligence,
)
from ai_futures_pro.decision.trade_decision import build_trade_decision


def _td_extended_short_fail():
    return {
        "symbol": "BTCUSDT",
        "decision": "WAIT",
        "setup_score": 75.5,
        "should_trade": False,
        "market_trend": "bearish",
        "risk_reward": 2.1,
        "reasons": ["Trade closed: price_extended_low → SHORT_forbidden"],
        "candle_entry": {
            "ok": False,
            "reason": "short_wait_rally_to_resistance_ema_supply",
            "confirm": None,
            "zone": "demand",
            "rule": "trend_ne_entry_pullback_pressure_candle",
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": False,
            },
        },
        "trade_blocks": {
            "ok": False,
            "force_wait": False,
            "side_blocked": "SHORT",
            "primary": "price_extended_low",
            "rule": "entry_filters_never_reverse_side",
            "blocks": [
                {
                    "id": "price_extended_low",
                    "action": "SHORT_forbidden",
                    "detail": {"atr_mult": 2.4},
                }
            ],
        },
        "adaptive_entry": {
            "ok": False,
            "family": "trend_pullback",
            "engine": "adaptive_entry_engine_v1",
            "family_gates": {"trend": True, "pullback": True, "confirmation": False},
            "gates": {"liquidity_sweep": False},
            "sweep_required": False,
            "failed_step": "adaptive_fail_confirmation",
        },
        "advanced_entry": {
            "ok": False,
            "engine": "advanced_entry_system_v1",
            "gates": {"liquidity_sweep": False, "pullback": True, "candle_closes": False},
        },
        "late_entry": {
            "ok": False,
            "late": False,
            "engine": "late_entry_protection_v1",
            "extension": {"soft_extended": True, "hard_extended": False, "atr": 1.8},
        },
        "dynamic_rr": {
            "ok": True,
            "engine": "dynamic_rr_engine_v1",
            "gross_rr": 2.1,
            "net_rr": 1.7,
            "problems": [],
        },
    }


def test_board_matches_user_example_shape():
    board = build_gate_intelligence(_td_extended_short_fail())
    assert board["engine"] == "gate_intelligence_v1"
    assert board["rule_version"] == GATE_RULE_VERSION
    assert board["symbol"] == "BTCUSDT"
    assert board["setup_score"] == 75.5
    assert board["side"] in {"SHORT", "WAIT"}
    labels = [g["label"] for g in board["board"]]
    assert "Candle Confirmation" in labels
    assert "Pullback Zone" in labels
    assert "Liquidity Sweep" in labels
    assert "Risk/Reward" in labels
    assert "Extended Price Filter" in labels
    assert "Final Decision" in labels
    by_id = {g["id"]: g for g in board["gates"]}
    # Decision is WAIT → candle board shows WAIT; pullback still PASS from gates
    assert by_id["candle_confirmation"]["status"] in {"WAIT", "FAIL"}
    assert by_id["pullback_zone"]["status"] == "PASS"
    assert by_id["liquidity_sweep"]["status"] == "PASS"  # not required for trend_pullback
    assert by_id["risk_reward"]["status"] == "PASS"
    assert by_id["extended_price"]["status"] == "FAIL"
    assert by_id["extended_price"]["pass"] is False
    assert "extended low" in (by_id["extended_price"]["message"] or "").lower()
    assert by_id["final_decision"]["status"] == "WAIT"
    assert board["blocking_gate"] in {"extended_price", "price_extended_low"}
    assert "WAIT" in board["final_message"]
    assert "extended low" in board["final_message"].lower()
    # Per-gate metadata required by Upgrade 6
    for g in board["gates"]:
        assert "evaluated_at" in g
        assert "rule_version" in g
        assert "data" in g
        assert "status" in g


def test_build_trade_decision_attaches_gate_intelligence():
    report = {
        "symbol": "ETHUSDT",
        "decision": "LONG",
        "score": 80,
        "ai_score": {"total": 80},
        "structure": {"zone": "demand"},
        "technical": {"atr": 10, "rsi": 45},
        "multi_timeframe": {"classification": {"alignment": "aligned"}},
    }
    td = build_trade_decision(report)
    assert "gate_intelligence" in td
    assert td["gate_intelligence"]["engine"] == "gate_intelligence_v1"
    assert isinstance(td["gate_intelligence"]["gates"], list)
    assert len(td["gate_intelligence"]["gates"]) >= 6


def test_store_records_pass_fail_and_links_outcome(tmp_path: Path):
    store = GateIntelligenceStore(data_dir=tmp_path, max_events=50)
    board = build_gate_intelligence(_td_extended_short_fail())
    ev = store.record_evaluation(board, placed=False)
    assert ev["blocking_gate"] in {"extended_price", "price_extended_low"}
    assert ev["rule_version"] == GATE_RULE_VERSION
    assert ev["gates"]
    assert ev["outcome"] is None

    # Same fingerprint within window dedupes
    ev2 = store.record_evaluation(board, placed=False)
    assert ev2["id"] == ev["id"]

    placed = store.record_evaluation(
        {**board, "should_trade": True, "decision": "SHORT", "blocking_gate": None},
        position_id="pos1",
        placed=True,
        dedupe_sec=0,
    )
    linked = store.link_outcome(
        position_id="pos1",
        trade_outcome="loss",
        realized_pnl=-1.2,
        close_reason="stop",
        gate_intelligence=board,
    )
    assert linked["outcome_linked"] is True
    assert linked["outcome"]["failed"] is True

    snap = store.snapshot()
    assert snap["event_count"] >= 2
    assert snap["auto_mutation_allowed"] is False
    eff = snap["effectiveness"]
    assert eff["auto_mutation_allowed"] is False
    assert isinstance(eff["gates"], list)
