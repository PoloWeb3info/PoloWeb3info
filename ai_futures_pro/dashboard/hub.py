"""Runtime hub — thin facade over Phase 2 CoreOrchestrator."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.config.settings import Settings
from ai_futures_pro.core.orchestrator import CoreOrchestrator


class Hub:
    """Backward-compatible name for dashboard wiring."""

    def __init__(self, settings: Settings):
        self.core = CoreOrchestrator(settings)
        self.settings = settings

    def start(self) -> None:
        self.core.start()

    def stop(self) -> None:
        self.core.stop()

    def refresh_scan(self) -> dict[str, Any]:
        # Manual Scan click: ticker pair list first (fast), deep analysis in background
        return self.core.refresh_scan(trigger="manual", mode="fast")

    def select(self, symbol: str) -> None:
        self.core.select(symbol)

    def state(self) -> dict[str, Any]:
        return self.core.state()

    def control_center(self, *, force_api_ping: bool = False) -> dict[str, Any]:
        return self.core.control_center(force_api_ping=force_api_ping)

    def ai_analysis_page(
        self, symbol: str | None = None, *, refresh: bool = True
    ) -> dict[str, Any]:
        return self.core.ai_analysis_page(symbol, refresh=refresh)

    def live_trading_page(self) -> dict[str, Any]:
        return self.core.live_trading_page()

    def manual_close_position(self, position_id: str) -> dict[str, Any]:
        return self.core.manual_close_position(position_id)

    def partial_close_position(
        self, position_id: str, *, qty: float | None = None, pct: float | None = None
    ) -> dict[str, Any]:
        return self.core.partial_close_position(position_id, qty=qty, pct=pct)

    def modify_position_sl_tp(
        self,
        position_id: str,
        *,
        stop: float | None = None,
        take_profits: list | None = None,
    ) -> dict[str, Any]:
        return self.core.modify_position_sl_tp(
            position_id, stop=stop, take_profits=take_profits
        )

    def strategy_management(self) -> dict[str, Any]:
        return self.core.strategy_management()

    def set_strategy_validation(
        self,
        strategy_id: str,
        *,
        evidence_pack: dict[str, Any] | None = None,
        stage: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self.core.set_strategy_validation(
            strategy_id,
            evidence_pack=evidence_pack,
            stage=stage,
            **kwargs,
        )

    def set_strategy_enabled(self, strategy_id: str, enabled: bool) -> dict[str, Any]:
        return self.core.set_strategy_enabled(strategy_id, enabled)

    def risk_control_center(self) -> dict[str, Any]:
        return self.core.risk_control_center()

    def update_risk_limits(self, patch: dict[str, Any]) -> dict[str, Any]:
        return self.core.update_risk_limits(patch)

    def set_bot_trading(self, enabled: bool) -> dict[str, Any]:
        return self.core.set_bot_trading(enabled)

    def set_emergency_pause(self, paused: bool) -> dict[str, Any]:
        return self.core.set_emergency_pause(paused)

    def set_emergency_stop(self, active: bool) -> dict[str, Any]:
        return self.core.set_emergency_stop(active)

    def trade_history_performance(self, limit: int = 50) -> dict[str, Any]:
        return self.core.trade_history_performance(limit=limit)

    def gate_intelligence_snapshot(self, limit: int = 40) -> dict[str, Any]:
        return self.core.gate_intelligence_snapshot(limit=limit)

    def paper_place_selected(self) -> dict[str, Any]:
        return self.core.paper_place_selected()

    def run_position_recovery(self, trigger: str = "manual") -> dict[str, Any]:
        return self.core.run_position_recovery(trigger=trigger)

    def notify_websocket_disconnect(self) -> dict[str, Any]:
        return self.core.notify_websocket_disconnect()

    def audit_history(self, limit: int = 50) -> dict[str, Any]:
        return self.core.audit_history(limit)

    def api_security_snapshot(self) -> dict[str, Any]:
        return self.core.api_security.snapshot()

    def authorize_private_stream(
        self,
        *,
        session_ok: bool,
        stream_name: str,
        signed: bool = False,
        listen_key_present: bool = False,
    ) -> dict[str, Any]:
        return self.core.api_security.authorize_private_stream(
            session_ok=session_ok,
            stream_name=stream_name,
            signed=signed,
            listen_key_present=listen_key_present,
        )

    def websocket_reliability(self) -> dict[str, Any]:
        return self.core.websocket_reliability()

    def ws_force_reconnect(self) -> dict[str, Any]:
        return self.core.ws_force_reconnect()

    def ws_ingest_event(
        self,
        *,
        event_id: str,
        seq: int | None = None,
        stream: str = "public",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.core.ws_ingest_event(
            event_id=event_id, seq=seq, stream=stream, payload=payload
        )

    def ws_rest_reconcile(self, trigger: str = "manual") -> dict[str, Any]:
        return self.core._ws_rest_reconcile(trigger=trigger)

    def testing_snapshot(self) -> dict[str, Any]:
        return self.core.testing_snapshot()

    def run_testing(self, suite: str | None = None) -> dict[str, Any]:
        return self.core.run_testing(suite=suite)

    def production_launch_snapshot(self) -> dict[str, Any]:
        return self.core.production_launch_snapshot()

    def advance_launch_stage(self, target: str) -> dict[str, Any]:
        return self.core.advance_launch_stage(target)

    def reapply_conservative_risk(self) -> dict[str, Any]:
        return self.core.reapply_conservative_risk()

    def free_architecture_snapshot(self) -> dict[str, Any]:
        return self.core.free_architecture_snapshot()

    def live_status(self) -> dict[str, Any]:
        return self.core.live_status()

    def run_live_connectivity_test(self) -> dict[str, Any]:
        return self.core.run_live_connectivity_test()

    def signal_board(self) -> dict[str, Any]:
        return self.core.signal_board()

    def confirm_live_yes(self) -> dict[str, Any]:
        result = self.core.launch.set_user_live_yes(True, actor="admin_api")
        self.core.execution.user_live_yes = True
        self.core.audit.log_action("user_live_yes", result)
        return result
