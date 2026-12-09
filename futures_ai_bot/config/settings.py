"""Step 1 locked settings — USDT-M Futures only, paper by default.

Roadmap: docs/futures-ai-trading-roadmap.md (Project store).
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return int(raw)


@dataclass(frozen=True)
class FuturesSettings:
    """Conservative small-account Futures defaults. Not a profit guarantee."""

    project_name: str = "Professional Binance USDT-M Futures AI Bot"
    exchange: str = "binance"
    market_type: str = "futures"  # locked: futures only
    trading_mode: str = "paper"  # paper|simulation|backtest|live(blocked until unlock)

    # Universe
    quote_asset: str = "USDT"
    universe_size: int = 100
    # Dashboard auto-watchlist = top N USDT-M by 24h quote volume
    dashboard_watchlist_size: int = 100
    min_quote_volume_24h: float = 1_000_000.0

    # Sizing — fee ∝ notional (margin×leverage), not win rate.
    # Default $5 × 5x ≈ $25 notional keeps absolute fees low with up to 5 concurrent.
    margin_per_trade_usdt: float = 5.0
    default_leverage: int = 5
    max_leverage: int = 10
    max_position_notional_usdt: float = 25.0
    margin_type: str = "CROSSED"
    position_mode: str = "ONE_WAY"
    max_simultaneous_positions: int = 5

    # Direction + signal floor
    allow_long: bool = True
    allow_short: bool = True
    min_signal_score: float = 80.0
    preferred_strong_score: float = 85.0
    signal_max_age_sec: int = 60

    # Primary path: smart lean pullback | vbr stacked | legacy regression
    signal_strategy: str = "smart"  # smart|vbr|regression
    # Smart pullback knobs (SIGNAL_STRATEGY=smart)
    smart_trend_tf: str = "15m"
    smart_ema_len: int = 21
    smart_zone_pct: float = 0.55
    smart_min_pull_atr: float = 0.30
    smart_signal_max_age_sec: int = 90
    smart_rsi_hot: float = 72.0
    smart_rsi_cold: float = 28.0
    vbr_structure_timeframe: str = "1h"
    vbr_confirm_timeframe: str = "1h"
    vbr_htf_timeframe: str = "1h"
    vbr_pivot_n: int = 5
    vbr_level_lookback: int = 40
    vbr_volume_mult: float = 1.5
    vbr_zone_atr_k: float = 0.2
    vbr_max_wait_bars: int = 12
    vbr_late_pump_atr: float = 0.25  # tighter: far past HH/LL = miss (was 0.5)
    vbr_min_break_atr: float = 0.1
    # After breakout: ATR pad for zone math (hard place band is max_chase_pct)
    vbr_entry_zone_atr: float = 0.45
    # Legacy place-band % (unused when vbr_require_place_band=False)
    vbr_max_chase_pct: float = 0.05
    # False = 1m confirm places immediately (no ±0.05% wait)
    vbr_require_place_band: bool = False
    # Clean LVL: wider pivot + extreme swing with ATR prominence (not mid-trend tick)
    vbr_min_swing_atr: float = 1.0
    vbr_level_mode: str = "extreme"  # extreme|latest
    # Same-TF HTF is redundant when structure/confirm/htf are all 1h
    vbr_require_htf: bool = False
    # Place filter: 15m ∧ 30m sticky structure trend (HH/HL·LL/LH; flip only on strong BOS)
    vbr_require_mtf_trend: bool = True
    vbr_trend_tf_a: str = "15m"
    vbr_trend_tf_b: str = "30m"
    vbr_trend_mode: str = "structure"  # structure|ema
    vbr_trend_ema_len: int = 50
    vbr_trend_slope_bars: int = 5
    vbr_trend_pivot_n: int = 3
    vbr_trend_min_break_pct: float = 0.15  # % beyond swing to flip (anti-whipsaw)
    # Invert live signal/place side: analysis BUY → place SELL (fade); SL%/TP% unchanged
    # Default OFF for human pullback trend-follow (enable via INVERT_SIGNAL_SIDE=1)
    invert_signal_side: bool = False
    # Human-style: trend → level → pullback → 1m confirm (no tip-chase break entry)
    vbr_human_entry: bool = True
    vbr_human_zone_pct: float = 0.8  # mark must be within this % of HH/LL
    vbr_human_pullback_atr: float = 0.35  # min pull from local extreme
    vbr_human_lookback: int = 24
    # Don't buy the tip: max overrun past HH/LL + 5m exhaustion / cool-down
    vbr_require_anti_chase: bool = True
    vbr_max_extension_pct: float = 0.25  # block BUY if mark > HH*(1+0.25%)
    vbr_range_lookback: int = 20
    vbr_range_extreme_pct: float = 15.0  # top/bottom % of 5m range blocked
    vbr_rsi_hot: float = 70.0
    vbr_rsi_cold: float = 30.0
    # False = place with fixed STOP_LOSS_PCT / TAKE_PROFIT_PCT (user: 0.7% / 1.2%)
    vbr_structure_exits: bool = False
    # CHoCH totally off (env kept for rollback only)
    vbr_require_choch: bool = False
    vbr_choch_max_age_sec: int = 72 * 3600
    # Strong-break entry: forming break candle only (HH/LL gate)
    vbr_allow_break_entry: bool = True
    # Retouch/retest place — ON with 1m strong-candle confirm
    vbr_allow_retest_entry: bool = True
    vbr_break_entry_max_age_bars: int = 0  # unused when same-candle-only; kept for env compat
    vbr_break_sl_atr: float = 0.15  # pad beyond break level
    vbr_max_risk_atr: float = 0.75  # ATR clamp (also capped by $ risk below)
    # Target $ stop risk on $6×5x (~$30) book — user wants ~$0.50–$0.60
    vbr_max_risk_usdt: float = 0.55
    # Place/Live only on break of prior HH (BUY) or prior LL (SELL); chart uses same labels
    vbr_require_hh_ll: bool = True
    # Entry trigger TF: strong 1m candle for break + retouch
    vbr_require_1m_entry: bool = True
    vbr_entry_confirm_tf: str = "1m"
    vbr_retouch_confirm_tf: str = "1m"
    vbr_1m_body_frac: float = 0.55  # body/range for strong break confirm
    vbr_retouch_body_frac: float = 0.45  # softer bounce-back 1m candle
    vbr_retouch_touch_pct: float = 0.4  # % around HH/LL for bounce *tag* (detect only)

    # Dynamic exits (VIP trail): BE @ 1R then ATR/Chandelier when strong
    trail_exits_enabled: bool = True
    trail_be_at_r: float = 1.0
    trail_be_buffer_r: float = 0.05
    trail_stretch_atr: float = 1.25
    trail_atr_mult: float = 2.75
    trail_min_sl_move_pct: float = 0.08
    trail_amend_cooldown_sec: int = 75
    trail_extend_tp: bool = True

    # Legacy Reg knobs (unused when signal_strategy=vbr)
    direction_timeframe: str = "15m"
    confirmation_timeframe: str = "5m"
    mid_timeframe: str = "15m"
    regression_timeframe: str = "1h"
    regression_confirm_timeframe: str = "4h"
    regression_confirm_window_sec: int = 0
    htf_1h_timeframe: str = "1h"
    htf_2h_timeframe: str = "2h"
    htf_4h_timeframe: str = "4h"
    require_htf_align: bool = False
    require_regression_mtf_agree: bool = False
    regression_confirm_mode: str = "zone"
    require_structure_align: bool = False
    structure_pivot_n: int = 3
    structure_min_break_pct: float = 0.0008
    structure_bos_max_age_bars: int = 24

    require_triple_align: bool = False
    regression_lookback: int = 40
    regression_upper_deviation: float = 2.0
    regression_lower_deviation: float = 2.0
    regression_min_pearson_abs: float = 0.25

    require_stochastic_confirm: bool = False
    stochastic_timeframe: str = "30m"
    stoch_k_length: int = 10
    stoch_k_smooth: int = 4
    stoch_d_smooth: int = 4

    require_volume_spike: bool = False
    min_volume_ratio: float = 1.5

    # Legacy Reg cool-down (off for VBR — retest/late-pump replace it)
    require_anti_chase: bool = False
    anti_chase_atr_length: int = 14
    anti_chase_atr_stretch: float = 1.75
    anti_chase_adverse_atr_stretch: float = 1.25
    anti_chase_consecutive_bars: int = 3
    anti_chase_volume_climax_mult: float = 2.0
    anti_chase_rsi_length: int = 14
    anti_chase_rsi_hot: float = 65.0
    anti_chase_rsi_cold: float = 35.0
    anti_chase_rsi_cool_buy_max: float = 50.0
    anti_chase_rsi_cool_sell_min: float = 50.0
    anti_chase_pullback_atr: float = 0.5
    anti_chase_near_base_atr: float = 1.0
    anti_chase_near_extreme_atr: float = 0.75
    anti_chase_lookback: int = 12

    # Protective exits — fixed % when VBR_STRUCTURE_EXITS=0
    stop_loss_pct: float = 0.7
    take_profit_pct: float = 1.2
    use_fixed_take_profit: bool = True
    smart_sl_tp: bool = False
    max_sl_usd: float = 1.0
    rr_tp: float = 1.0  # unused when fixed % exits on
    smart_sl_atr_buffer: float = 0.25
    smart_sl_atr_length: int = 14
    smart_sl_swing_lookback: int = 12
    smart_sl_max_clamp_ratio: float = 2.0
    hard_one_place_per_signal: bool = True
    exit_on_opposite_signal: bool = True

    # Capital protection stubs (wired fully in Step 5)
    risk_per_trade_pct: float = 0.25
    max_daily_loss_pct: float = 1.0
    max_weekly_loss_pct: float = 2.5
    max_drawdown_pct: float = 5.0
    max_consecutive_losses: int = 3

    # Arming — live requires explicit unlock after paper gates
    futures_live_enabled: bool = False
    paper_limits_validated_for_live: bool = False
    block_spot_orders: bool = True
    allow_withdraw: bool = False

    honesty_note: str = (
        "No profitability promise. Design for fee-net expectancy, profit factor, "
        "and drawdown — not win rate alone. Wallet equity ≠ trading PnL when deposits exist."
    )
    extra: dict[str, Any] = field(default_factory=dict)

    def notional_usdt(self) -> float:
        """Margin × leverage, capped by max_position_notional_usdt."""
        raw = float(self.margin_per_trade_usdt) * float(self.default_leverage)
        return min(raw, float(self.max_position_notional_usdt))

    def live_armed(self) -> bool:
        """True only when live mode + explicit futures live flag + paper validated."""
        return (
            self.trading_mode == "live"
            and self.futures_live_enabled
            and self.paper_limits_validated_for_live
        )

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["notional_usdt"] = self.notional_usdt()
        d["live_armed"] = self.live_armed()
        d["section"] = "futures_ai_step1"
        return d

    def validate(self) -> None:
        mt = self.market_type.strip().lower()
        if mt not in {"futures", "usdtm", "perp", "perpetual", "fapi"}:
            raise ValueError(
                "Futures-only bot: market_type must be futures "
                f"(got {self.market_type!r}; spot live is rejected)"
            )
        if self.exchange.strip().lower() != "binance":
            raise ValueError("exchange must be binance")
        if self.trading_mode not in {"paper", "simulation", "backtest", "live"}:
            raise ValueError("trading_mode must be paper|simulation|backtest|live")
        if self.margin_type.upper() not in {"CROSSED", "ISOLATED"}:
            raise ValueError("margin_type must be CROSSED or ISOLATED")
        if self.default_leverage < 1 or self.default_leverage > self.max_leverage:
            raise ValueError("default_leverage out of bounds")
        if self.max_leverage > 10:
            raise ValueError("max_leverage hard cap is 10x for this rebuild")
        if self.margin_per_trade_usdt <= 0:
            raise ValueError("margin_per_trade_usdt must be positive")
        if self.max_position_notional_usdt <= 0:
            raise ValueError("max_position_notional_usdt must be positive")
        if self.min_signal_score < 80.0:
            raise ValueError("min_signal_score must be >= 80")
        if self.universe_size < 1 or self.universe_size > 300:
            raise ValueError("universe_size must be 1..300")
        if not self.block_spot_orders:
            raise ValueError("block_spot_orders must remain True (spot live removed)")
        if self.allow_withdraw:
            raise ValueError("allow_withdraw must remain False")
        if self.trading_mode == "live" and not self.futures_live_enabled:
            raise ValueError("live trading_mode requires FUTURES_LIVE_ENABLED=1")
        if self.trading_mode == "live" and not self.paper_limits_validated_for_live:
            raise ValueError("live requires PAPER_LIMITS_VALIDATED_FOR_LIVE=1 after paper gates")
        if self.live_armed() and self.trading_mode != "live":
            raise ValueError("internal arming inconsistency")
        strategy = (self.signal_strategy or "smart").strip().lower()
        if strategy not in {"smart", "vbr", "regression"}:
            raise ValueError("signal_strategy must be smart|vbr|regression")
        # Reg path still requires anti-chase; VBR uses retest + late-pump instead
        if strategy == "regression" and not self.require_anti_chase:
            raise ValueError("require_anti_chase must remain True for regression strategy")
        mode = (self.regression_confirm_mode or "zone").strip().lower()
        if mode not in {"zone", "break"}:
            raise ValueError("regression_confirm_mode must be zone|break")


def load_settings() -> FuturesSettings:
    """Load settings from env with locked Futures defaults."""
    market_type = (os.getenv("MARKET_TYPE") or os.getenv("TRADE_MARKET") or "futures").strip().lower()
    mode = (os.getenv("TRADING_MODE") or os.getenv("MODE") or "paper").strip().lower()
    if mode in {"sim", "simulation"}:
        mode = "simulation"
    elif mode in {"live", "real"}:
        mode = "live"
    elif mode == "backtest":
        mode = "backtest"
    else:
        mode = "paper"

    # Fee-aware default: $5 margin × 5x. Smaller margin ⇒ lower absolute commission;
    # fee rate vs TP/SL % is unchanged by size — churn still dominates fee bleed.
    margin = _env_float("FUTURES_MARGIN_PER_TRADE_USDT", 5.0)
    leverage = max(1, min(10, _env_int("FUTURES_LEVERAGE", 5)))
    max_lev = max(leverage, min(10, _env_int("FUTURES_MAX_LEVERAGE", 10)))
    leverage = min(leverage, max_lev)

    explicit_notional = (os.getenv("FUTURES_MAX_POSITION_USDT") or "").strip()
    if explicit_notional:
        notional = float(explicit_notional)
    else:
        notional = float(margin) * float(leverage)

    margin_type = (os.getenv("FUTURES_MARGIN_TYPE") or "CROSSED").strip().upper()
    strategy = (os.getenv("SIGNAL_STRATEGY") or "smart").strip().lower() or "smart"
    if strategy not in {"smart", "vbr", "regression"}:
        strategy = "smart"
    is_vbr = strategy == "vbr"
    settings = FuturesSettings(
        market_type=market_type,
        trading_mode=mode,
        universe_size=min(300, max(1, _env_int("FUTURES_UNIVERSE_SIZE", 40))),
        dashboard_watchlist_size=min(
            300, max(5, _env_int("DASHBOARD_WATCHLIST_SIZE", 40))
        ),
        min_quote_volume_24h=_env_float("FUTURES_MIN_QUOTE_VOLUME_24H", 1_000_000.0),
        margin_per_trade_usdt=margin,
        default_leverage=leverage,
        max_leverage=max_lev,
        max_position_notional_usdt=notional,
        margin_type=margin_type if margin_type in {"CROSSED", "ISOLATED"} else "CROSSED",
        max_simultaneous_positions=max(
            1, min(10, _env_int("FUTURES_MAX_POSITIONS", 5))
        ),
        allow_long=_env_bool("FUTURES_ALLOW_LONG", True),
        allow_short=_env_bool("FUTURES_ALLOW_SHORT", True),
        min_signal_score=max(80.0, _env_float("SIGNAL_QUALIFIED_MIN", 80.0)),
        preferred_strong_score=_env_float("SIGNAL_STRONG_MIN", 85.0),
        signal_max_age_sec=_env_int(
            "SIGNAL_MAX_AGE_SEC", 90 if strategy == "smart" else 60
        ),
        signal_strategy=strategy,
        smart_trend_tf=(os.getenv("SMART_TREND_TF") or "15m").strip() or "15m",
        smart_ema_len=max(8, min(50, _env_int("SMART_EMA_LEN", 21))),
        smart_zone_pct=max(0.15, min(2.0, _env_float("SMART_ZONE_PCT", 0.55))),
        smart_min_pull_atr=max(
            0.1, min(2.0, _env_float("SMART_MIN_PULL_ATR", 0.30))
        ),
        smart_signal_max_age_sec=max(
            30, min(300, _env_int("SMART_SIGNAL_MAX_AGE_SEC", 90))
        ),
        smart_rsi_hot=max(55.0, min(90.0, _env_float("SMART_RSI_HOT", 72.0))),
        smart_rsi_cold=max(10.0, min(45.0, _env_float("SMART_RSI_COLD", 28.0))),
        vbr_structure_timeframe=(os.getenv("VBR_STRUCTURE_TF") or "1h").strip(),
        vbr_confirm_timeframe=(os.getenv("VBR_CONFIRM_TF") or "1h").strip(),
        vbr_htf_timeframe=(os.getenv("VBR_HTF_TF") or "1h").strip(),
        vbr_pivot_n=max(2, _env_int("VBR_PIVOT_N", 5)),
        vbr_level_lookback=max(10, _env_int("VBR_LEVEL_LOOKBACK", 40)),
        vbr_volume_mult=max(1.0, _env_float("VBR_VOLUME_MULT", 1.5)),
        vbr_zone_atr_k=max(0.05, _env_float("VBR_ZONE_ATR_K", 0.2)),
        vbr_max_wait_bars=max(3, _env_int("VBR_MAX_WAIT_BARS", 12)),
        vbr_late_pump_atr=max(0.1, _env_float("VBR_LATE_PUMP_ATR", 0.25)),
        vbr_min_break_atr=max(0.0, _env_float("VBR_MIN_BREAK_ATR", 0.1)),
        vbr_entry_zone_atr=max(0.15, _env_float("VBR_ENTRY_ZONE_ATR", 0.45)),
        vbr_max_chase_pct=max(0.0, min(5.0, _env_float("VBR_MAX_CHASE_PCT", 0.05))),
        # Default OFF — 1m confirm → instant place (user: remove ±0.05% wait)
        vbr_require_place_band=_env_bool("VBR_REQUIRE_PLACE_BAND", False),
        vbr_min_swing_atr=max(0.0, _env_float("VBR_MIN_SWING_ATR", 1.0)),
        vbr_level_mode=(os.getenv("VBR_LEVEL_MODE") or "extreme").strip().lower() or "extreme",
        vbr_require_htf=_env_bool("VBR_REQUIRE_HTF", False),
        vbr_require_mtf_trend=_env_bool("VBR_REQUIRE_MTF_TREND", True),
        vbr_trend_tf_a=(os.getenv("VBR_TREND_TF_A") or "15m").strip() or "15m",
        vbr_trend_tf_b=(os.getenv("VBR_TREND_TF_B") or "30m").strip() or "30m",
        vbr_trend_mode=(
            (os.getenv("VBR_TREND_MODE") or "structure").strip().lower() or "structure"
        ),
        vbr_trend_ema_len=max(10, min(200, _env_int("VBR_TREND_EMA_LEN", 50))),
        vbr_trend_slope_bars=max(2, min(20, _env_int("VBR_TREND_SLOPE_BARS", 5))),
        vbr_trend_pivot_n=max(2, min(8, _env_int("VBR_TREND_PIVOT_N", 3))),
        vbr_trend_min_break_pct=max(
            0.0, min(2.0, _env_float("VBR_TREND_MIN_BREAK_PCT", 0.15))
        ),
        invert_signal_side=_env_bool("INVERT_SIGNAL_SIDE", False),
        vbr_human_entry=_env_bool("VBR_HUMAN_ENTRY", True),
        vbr_human_zone_pct=max(
            0.1, min(2.0, _env_float("VBR_HUMAN_ZONE_PCT", 0.8))
        ),
        vbr_human_pullback_atr=max(
            0.1, min(2.0, _env_float("VBR_HUMAN_PULLBACK_ATR", 0.35))
        ),
        vbr_human_lookback=max(8, min(60, _env_int("VBR_HUMAN_LOOKBACK", 24))),
        vbr_require_anti_chase=_env_bool("VBR_REQUIRE_ANTI_CHASE", True),
        vbr_max_extension_pct=max(
            0.05, min(2.0, _env_float("VBR_MAX_EXTENSION_PCT", 0.25))
        ),
        vbr_range_lookback=max(8, min(60, _env_int("VBR_RANGE_LOOKBACK", 20))),
        vbr_range_extreme_pct=max(
            5.0, min(40.0, _env_float("VBR_RANGE_EXTREME_PCT", 15.0))
        ),
        vbr_rsi_hot=max(55.0, min(90.0, _env_float("VBR_RSI_HOT", 70.0))),
        vbr_rsi_cold=max(10.0, min(45.0, _env_float("VBR_RSI_COLD", 30.0))),
        vbr_structure_exits=_env_bool("VBR_STRUCTURE_EXITS", False),
        vbr_require_choch=_env_bool("VBR_REQUIRE_CHOCH", False),
        vbr_choch_max_age_sec=max(3600, _env_int("VBR_CHOCH_MAX_AGE_SEC", 72 * 3600)),
        vbr_allow_break_entry=_env_bool("VBR_ALLOW_BREAK_ENTRY", True),
        vbr_allow_retest_entry=_env_bool("VBR_ALLOW_RETEST_ENTRY", True),
        vbr_break_entry_max_age_bars=max(0, _env_int("VBR_BREAK_ENTRY_MAX_AGE_BARS", 0)),
        vbr_break_sl_atr=max(0.05, _env_float("VBR_BREAK_SL_ATR", 0.15)),
        vbr_max_risk_atr=max(0.25, _env_float("VBR_MAX_RISK_ATR", 0.75)),
        vbr_max_risk_usdt=max(0.2, _env_float("VBR_MAX_RISK_USDT", 0.55)),
        vbr_require_hh_ll=_env_bool("VBR_REQUIRE_HH_LL", True),
        vbr_require_1m_entry=_env_bool("VBR_REQUIRE_1M_ENTRY", True),
        vbr_entry_confirm_tf=(os.getenv("VBR_ENTRY_CONFIRM_TF") or "1m").strip() or "1m",
        vbr_retouch_confirm_tf=(os.getenv("VBR_RETOUCH_CONFIRM_TF") or "1m").strip() or "1m",
        vbr_1m_body_frac=min(0.95, max(0.35, _env_float("VBR_1M_BODY_FRAC", 0.55))),
        vbr_retouch_body_frac=min(0.95, max(0.30, _env_float("VBR_RETOUCH_BODY_FRAC", 0.45))),
        vbr_retouch_touch_pct=max(0.15, min(1.5, _env_float("VBR_RETOUCH_TOUCH_PCT", 0.4))),
        trail_exits_enabled=_env_bool("TRAIL_EXITS_ENABLED", True),
        trail_be_at_r=max(0.5, _env_float("TRAIL_BE_AT_R", 1.0)),
        trail_be_buffer_r=max(0.0, _env_float("TRAIL_BE_BUFFER_R", 0.05)),
        trail_stretch_atr=max(0.5, _env_float("TRAIL_STRETCH_ATR", 1.25)),
        trail_atr_mult=max(1.0, _env_float("TRAIL_ATR_MULT", 2.75)),
        trail_min_sl_move_pct=max(0.01, _env_float("TRAIL_MIN_SL_MOVE_PCT", 0.08)),
        trail_amend_cooldown_sec=max(30, _env_int("TRAIL_AMEND_COOLDOWN_SEC", 75)),
        trail_extend_tp=_env_bool("TRAIL_EXTEND_TP", True),
        direction_timeframe=(os.getenv("MTF_DIRECTION_TIMEFRAME") or ("15m" if is_vbr else "1h")).strip(),
        confirmation_timeframe=(os.getenv("MTF_CONFIRM_TIMEFRAME") or ("5m" if is_vbr else "1h")).strip(),
        mid_timeframe=(os.getenv("MTF_MID_TIMEFRAME") or ("15m" if is_vbr else "1h")).strip(),
        regression_timeframe=(os.getenv("REGRESSION_TIMEFRAME") or "1h").strip(),
        regression_confirm_timeframe=(os.getenv("REGRESSION_CONFIRM_TIMEFRAME") or "4h").strip(),
        regression_confirm_window_sec=max(
            0, _env_int("REGRESSION_CONFIRM_WINDOW_SEC", 0)
        ),
        htf_1h_timeframe=(os.getenv("MTF_1H_TIMEFRAME") or "1h").strip(),
        htf_2h_timeframe=(os.getenv("MTF_2H_TIMEFRAME") or "2h").strip(),
        htf_4h_timeframe=(os.getenv("MTF_4H_TIMEFRAME") or "4h").strip(),
        require_htf_align=_env_bool("REQUIRE_HTF_ALIGN", False),
        require_regression_mtf_agree=_env_bool(
            "REQUIRE_REGRESSION_MTF_AGREE", False if is_vbr else True
        ),
        regression_confirm_mode=(
            os.getenv("REGRESSION_CONFIRM_MODE") or "zone"
        ).strip().lower()
        or "zone",
        require_structure_align=_env_bool("REQUIRE_STRUCTURE_ALIGN", False),
        structure_pivot_n=max(2, _env_int("STRUCTURE_PIVOT_N", 3 if is_vbr else 5)),
        structure_min_break_pct=max(0.0, _env_float("STRUCTURE_MIN_BREAK_PCT", 0.0008)),
        structure_bos_max_age_bars=max(3, _env_int("STRUCTURE_BOS_MAX_AGE_BARS", 24)),
        require_triple_align=_env_bool("REQUIRE_TRIPLE_ALIGN", False),
        regression_lookback=_env_int("REGRESSION_LOOKBACK", 40),
        regression_upper_deviation=_env_float("REGRESSION_UPPER_DEV", 2.0),
        regression_lower_deviation=_env_float("REGRESSION_LOWER_DEV", 2.0),
        regression_min_pearson_abs=_env_float("REGRESSION_MIN_PEARSON", 0.25),
        require_stochastic_confirm=_env_bool(
            "REQUIRE_STOCHASTIC_CONFIRM", False if is_vbr else True
        ),
        stochastic_timeframe=(os.getenv("STOCHASTIC_TIMEFRAME") or "30m").strip(),
        stoch_k_length=max(1, _env_int("STOCH_K_LENGTH", 10)),
        stoch_k_smooth=max(1, _env_int("STOCH_K_SMOOTH", 4)),
        stoch_d_smooth=max(1, _env_int("STOCH_D_SMOOTH", 4)),
        require_volume_spike=_env_bool("FUTURES_REQUIRE_VOLUME_SPIKE", False),
        min_volume_ratio=_env_float("FUTURES_MIN_VOLUME_RATIO", 1.5),
        require_anti_chase=(
            True
            if not is_vbr
            else _env_bool("REQUIRE_ANTI_CHASE", False)
        ),
        anti_chase_atr_length=max(5, _env_int("ANTI_CHASE_ATR_LENGTH", 14)),
        anti_chase_atr_stretch=max(0.5, _env_float("ANTI_CHASE_ATR_STRETCH", 1.75)),
        anti_chase_adverse_atr_stretch=max(
            0.5, _env_float("ANTI_CHASE_ADVERSE_ATR_STRETCH", 1.25)
        ),
        anti_chase_consecutive_bars=max(2, _env_int("ANTI_CHASE_CONSECUTIVE_BARS", 3)),
        anti_chase_volume_climax_mult=max(
            1.2, _env_float("ANTI_CHASE_VOLUME_CLIMAX_MULT", 2.0)
        ),
        anti_chase_rsi_length=max(5, _env_int("ANTI_CHASE_RSI_LENGTH", 14)),
        anti_chase_rsi_hot=_env_float("ANTI_CHASE_RSI_HOT", 65.0),
        anti_chase_rsi_cold=_env_float("ANTI_CHASE_RSI_COLD", 35.0),
        anti_chase_rsi_cool_buy_max=_env_float("ANTI_CHASE_RSI_COOL_BUY_MAX", 50.0),
        anti_chase_rsi_cool_sell_min=_env_float("ANTI_CHASE_RSI_COOL_SELL_MIN", 50.0),
        anti_chase_pullback_atr=max(0.1, _env_float("ANTI_CHASE_PULLBACK_ATR", 0.5)),
        anti_chase_near_base_atr=max(0.2, _env_float("ANTI_CHASE_NEAR_BASE_ATR", 1.0)),
        anti_chase_near_extreme_atr=max(
            0.2, _env_float("ANTI_CHASE_NEAR_EXTREME_ATR", 0.75)
        ),
        anti_chase_lookback=max(6, _env_int("ANTI_CHASE_LOOKBACK", 12)),
        stop_loss_pct=_env_float("STOP_LOSS_PCT", 0.7),
        take_profit_pct=_env_float("TAKE_PROFIT_PCT", 1.2),
        use_fixed_take_profit=_env_bool("USE_FIXED_TAKE_PROFIT", True),
        smart_sl_tp=_env_bool("SMART_SL_TP", False),
        max_sl_usd=max(0.01, _env_float("MAX_SL_USD", 1.0)),
        rr_tp=max(0.5, _env_float("RR_TP", 1.0)),
        smart_sl_atr_buffer=max(0.0, _env_float("SMART_SL_ATR_BUFFER", 0.25)),
        smart_sl_atr_length=max(5, _env_int("SMART_SL_ATR_LENGTH", 14)),
        smart_sl_swing_lookback=max(3, _env_int("SMART_SL_SWING_LOOKBACK", 12)),
        smart_sl_max_clamp_ratio=max(1.0, _env_float("SMART_SL_MAX_CLAMP_RATIO", 2.0)),
        hard_one_place_per_signal=_env_bool("HARD_ONE_PLACE_PER_SIGNAL", True),
        exit_on_opposite_signal=_env_bool("EXIT_ON_OPPOSITE_SIGNAL", True),
        risk_per_trade_pct=_env_float("RISK_PER_TRADE_PCT", 0.25),
        max_daily_loss_pct=_env_float("MAX_DAILY_LOSS_PCT", 1.0),
        max_weekly_loss_pct=_env_float("MAX_WEEKLY_LOSS_PCT", 2.5),
        max_drawdown_pct=_env_float("MAX_DRAWDOWN_PCT", 5.0),
        max_consecutive_losses=_env_int("MAX_CONSECUTIVE_LOSSES", 3),
        futures_live_enabled=_env_bool("FUTURES_LIVE_ENABLED", False),
        paper_limits_validated_for_live=_env_bool("PAPER_LIMITS_VALIDATED_FOR_LIVE", False),
        block_spot_orders=True,
        allow_withdraw=False,
    )
    settings.validate()
    return settings
