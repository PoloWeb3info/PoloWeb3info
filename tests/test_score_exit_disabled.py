"""Score/signal-end auto-flat must stay disabled — hold SL/TP only."""

from __future__ import annotations

from ai_futures_pro.core.orchestrator import CoreOrchestrator


class _Audit:
    def __init__(self) -> None:
        self.actions: list[tuple[str, dict]] = []

    def log_action(self, kind: str, payload: dict) -> None:
        self.actions.append((kind, payload))


def test_score_exit_is_disabled_noop(monkeypatch) -> None:
    orch = CoreOrchestrator.__new__(CoreOrchestrator)
    orch.audit = _Audit()
    # If exit logic were still live it would touch private.position_risk
    orch.private = object()
    monkeypatch.setattr(orch, "_live_orders_active", lambda: True)

    out = orch.maybe_score_exit_open_positions(trigger="unit_test")

    assert out["ok"] is True
    assert out["disabled"] is True
    assert out["closed_n"] == 0
    assert out["exits"] == []
    assert out["reason"] == "score_signal_exit_disabled_hold_sl_tp"
    assert orch.audit.actions and orch.audit.actions[-1][0] == "score_exit_scan"
