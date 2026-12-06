"""System configuration — PRD §1 defaults (spot-only, $100 simulation)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class SystemConfig:
    """Top-level product config. Later PRD sections extend module configs."""

    project_name: str = "Professional Binance Spot Trading Bot"
    exchange: str = "binance"
    market_type: str = "spot"  # PRD: Spot Only — never futures/margin
    trading_mode: str = "simulation"  # simulation | live
    starting_capital_usdt: float = 100.0
    primary_objective: str = "capital_protection_positive_expectancy"
    trading_style: str = "intraday_hf_signal_scan"
    chart_analysis: str = "multi_indicator_regression"
    execution_style: str = "automated_signal_based"
    admin_enabled: bool = True
    admin_host: str = "0.0.0.0"
    admin_port: int = 8080
    status_path: str = "/opt/spot-ta-bot/data/status.json"
    poll_interval_sec: float = 5.0
    symbol: str = "BTC/USDT"
    # Module enable flags (all on; implementations filled by later PRD steps)
    modules: tuple[str, ...] = field(
        default_factory=lambda: (
            "analysis",
            "market",
            "signals",
            "execution",
            "risk",
            "analytics",
            "admin",
        )
    )

    def validate(self) -> None:
        if self.market_type.lower() != "spot":
            raise ValueError("PRD §1 requires Spot Only (market_type=spot)")
        if self.exchange.lower() != "binance":
            raise ValueError("PRD §1 requires Binance Spot API")
        if self.starting_capital_usdt <= 0:
            raise ValueError("starting_capital_usdt must be positive")
        if self.trading_mode not in {"simulation", "live"}:
            raise ValueError("trading_mode must be simulation|live")


def load_config() -> SystemConfig:
    mode = (os.getenv("TRADING_MODE") or os.getenv("MODE") or "simulation").strip().lower()
    if mode in {"sim", "paper", "simulation"}:
        mode = "simulation"
    elif mode in {"live", "real"}:
        mode = "live"
    capital = float(os.getenv("STARTING_CAPITAL_USDT") or os.getenv("PAPER_QUOTE_BALANCE") or 100)
    cfg = SystemConfig(
        market_type=(os.getenv("MARKET_TYPE") or "spot").strip().lower(),
        trading_mode=mode,
        starting_capital_usdt=capital,
        admin_enabled=_bool("ADMIN_ENABLED", True),
        admin_host=os.getenv("ADMIN_HOST") or "0.0.0.0",
        admin_port=int(os.getenv("ADMIN_PORT") or os.getenv("CONTROL_PANEL_PORT") or 8080),
        status_path=os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json",
        poll_interval_sec=float(os.getenv("POLL_INTERVAL_SEC") or 5),
        symbol=(os.getenv("SYMBOL") or "BTC/USDT").strip().upper(),
    )
    cfg.validate()
    return cfg
