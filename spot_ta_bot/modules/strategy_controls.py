"""Manual control over scanner / strategy / paper trading (PRD §2 #14 + Admin §3.2)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


# Emergency Kill Switch policies — never auto-liquidate without an explicit policy.
EMERGENCY_POLICIES = (
    "block_entries",  # default: stop new entries, cancel pending entries, keep positions
    "protect_with_stops",  # block entries + ensure SL protection on open positions
    "close_simulated",  # block entries + close sim/paper positions only (never live blindly)
)


@dataclass
class StrategyControls:
    # §3.2 Trading Control Center
    scanner_enabled: bool = True
    master_enabled: bool = True  # Enable/Disable Strategies
    signal_strategy_enabled: bool = True  # Enable/Disable Signal Generation
    auto_execute_enabled: bool = True
    sl_tp_enabled: bool = True
    backtest_enabled: bool = True
    paper_trading_enabled: bool = True
    trading_paused: bool = False  # Pause / Resume Trading
    kill_switch_active: bool = False
    emergency_policy: str = "block_entries"
    kill_switch_activated_at: float | None = None
    kill_switch_reason: str = ""
    # live always gated by security.py regardless of this flag
    live_strategy_enabled: bool = False
    last_action: str = ""
    last_action_at: float | None = None
    audit: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["audit"] = list(self.audit)[-20:]
        return d


def controls_path() -> Path:
    raw = os.getenv("STRATEGY_CONTROLS_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).with_name("strategy_controls.json")


def load_controls() -> StrategyControls:
    path = controls_path()
    if not path.is_file():
        return StrategyControls()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        policy = str(data.get("emergency_policy") or "block_entries")
        if policy not in EMERGENCY_POLICIES:
            policy = "block_entries"
        return StrategyControls(
            scanner_enabled=bool(data.get("scanner_enabled", True)),
            master_enabled=bool(data.get("master_enabled", True)),
            signal_strategy_enabled=bool(data.get("signal_strategy_enabled", True)),
            auto_execute_enabled=bool(data.get("auto_execute_enabled", True)),
            sl_tp_enabled=bool(data.get("sl_tp_enabled", True)),
            backtest_enabled=bool(data.get("backtest_enabled", True)),
            paper_trading_enabled=bool(data.get("paper_trading_enabled", True)),
            trading_paused=bool(data.get("trading_paused", False)),
            kill_switch_active=bool(data.get("kill_switch_active", False)),
            emergency_policy=policy,
            kill_switch_activated_at=data.get("kill_switch_activated_at"),
            kill_switch_reason=str(data.get("kill_switch_reason") or ""),
            live_strategy_enabled=bool(data.get("live_strategy_enabled", False)),
            last_action=str(data.get("last_action") or ""),
            last_action_at=data.get("last_action_at"),
            audit=list(data.get("audit") or [])[-20:],
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return StrategyControls()


def save_controls(ctrl: StrategyControls) -> None:
    path = controls_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ctrl.as_dict(), indent=2), encoding="utf-8")


def record_action(ctrl: StrategyControls, action: str, detail: str = "") -> StrategyControls:
    ctrl.last_action = action
    ctrl.last_action_at = time.time()
    ctrl.audit.append({"action": action, "detail": detail, "ts": ctrl.last_action_at})
    ctrl.audit = ctrl.audit[-40:]
    return ctrl
