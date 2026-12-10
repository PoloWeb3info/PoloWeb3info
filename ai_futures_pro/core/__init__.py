"""Phase 2 core — orchestrator + event/interval scheduler.

Import concrete modules directly to avoid circular imports:
  from ai_futures_pro.core.orchestrator import CoreOrchestrator
  from ai_futures_pro.core.scheduler import SchedulePolicy
"""

__all__ = ["CoreOrchestrator", "SchedulePolicy"]


def __getattr__(name: str):
    if name == "CoreOrchestrator":
        from ai_futures_pro.core.orchestrator import CoreOrchestrator

        return CoreOrchestrator
    if name == "SchedulePolicy":
        from ai_futures_pro.core.scheduler import SchedulePolicy

        return SchedulePolicy
    raise AttributeError(name)
