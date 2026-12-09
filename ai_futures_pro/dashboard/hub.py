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

    def refresh_scan(self) -> None:
        self.core.refresh_scan(trigger="manual")

    def select(self, symbol: str) -> None:
        self.core.select(symbol)

    def state(self) -> dict[str, Any]:
        return self.core.state()

    def control_center(self, *, force_api_ping: bool = False) -> dict[str, Any]:
        return self.core.control_center(force_api_ping=force_api_ping)

    def ai_analysis_page(self, symbol: str | None = None) -> dict[str, Any]:
        return self.core.ai_analysis_page(symbol)

    def paper_place_selected(self) -> dict[str, Any]:
        return self.core.paper_place_selected()

    def run_position_recovery(self, trigger: str = "manual") -> dict[str, Any]:
        return self.core.run_position_recovery(trigger=trigger)

    def notify_websocket_disconnect(self) -> dict[str, Any]:
        return self.core.notify_websocket_disconnect()

    def audit_history(self, limit: int = 50) -> dict[str, Any]:
        return self.core.audit_history(limit)
