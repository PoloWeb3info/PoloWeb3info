"""Manual control over every trading strategy (PRD §2 #14)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass
class StrategyControls:
    master_enabled: bool = True
    signal_strategy_enabled: bool = True
    auto_execute_enabled: bool = True
    sl_tp_enabled: bool = True
    backtest_enabled: bool = True
    paper_trading_enabled: bool = True
    # live always gated by security.py regardless of this flag
    live_strategy_enabled: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def controls_path() -> Path:
    raw = os.getenv("STRATEGY_CONTROLS_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).with_name("strategy_controls.json")


def load_controls() -> StrategyControls:
    path = controls_path()
    if not path.is_file():
        return StrategyControls()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return StrategyControls(
            master_enabled=bool(data.get("master_enabled", True)),
            signal_strategy_enabled=bool(data.get("signal_strategy_enabled", True)),
            auto_execute_enabled=bool(data.get("auto_execute_enabled", True)),
            sl_tp_enabled=bool(data.get("sl_tp_enabled", True)),
            backtest_enabled=bool(data.get("backtest_enabled", True)),
            paper_trading_enabled=bool(data.get("paper_trading_enabled", True)),
            live_strategy_enabled=bool(data.get("live_strategy_enabled", False)),
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return StrategyControls()


def save_controls(ctrl: StrategyControls) -> None:
    path = controls_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ctrl.as_dict(), indent=2), encoding="utf-8")
