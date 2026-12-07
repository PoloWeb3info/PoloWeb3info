"""Phase 1–2 config for Volume Breakout Top 100 upgrade path."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


PRIMARY_STRATEGY_ID = "strategy_c_volume_breakout_retest"

# Secondary strategies stay off until they re-earn enablement (Phase 3+).
SHADOW_STRATEGY_IDS: tuple[str, ...] = (
    "strategy_a_ema_rsi_pullback",
    "strategy_b_regression_channel_reclaim",
    "strategy_d_bollinger_mean_reversion",
)


@dataclass
class VolumeBreakoutTop100Config:
    """Upgrade-path defaults — paper first; live stays gated."""

    enabled: bool = True
    mode_name: str = "volume_breakout_top100"
    # PRD: paper-first for this upgrade path (does not auto-flip existing live deploy).
    paper_trading_required: bool = True
    force_paper_on_activate: bool = True
    universe_size: int = 100
    max_simultaneous_positions: int = 2
    max_position_usdt: float = 100.0
    min_strong_signal_score: float = 85.0
    min_route_score: float = 80.0
    volume_ma_bars: int = 20
    # 0 = disabled hard volume-ratio gate (user: 1.5× blocked good pairs / favored dead volume).
    min_volume_ratio: float = 0.0
    # Hard floor: 24h USDT quote volume — no trade below $1M (illiquid junk).
    min_quote_volume_24h: float = 1_000_000.0
    max_spread_bps: float = 50.0  # alt pumps often 40–50 bps; absurd reject separate
    # Scan visibility vs entry chase: real pumps often print 12–25% 24h before retest.
    max_scan_change_24h_pct: float = 28.0  # keep visible in rank/route
    max_entry_change_24h_pct: float = 12.0  # soft late flag without volume/structure
    max_chase_change_24h_pct: float = 22.0  # absolute hard reject (parabolic)
    require_btc_not_weak: bool = True
    btc_weak_change_pct: float = -2.0
    tp1_rr: float = 1.5
    tp2_rr: float = 2.5
    partial_take_fraction: float = 0.5
    stop_mode: str = "swing_low_based"
    primary_strategy_id: str = PRIMARY_STRATEGY_ID
    disable_secondary_strategies: bool = True
    deep_scan_top_n: int = 40
    note: str = (
        "Paper-first Top 100 VBR path. Live unlock only after Phase 4 gates + explicit user approval. "
        "No profitability promise; evaluate expectancy/PF/DD after fees."
    )
    updated_at: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["spot_only"] = True
        d["llm_may_not_submit_orders"] = True
        d["live_gated"] = True
        return d


def _paths() -> Path:
    raw = (
        os.getenv("VBR_TOP100_CONFIG_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    return Path(raw).resolve().parent / "volume_breakout_top100.json"


def load_vbr_config() -> VolumeBreakoutTop100Config:
    path = _paths()
    base = VolumeBreakoutTop100Config()
    # Env overrides (deployment / compose)
    base.universe_size = int(os.getenv("VBR_UNIVERSE_SIZE") or base.universe_size)
    base.max_simultaneous_positions = int(
        os.getenv("VBR_MAX_POSITIONS") or os.getenv("MAX_SIMULTANEOUS_POSITIONS") or base.max_simultaneous_positions
    )
    base.max_position_usdt = float(
        os.getenv("VBR_MAX_POSITION_USDT")
        or os.getenv("LIVE_MAX_POSITION_USDT")
        or base.max_position_usdt
    )
    base.min_strong_signal_score = float(os.getenv("VBR_STRONG_SIGNAL_MIN") or base.min_strong_signal_score)
    base.min_volume_ratio = float(os.getenv("VBR_MIN_VOLUME_RATIO") or base.min_volume_ratio)
    base.min_quote_volume_24h = float(
        os.getenv("VBR_MIN_QUOTE_VOLUME_24H")
        or os.getenv("MIN_QUOTE_VOLUME_24H")
        or base.min_quote_volume_24h
    )
    base.max_spread_bps = float(
        os.getenv("VBR_MAX_SPREAD_BPS") or os.getenv("MAX_SPREAD_BPS") or base.max_spread_bps
    )
    base.max_scan_change_24h_pct = float(os.getenv("VBR_MAX_SCAN_CHANGE_24H") or base.max_scan_change_24h_pct)
    base.max_entry_change_24h_pct = float(
        os.getenv("VBR_MAX_ENTRY_CHANGE_24H") or os.getenv("VBR_MAX_CHANGE_24H") or base.max_entry_change_24h_pct
    )
    base.max_chase_change_24h_pct = float(os.getenv("VBR_MAX_CHASE_CHANGE_24H") or base.max_chase_change_24h_pct)
    base.min_route_score = float(os.getenv("VBR_MIN_ROUTE_SCORE") or base.min_route_score)
    base.paper_trading_required = (os.getenv("VBR_PAPER_FIRST") or "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not path.is_file():
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return base
    for k, v in raw.items():
        if k == "extra" and isinstance(v, dict):
            base.extra = {**base.extra, **v}
        elif hasattr(base, k) and k != "extra":
            setattr(base, k, v)
    # Env wins over persisted JSON for live liquidity / chase knobs.
    if os.getenv("VBR_MIN_QUOTE_VOLUME_24H") or os.getenv("MIN_QUOTE_VOLUME_24H"):
        base.min_quote_volume_24h = float(
            os.getenv("VBR_MIN_QUOTE_VOLUME_24H") or os.getenv("MIN_QUOTE_VOLUME_24H") or base.min_quote_volume_24h
        )
    if os.getenv("VBR_MIN_VOLUME_RATIO") is not None and os.getenv("VBR_MIN_VOLUME_RATIO") != "":
        base.min_volume_ratio = float(os.getenv("VBR_MIN_VOLUME_RATIO") or 0)
    if os.getenv("VBR_MAX_POSITIONS") or os.getenv("MAX_SIMULTANEOUS_POSITIONS"):
        base.max_simultaneous_positions = int(
            os.getenv("VBR_MAX_POSITIONS") or os.getenv("MAX_SIMULTANEOUS_POSITIONS") or base.max_simultaneous_positions
        )
    return base


def save_vbr_config(cfg: VolumeBreakoutTop100Config) -> VolumeBreakoutTop100Config:
    path = _paths()
    path.parent.mkdir(parents=True, exist_ok=True)
    cfg.updated_at = time.time()
    path.write_text(json.dumps(cfg.as_dict(), indent=2, default=str), encoding="utf-8")
    return cfg


def apply_upgrade_path_defaults(*, activate: bool = True) -> dict[str, Any]:
    """Wire scanner + strategy + size caps for Phase 1–2. Does not place orders.

    When activate=True:
    - Top 100 universe
    - VBR primary enabled; secondaries disabled
    - max 2 positions, $100 cap
    - Prefer paper controls for this path (live remains gated by security engine)
    """
    from spot_ta_bot.modules import market_scanner as scanner
    from spot_ta_bot.modules import strategy_management as strat
    from spot_ta_bot.modules.strategy_controls import load_controls, record_action, save_controls

    cfg = load_vbr_config()
    if not activate:
        return {"ok": True, "activated": False, "config": cfg.as_dict()}

    cfg.enabled = True
    cfg.max_simultaneous_positions = 2
    cfg.max_position_usdt = min(float(cfg.max_position_usdt), 100.0)
    cfg.min_route_score = max(float(cfg.min_route_score), 80.0)
    cfg.universe_size = 100
    save_vbr_config(cfg)

    # Scanner: Top 100 by quote volume
    scanner.update_universe_settings(
        {
            "universe_sync_enabled": True,
            "max_universe_pairs": int(cfg.universe_size),
            "multi_pair_enabled": True,
            "min_scanner_score_for_route": float(cfg.min_route_score),
            "deep_scan_top_n": int(cfg.deep_scan_top_n),
            "max_entry_change_24h_pct": float(cfg.max_entry_change_24h_pct),
            "max_scan_change_24h_pct": float(cfg.max_scan_change_24h_pct),
        }
    )

    # Strategy catalog: C primary + priority; optionally disable A/B/D
    catalog = strat.load_strategies()
    strategies = catalog.get("strategies") or {}
    for sid, row in strategies.items():
        if sid == cfg.primary_strategy_id:
            row["enabled"] = True
            # Trade floor ≥80 (strong 85 remains preference in ranking, not a hard place gate).
            row["min_signal_score"] = max(80.0, float(cfg.min_route_score))
            row["indicator_parameters"] = {
                **(row.get("indicator_parameters") or {}),
                "min_volume_ratio": float(cfg.min_volume_ratio),
                "volume_ma_bars": int(cfg.volume_ma_bars),
                "max_extension_atr": 2.5,
                "retest_lookback_bars": 12,
                "max_spread_bps": float(cfg.max_spread_bps),
                "max_entry_change_24h_pct": float(cfg.max_entry_change_24h_pct),
                "max_chase_change_24h_pct": float(cfg.max_chase_change_24h_pct),
            }
            row["risk_reward"] = {
                **(row.get("risk_reward") or {}),
                "stop_loss_pct": float((row.get("risk_reward") or {}).get("stop_loss_pct") or 1.0),
                "take_profit_pct": float(cfg.tp2_rr),  # final target expressed as R proxy in % path
                "min_rr": float(cfg.tp1_rr),
                "tp1_rr": float(cfg.tp1_rr),
                "tp2_rr": float(cfg.tp2_rr),
                "partial_take_fraction": float(cfg.partial_take_fraction),
                "stop_mode": cfg.stop_mode,
            }
            row["timeframes"] = {
                "direction": "1h",
                "confirmation": "15m",
                "entry": "15m",
                "execution_optional": "5m",
            }
        elif cfg.disable_secondary_strategies and sid in SHADOW_STRATEGY_IDS:
            row["enabled"] = False
    catalog["strategies"] = strategies
    catalog["dedupe"] = {
        **(catalog.get("dedupe") or {}),
        "mode": "single_winner",
        "priority": [
            cfg.primary_strategy_id,
            *[s for s in strat.STRATEGY_IDS if s != cfg.primary_strategy_id],
        ],
        "note": "VBR primary for Top 100 upgrade path; secondaries shadow/off until re-validated.",
    }
    strat.save_strategies(catalog)

    # Controls: paper on; do not silently enable live
    ctrl = load_controls()
    if cfg.force_paper_on_activate or cfg.paper_trading_required:
        ctrl.paper_trading_enabled = True
        # Keep live_strategy_enabled as-is for existing deploy coexistence, but
        # the upgrade path itself documents paper-first validation.
        ctrl = record_action(
            ctrl,
            "vbr_top100_activate",
            "paper_first_upgrade_path;max_pos=2;size_usdt=50;universe=100",
        )
        save_controls(ctrl)

    return {
        "ok": True,
        "activated": True,
        "config": cfg.as_dict(),
        "scanner": scanner.load_config().as_dict(),
        "strategies": strat.catalog_summary(),
        "controls": ctrl.as_dict(),
        "live_note": (
            "Upgrade path is paper-first. Existing server live mode is separate; "
            "do not treat wallet deposits as edge. Live unlock requires Phase 4 gates + user approval."
        ),
    }
