"""Configuration loading from YAML + environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


@dataclass
class GridConfig:
    lower_price: float = 90_000.0
    upper_price: float = 110_000.0
    levels: int = 10
    order_size: float = 0.0001  # BTC per grid level (safe small default)
    geometric: bool = False  # False = arithmetic spacing


@dataclass
class RiskConfig:
    max_position: float = 0.001  # max base asset held
    max_open_orders: int = 20
    max_daily_loss_usdt: float = 25.0
    peak_trail_loss_usdt: float = 0.0  # 0=off; live small books set ~4 via env
    kill_switch: bool = False


@dataclass
class VolumeGenBotConfig:
    """Deprecated — kept for env compatibility; unused when strategy=market_maker."""

    enabled: bool = False
    max_spread_pct: float = 0.001
    min_interval_sec: float = 15.0
    side_mode: str = "alternate"
    order_size: float | None = None


@dataclass
class MarketMakerBotConfig:
    """Fee-aware inventory-skew MM (Avellaneda–Stoikov style)."""

    enabled: bool = False
    gamma: float = 0.15
    kappa: float = 1.5
    tau: float = 1.0
    maker_fee: float = 0.001
    min_edge: float = 0.0003
    quote_levels: int = 3
    order_size: float | None = None  # default → grid.order_size
    max_inventory: float | None = None  # default → risk.max_position
    tick_size: float = 0.00001
    target_inventory_frac: float = 0.45
    requote_threshold_bps: float = 6.0
    level_spacing_bps: float = 5.0


@dataclass
class BotConfig:
    symbol: str = "BTC/USDT"
    paper: bool = False  # live-first; paper only for offline tests
    poll_interval_sec: float = 5.0
    status_path: str = "data/status.json"
    log_path: str = "data/bot.log"
    paper_start_price: float = 100_000.0
    paper_base_balance: float = 0.0
    paper_quote_balance: float = 1_000.0
    api_key: str = ""
    api_secret: str = ""
    # spot | alpha — which public book the volume helper / paper prices watch
    market_source: str = "spot"
    strategy: str = "grid"  # load_config defaults env STRATEGY→market_maker
    grid: GridConfig = field(default_factory=GridConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    volume_gen: VolumeGenBotConfig = field(default_factory=VolumeGenBotConfig)
    market_maker: MarketMakerBotConfig = field(default_factory=MarketMakerBotConfig)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_float(value: Any, default: float) -> float:
    if value is None or value == "":
        return default
    return float(value)


def _as_int(value: Any, default: int) -> int:
    if value is None or value == "":
        return default
    return int(value)


def load_config(
    config_path: str | Path | None = None,
    env_path: str | Path | None = None,
) -> BotConfig:
    """Load config.yaml then overlay environment variables."""
    load_dotenv(env_path or ".env")

    raw: dict[str, Any] = {}
    path = Path(config_path or os.getenv("CONFIG_PATH", "config.yaml"))
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}

    grid_raw = raw.get("grid") or {}
    risk_raw = raw.get("risk") or {}
    vg_raw = raw.get("volume_gen") or {}

    strategy = str(
        os.getenv("STRATEGY") or raw.get("strategy") or "market_maker"
    ).strip().lower()
    if _as_bool(os.getenv("VOLUME_GEN"), False):
        strategy = "volume_gen"
    if strategy in {"mm", "as", "avellaneda", "maker"}:
        strategy = "market_maker"
    if strategy in {"momentum", "scalp", "directional", "ioc"}:
        strategy = "momentum"
    if strategy in {"smart_grid", "fee_grid", "grid_pro"}:
        strategy = "smart_grid"

    side_mode = str(
        os.getenv("VOLUME_GEN_SIDE_MODE")
        or vg_raw.get("side_mode")
        or "alternate"
    ).strip().lower()
    if side_mode not in {"buy", "sell", "alternate"}:
        side_mode = "alternate"

    vg_size_env = os.getenv("VOLUME_GEN_ORDER_SIZE")
    vg_order_size: float | None
    if vg_size_env not in (None, ""):
        vg_order_size = float(vg_size_env)
    elif vg_raw.get("order_size") not in (None, ""):
        vg_order_size = float(vg_raw["order_size"])
    else:
        vg_order_size = None

    cfg = BotConfig(
        symbol=str(os.getenv("SYMBOL") or raw.get("symbol") or "BTC/USDT"),
        paper=_as_bool(os.getenv("PAPER"), _as_bool(raw.get("paper"), False)),
        poll_interval_sec=_as_float(
            os.getenv("POLL_INTERVAL_SEC"),
            _as_float(raw.get("poll_interval_sec"), 5.0),
        ),
        status_path=str(
            os.getenv("STATUS_PATH") or raw.get("status_path") or "data/status.json"
        ),
        log_path=str(os.getenv("LOG_PATH") or raw.get("log_path") or "data/bot.log"),
        paper_start_price=_as_float(
            os.getenv("PAPER_START_PRICE"),
            _as_float(raw.get("paper_start_price"), 100_000.0),
        ),
        paper_base_balance=_as_float(
            os.getenv("PAPER_BASE_BALANCE"),
            _as_float(raw.get("paper_base_balance"), 0.0),
        ),
        paper_quote_balance=_as_float(
            os.getenv("PAPER_QUOTE_BALANCE"),
            _as_float(raw.get("paper_quote_balance"), 1_000.0),
        ),
        api_key=os.getenv("BINANCE_API_KEY", ""),
        api_secret=os.getenv("BINANCE_API_SECRET", ""),
        market_source=str(
            os.getenv("MARKET_SOURCE") or raw.get("market_source") or "spot"
        )
        .strip()
        .lower(),
        strategy=strategy,
        grid=GridConfig(
            lower_price=_as_float(
                os.getenv("GRID_LOWER"),
                _as_float(grid_raw.get("lower_price"), 90_000.0),
            ),
            upper_price=_as_float(
                os.getenv("GRID_UPPER"),
                _as_float(grid_raw.get("upper_price"), 110_000.0),
            ),
            levels=_as_int(
                os.getenv("GRID_LEVELS"),
                _as_int(grid_raw.get("levels"), 10),
            ),
            order_size=_as_float(
                os.getenv("ORDER_SIZE"),
                _as_float(grid_raw.get("order_size"), 0.0001),
            ),
            geometric=_as_bool(
                os.getenv("GRID_GEOMETRIC"),
                _as_bool(grid_raw.get("geometric"), False),
            ),
        ),
        risk=RiskConfig(
            max_position=_as_float(
                os.getenv("MAX_POSITION"),
                _as_float(risk_raw.get("max_position"), 0.001),
            ),
            max_open_orders=_as_int(
                os.getenv("MAX_OPEN_ORDERS"),
                _as_int(risk_raw.get("max_open_orders"), 20),
            ),
            max_daily_loss_usdt=_as_float(
                os.getenv("MAX_DAILY_LOSS_USDT"),
                _as_float(risk_raw.get("max_daily_loss_usdt"), 25.0),
            ),
            peak_trail_loss_usdt=_as_float(
                os.getenv("PEAK_TRAIL_LOSS_USDT"),
                _as_float(risk_raw.get("peak_trail_loss_usdt"), 0.0),
            ),
            kill_switch=_as_bool(
                os.getenv("KILL_SWITCH"),
                _as_bool(risk_raw.get("kill_switch"), False),
            ),
        ),
        volume_gen=VolumeGenBotConfig(
            enabled=strategy == "volume_gen",
            max_spread_pct=_as_float(
                os.getenv("VOLUME_GEN_MAX_SPREAD_PCT"),
                _as_float(vg_raw.get("max_spread_pct"), 0.001),
            ),
            min_interval_sec=_as_float(
                os.getenv("VOLUME_GEN_MIN_INTERVAL_SEC"),
                _as_float(vg_raw.get("min_interval_sec"), 15.0),
            ),
            side_mode=side_mode,
            order_size=vg_order_size,
        ),
        market_maker=MarketMakerBotConfig(
            enabled=strategy == "market_maker",
            gamma=_as_float(os.getenv("MM_GAMMA"), 0.15),
            kappa=_as_float(os.getenv("MM_KAPPA"), 1.5),
            tau=_as_float(os.getenv("MM_TAU"), 1.0),
            maker_fee=_as_float(os.getenv("MM_MAKER_FEE"), 0.001),
            min_edge=_as_float(os.getenv("MM_MIN_EDGE"), 0.0003),
            quote_levels=_as_int(os.getenv("MM_QUOTE_LEVELS"), 3),
            order_size=(
                float(os.getenv("MM_ORDER_SIZE"))
                if os.getenv("MM_ORDER_SIZE") not in (None, "")
                else None
            ),
            max_inventory=(
                float(os.getenv("MM_MAX_INVENTORY"))
                if os.getenv("MM_MAX_INVENTORY") not in (None, "")
                else None
            ),
            tick_size=_as_float(os.getenv("MM_TICK_SIZE"), 0.00001),
            target_inventory_frac=_as_float(os.getenv("MM_TARGET_INV_FRAC"), 0.45),
            requote_threshold_bps=_as_float(os.getenv("MM_REQUOTE_BPS"), 6.0),
            level_spacing_bps=_as_float(os.getenv("MM_LEVEL_SPACING_BPS"), 5.0),
        ),
    )
    _validate(cfg)
    return cfg


def _validate(cfg: BotConfig) -> None:
    if cfg.strategy not in {
        "market_maker",
        "grid",
        "volume_gen",
        "momentum",
        "smart_grid",
    }:
        raise ValueError(
            "strategy must be market_maker, grid, volume_gen, momentum, or smart_grid"
        )
    if cfg.market_source not in {"spot", "alpha"}:
        raise ValueError("market_source must be spot or alpha")
    if cfg.strategy == "grid":
        if cfg.grid.lower_price <= 0 or cfg.grid.upper_price <= 0:
            raise ValueError("grid prices must be positive")
        if cfg.grid.upper_price <= cfg.grid.lower_price:
            raise ValueError("upper_price must be greater than lower_price")
        if cfg.grid.levels < 2:
            raise ValueError("levels must be >= 2")
    if cfg.grid.order_size <= 0:
        raise ValueError("order_size must be positive")
    if cfg.volume_gen.max_spread_pct <= 0:
        raise ValueError("volume_gen max_spread_pct must be positive")
    if cfg.volume_gen.min_interval_sec < 1:
        raise ValueError("volume_gen min_interval_sec must be >= 1")
    if cfg.risk.max_position <= 0:
        raise ValueError("max_position must be positive")
    if not cfg.paper and (not cfg.api_key or not cfg.api_secret):
        raise ValueError("live mode requires BINANCE_API_KEY and BINANCE_API_SECRET")
