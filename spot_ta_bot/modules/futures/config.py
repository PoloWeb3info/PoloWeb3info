"""Futures bot defaults — low leverage, Top 100 liquid USDT-M perps."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any


def market_type_is_futures() -> bool:
    raw = (os.getenv("MARKET_TYPE") or os.getenv("TRADE_MARKET") or "futures").strip().lower()
    return raw in {"futures", "usdtm", "perp", "perpetual", "fapi"}


@dataclass
class FuturesConfig:
    """Conservative small-equity futures defaults (not a profit guarantee)."""

    enabled: bool = True
    market_type: str = "futures"
    # Binance USDT-M perpetual
    quote_asset: str = "USDT"
    universe_size: int = 100
    min_quote_volume_24h: float = 1_000_000.0
    # User sizing: ~$3 margin @ 10x → ~$30 notional (Binance MIN_NOTIONAL often ≥$5).
    default_leverage: int = 10
    max_leverage: int = 10
    margin_type: str = "CROSSED"  # CROSSED | ISOLATED
    position_mode: str = "ONE_WAY"  # ONE_WAY | HEDGE
    # Margin budget per entry; notional = margin × leverage (capped by exchange min notional).
    margin_per_trade_usdt: float = 3.0
    # Notional per entry in USDT (derived from margin×lev unless env overrides)
    max_position_usdt: float = 30.0
    max_simultaneous_positions: int = 3
    # Signal TFs (same as profitable spot heuristics)
    direction_timeframe: str = "30m"
    confirmation_timeframe: str = "15m"
    min_signal_score: float = 80.0
    allow_short: bool = True
    allow_long: bool = True
    # Protective exits
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    # Hard safety
    block_spot_live_orders: bool = True
    require_api_futures_permission: bool = True
    # Separate from spot LIVE_TRADING_ENABLED — must be explicitly armed.
    futures_live_enabled: bool = False
    # Volume ≥1.5× is optional soft note unless require_volume_spike=True.
    require_volume_spike: bool = False
    min_volume_ratio: float = 1.5
    # RSI/EMA bands are soft notes unless require_rsi_ema=True.
    require_rsi_ema: bool = False
    note: str = (
        "USDT-M Top 100 futures path. Low leverage for small equity. "
        "Spot live placement disabled while MARKET_TYPE=futures. "
        "FUTURES_LIVE_ENABLED=1 places real futures orders. "
        "No profitability promise."
    )
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["section"] = "futures_usdtm_top100"
        return d


def load_futures_config() -> FuturesConfig:
    cfg = FuturesConfig()
    cfg.enabled = (os.getenv("FUTURES_ENABLED") or "1").strip().lower() in {"1", "true", "yes", "on"}
    cfg.market_type = "futures" if market_type_is_futures() else "spot"
    cfg.universe_size = int(os.getenv("FUTURES_UNIVERSE_SIZE") or cfg.universe_size)
    cfg.min_quote_volume_24h = float(
        os.getenv("FUTURES_MIN_QUOTE_VOLUME_24H")
        or os.getenv("VBR_MIN_QUOTE_VOLUME_24H")
        or cfg.min_quote_volume_24h
    )
    cfg.default_leverage = max(1, min(20, int(os.getenv("FUTURES_LEVERAGE") or cfg.default_leverage)))
    cfg.max_leverage = max(cfg.default_leverage, min(20, int(os.getenv("FUTURES_MAX_LEVERAGE") or cfg.max_leverage)))
    cfg.default_leverage = min(cfg.default_leverage, cfg.max_leverage)
    margin = (os.getenv("FUTURES_MARGIN_TYPE") or cfg.margin_type).strip().upper()
    cfg.margin_type = margin if margin in {"CROSSED", "ISOLATED"} else "CROSSED"
    cfg.margin_per_trade_usdt = float(
        os.getenv("FUTURES_MARGIN_PER_TRADE_USDT") or cfg.margin_per_trade_usdt
    )
    # Prefer explicit notional; else margin × leverage (e.g. $3 × 10x = $30).
    explicit_notional = (os.getenv("FUTURES_MAX_POSITION_USDT") or os.getenv("LIVE_MAX_POSITION_USDT") or "").strip()
    if explicit_notional:
        cfg.max_position_usdt = float(explicit_notional)
    else:
        cfg.max_position_usdt = float(cfg.margin_per_trade_usdt) * float(cfg.default_leverage)
    cfg.max_simultaneous_positions = int(
        os.getenv("FUTURES_MAX_POSITIONS") or os.getenv("VBR_MAX_POSITIONS") or cfg.max_simultaneous_positions
    )
    cfg.min_signal_score = float(os.getenv("SIGNAL_QUALIFIED_MIN") or cfg.min_signal_score)
    cfg.allow_short = (os.getenv("FUTURES_ALLOW_SHORT") or "1").strip().lower() in {"1", "true", "yes", "on"}
    cfg.allow_long = (os.getenv("FUTURES_ALLOW_LONG") or "1").strip().lower() in {"1", "true", "yes", "on"}
    cfg.stop_loss_pct = float(os.getenv("STOP_LOSS_PCT") or cfg.stop_loss_pct)
    cfg.take_profit_pct = float(os.getenv("TAKE_PROFIT_PCT") or cfg.take_profit_pct)
    cfg.block_spot_live_orders = True  # spot live removed entirely
    cfg.futures_live_enabled = (os.getenv("FUTURES_LIVE_ENABLED") or "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    cfg.require_volume_spike = (os.getenv("FUTURES_REQUIRE_VOLUME_SPIKE") or "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    cfg.min_volume_ratio = float(os.getenv("FUTURES_MIN_VOLUME_RATIO") or cfg.min_volume_ratio)
    cfg.require_rsi_ema = (os.getenv("FUTURES_REQUIRE_RSI_EMA") or "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    return cfg
