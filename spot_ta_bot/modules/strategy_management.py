"""PRD §10 — Strategy Management (A–D) with per-strategy controls and dedupe.

Strategies submit into the centralized Signal Engine (§9). At most one
primary BUY strategy wins per market event so duplicate orders are not opened.
"""

from __future__ import annotations

import json
import os
import time
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import FactorContribution, StrategySubmission

STRATEGY_IDS: tuple[str, ...] = (
    "strategy_a_ema_rsi_pullback",
    "strategy_b_regression_channel_reclaim",
    "strategy_c_volume_breakout_retest",
    "strategy_d_bollinger_mean_reversion",
)

STRATEGY_LABELS: dict[str, str] = {
    "strategy_a_ema_rsi_pullback": "Strategy A — EMA + RSI Pullback",
    "strategy_b_regression_channel_reclaim": "Strategy B — Regression Channel Reclaim",
    "strategy_c_volume_breakout_retest": "Strategy C — Volume Breakout and Retest",
    "strategy_d_bollinger_mean_reversion": "Strategy D — Bollinger Mean Reversion",
}

# Volume Breakout + Retest is primary for the Top 100 upgrade path.
STRATEGY_PRIORITY: tuple[str, ...] = (
    "strategy_c_volume_breakout_retest",
    "strategy_a_ema_rsi_pullback",
    "strategy_b_regression_channel_reclaim",
    "strategy_d_bollinger_mean_reversion",
)


def _default_strategy(strategy_id: str) -> dict[str, Any]:
    common = {
        "id": strategy_id,
        "label": STRATEGY_LABELS[strategy_id],
        "enabled": True,
        "timeframes": {
            "direction": "1h",
            "confirmation": "15m",
            "entry": "15m",
            "execution_optional": "5m",
        },
        "min_signal_score": 75,
        "risk_reward": {
            "stop_loss_pct": 1.0,
            "take_profit_pct": 1.5,
            "min_rr": 1.5,
        },
        "exit_conditions": {
            "take_profit": True,
            "stop_loss": True,
            "trend_break": True,
            "rsi_overbought_exit": True,
            "rsi_exit_above": 70.0,
        },
        "historical_performance": {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "realized_pnl_usdt": 0.0,
            "avg_rr_realized": None,
            "updated_at": None,
        },
        "paper_trading_stats": {
            "signals": 0,
            "entries": 0,
            "exits": 0,
            "open": 0,
            "realized_pnl_usdt": 0.0,
            "fees_usdt": 0.0,
            "last_signal_at": None,
            "last_entry_at": None,
        },
    }
    if strategy_id == "strategy_a_ema_rsi_pullback":
        common["indicator_parameters"] = {
            "ema_fast": 20,
            "ema_slow": 50,
            "rsi_period": 14,
            "rsi_pullback_low": 35.0,
            "rsi_pullback_high": 55.0,
            "min_expected_net_usdt": 0.05,
        }
        common["entry_conditions"] = [
            "1h_ema20_above_ema50",
            "15m_bullish_trend",
            "5m_pullback_toward_ema20",
            "rsi_recovers_from_pullback_zone",
            "bullish_confirmation_candle",
            "regression_trend_supports",
            "fee_adjusted_expected_reward_ok",
        ]
    elif strategy_id == "strategy_b_regression_channel_reclaim":
        common["indicator_parameters"] = {
            "rsi_period": 14,
            "rsi_recover_above": 40.0,
            "min_volume_ratio": 1.0,
        }
        common["entry_conditions"] = [
            "htf_bullish_or_neutral_bullish",
            "price_at_lower_regression_channel",
            "close_back_inside_channel",
            "rsi_recovers",
            "volume_and_structure_confirm",
        ]
    elif strategy_id == "strategy_c_volume_breakout_retest":
        # Primary upgrade-path strategy — user VBR rules (15m break, vol>20avg, retest, 5m).
        common["enabled"] = True
        common["min_signal_score"] = 80  # match SIGNAL_QUALIFIED_MIN trade floor
        common["indicator_parameters"] = {
            "min_volume_ratio": 0.0,  # hard ≥1.5× gate disabled (user request)
            "volume_ma_bars": 20,
            "max_extension_atr": 2.5,
            "retest_lookback_bars": 12,
            "max_soft_retest_pct": 0.008,  # 0.8% — soft near-level only with structure
            # Alts often 40–50 bps; absurd hard reject stays higher in rejects/engine.
            "max_spread_bps": float(os.getenv("VBR_MAX_SPREAD_BPS") or os.getenv("MAX_SPREAD_BPS") or 50.0),
            "max_entry_change_24h_pct": 12.0,  # soft late flag; structured pumps may pass
            "max_chase_change_24h_pct": 22.0,  # absolute parabolic hard reject
        }
        common["risk_reward"] = {
            "stop_loss_pct": 1.0,
            "take_profit_pct": 2.5,  # TP2 = 2.5R (pct path proxy when R unknown)
            "min_rr": 1.5,
            "tp1_rr": 1.5,
            "tp2_rr": 2.5,
            "partial_take_fraction": 0.5,
            "stop_mode": "swing_low_based",
        }
        common["entry_conditions"] = [
            "close_above_confirmed_resistance",  # 15m close above resistance
            "volume_exceeds_average",  # volume > 20-candle avg
            "breakout_not_excessively_extended",  # reject late pump / chase
            "retest_confirms_support",  # retest holds as support
            "five_m_bullish_confirm",  # 5m bullish confirmation
            "regression_and_htf_agree",  # reject weak BTC / HTF disagreement
            "spread_and_enp_ok",  # reject wide spread / ENP < costs
        ]
    else:  # strategy_d
        common["indicator_parameters"] = {
            "bb_period": 20,
            "bb_std": 2.0,
            "rsi_period": 14,
            "rsi_recover_above": 35.0,
            "adx_max_for_sideways": 22.0,
            "adx_opposing_threshold": 25.0,
            "min_expected_net_usdt": 0.05,
        }
        common["entry_conditions"] = [
            "market_regime_sideways",
            "price_reclaims_lower_bollinger",
            "rsi_recovery_confirms",
            "adx_not_strong_opposing",
            "expected_net_reward_sufficient",
        ]
    return common


def default_catalog() -> dict[str, Any]:
    return {
        "section": "10_strategy_management",
        "updated_at": None,
        "dedupe": {
            "mode": "single_winner",
            "note": (
                "Strategies must not duplicate the same signal / multiple orders for one market event. "
                "Volume Breakout + Retest is primary for the Top 100 upgrade path."
            ),
            "priority": list(STRATEGY_PRIORITY),
        },
        "strategies": {sid: _default_strategy(sid) for sid in STRATEGY_IDS},
        "upgrade_path": {
            "id": "volume_breakout_top100",
            "primary_strategy": "strategy_c_volume_breakout_retest",
            "paper_first": True,
            "max_position_usdt": 50.0,
            "max_simultaneous_positions": 2,
            "strong_signal_min": 85,
        },
    }


def strategies_path() -> Path:
    raw = (
        os.getenv("STRATEGY_MANAGEMENT_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    return Path(raw).with_name("strategies.json")


def _merge_strategy(base: dict[str, Any], overlay: dict[str, Any] | None) -> dict[str, Any]:
    out = deepcopy(base)
    if not overlay:
        return out
    for k, v in overlay.items():
        if k in {"historical_performance", "paper_trading_stats"} and isinstance(v, dict):
            out[k] = {**(out.get(k) or {}), **v}
        elif k in {"timeframes", "indicator_parameters", "risk_reward", "exit_conditions"} and isinstance(
            v, dict
        ):
            out[k] = {**(out.get(k) or {}), **v}
        elif k == "entry_conditions" and isinstance(v, list) and v:
            out[k] = list(v)
        elif k in {"enabled", "min_signal_score", "label"}:
            out[k] = v
    return out


def load_strategies() -> dict[str, Any]:
    path = strategies_path()
    base = default_catalog()
    if not path.is_file():
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return base
    merged = default_catalog()
    merged["updated_at"] = raw.get("updated_at")
    if isinstance(raw.get("dedupe"), dict):
        merged["dedupe"] = {**merged["dedupe"], **raw["dedupe"]}
    src = raw.get("strategies") or {}
    for sid in STRATEGY_IDS:
        merged["strategies"][sid] = _merge_strategy(merged["strategies"][sid], src.get(sid))
    return merged


def save_strategies(catalog: dict[str, Any]) -> dict[str, Any]:
    path = strategies_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    catalog = dict(catalog)
    catalog["section"] = "10_strategy_management"
    catalog["updated_at"] = time.time()
    # Keep only known strategies
    strategies = {}
    for sid in STRATEGY_IDS:
        strategies[sid] = _merge_strategy(_default_strategy(sid), (catalog.get("strategies") or {}).get(sid))
    catalog["strategies"] = strategies
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(catalog, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)
    return catalog


def update_strategy(strategy_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    if strategy_id not in STRATEGY_IDS:
        raise ValueError(f"unknown_strategy:{strategy_id}")
    catalog = load_strategies()
    catalog["strategies"][strategy_id] = _merge_strategy(catalog["strategies"][strategy_id], patch)
    return save_strategies(catalog)


def set_strategy_enabled(strategy_id: str, enabled: bool) -> dict[str, Any]:
    return update_strategy(strategy_id, {"enabled": bool(enabled)})


@dataclass
class ConditionCheck:
    id: str
    passed: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "passed": self.passed, "detail": self.detail}


@dataclass
class StrategyEval:
    strategy_id: str
    enabled: bool
    valid: bool
    score_hint: float
    conditions: list[ConditionCheck] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "label": STRATEGY_LABELS.get(self.strategy_id, self.strategy_id),
            "enabled": self.enabled,
            "valid": self.valid,
            "score_hint": round(self.score_hint, 2),
            "conditions": [c.as_dict() for c in self.conditions],
            "reasons": list(self.reasons),
            "passed_count": sum(1 for c in self.conditions if c.passed),
            "total_conditions": len(self.conditions),
        }


def _vals(analysis: AnalysisSnapshot) -> dict[str, Any]:
    return ((analysis.indicators or {}).get("values") or {})


def _cfg_ind(analysis: AnalysisSnapshot) -> dict[str, Any]:
    return ((analysis.indicators or {}).get("config") or {})


def _resolve_volume_ratio(
    *,
    vals: dict[str, Any],
    market: MarketSnapshot,
) -> tuple[float, bool, str]:
    """Prefer strongest of candle / market / scanner volume — last-bar alone misses pumps."""
    vol = float(vals.get("volume_ratio") or (market.volume or {}).get("ratio") or 0)
    breakout = bool(vals.get("volume_breakout"))
    source = "candle"
    try:
        from spot_ta_bot.modules.market_scanner import load_results, normalize_symbol

        sym_raw = normalize_symbol(str(getattr(market, "symbol", "") or ""))
        for row in (load_results() or {}).get("rows") or []:
            if normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or "")) != sym_raw:
                continue
            scan_vol = float(row.get("volume_ratio") or 0)
            if scan_vol > vol:
                vol = scan_vol
                source = "scanner"
            breakout = breakout or bool(row.get("volume_breakout"))
            break
    except Exception:  # noqa: BLE001
        pass
    if not breakout and vol >= 1.5:
        breakout = True
    return vol, breakout, source


def _vbr_max_spread_bps(params: dict[str, Any] | None = None) -> float:
    params = params or {}
    if params.get("max_spread_bps") is not None:
        try:
            return float(params.get("max_spread_bps"))
        except (TypeError, ValueError):
            pass
    try:
        return float(os.getenv("VBR_MAX_SPREAD_BPS") or os.getenv("MAX_SPREAD_BPS") or 50.0)
    except ValueError:
        return 50.0


def _expected_net_ok(
    *,
    equity: float,
    stop_loss_pct: float,
    take_profit_pct: float,
    min_net: float,
    fee_rate: float = 0.001,
    slip_bps: float = 5.0,
    risk_pct: float = 1.0,
) -> tuple[bool, str]:
    if equity <= 0 or stop_loss_pct <= 0:
        return False, "no_equity_or_sl"
    size = min(equity * 0.25, equity * (risk_pct / 100.0) / (stop_loss_pct / 100.0))
    gross = size * (take_profit_pct / 100.0)
    fees = size * fee_rate * 2.0
    slip = size * (slip_bps / 10_000.0) * 2.0
    net = gross - fees - slip
    return net >= min_net and net > 0, f"net={net:.4f} size={size:.2f} min={min_net}"


def evaluate_strategy_a(
    *,
    analysis: AnalysisSnapshot,
    market: MarketSnapshot,
    mtf: dict[str, Any] | None,
    cfg: dict[str, Any],
) -> StrategyEval:
    params = cfg.get("indicator_parameters") or {}
    rr = cfg.get("risk_reward") or {}
    v = _vals(analysis)
    reg = analysis.regression or {}
    direction = (mtf or {}).get("direction") or {}
    confirmation = (mtf or {}).get("confirmation") or {}
    entry = (mtf or {}).get("entry") or {}
    checks: list[ConditionCheck] = []

    ema20 = float(v.get("ema_20") or v.get("ema_fast") or 0)
    ema50 = float(v.get("ema_50") or v.get("ema_slow") or 0)
    # Prefer live indicator EMAs; fall back to 1h bias
    h1_ok = (ema20 > 0 and ema50 > 0 and ema20 > ema50) or direction.get("bias") == "bullish"
    checks.append(ConditionCheck("1h_ema20_above_ema50", h1_ok, f"ema20={ema20} ema50={ema50} h1={direction.get('bias')}"))

    m15_ok = confirmation.get("bias") == "bullish"
    checks.append(ConditionCheck("15m_bullish_trend", m15_ok, f"15m={confirmation.get('bias')}"))

    pullback = bool(v.get("ema_pullback_near_20") or entry.get("pullback") or v.get("price_near_ema20"))
    close = float(v.get("close") or 0)
    if not pullback and ema20 > 0 and close > 0:
        pullback = abs(close - ema20) / ema20 <= 0.008
    checks.append(ConditionCheck("5m_pullback_toward_ema20", pullback, f"near_ema20={pullback} close={close}"))

    rsi = float(v.get("rsi") or 0)
    lo = float(params.get("rsi_pullback_low", 35))
    hi = float(params.get("rsi_pullback_high", 55))
    rsi_ok = lo <= rsi <= hi or (rsi > lo and bool(v.get("rsi_rising")))
    checks.append(ConditionCheck("rsi_recovers_from_pullback_zone", rsi_ok, f"rsi={rsi} zone={lo}-{hi}"))

    candle_ok = bool(
        v.get("bullish_candle")
        or (v.get("macd_hist") is not None and float(v.get("macd_hist") or 0) > 0)
        or entry.get("bias") == "bullish"
    )
    checks.append(ConditionCheck("bullish_confirmation_candle", candle_ok, f"macd_hist={v.get('macd_hist')}"))

    reg_ok = str(reg.get("classification") or "") in {"bullish", "neutral_bullish"} or reg.get("trend") == "up"
    checks.append(ConditionCheck("regression_trend_supports", reg_ok, f"class={reg.get('classification')}"))

    net_ok, net_detail = _expected_net_ok(
        equity=100.0,  # relative check; pipeline may pass real equity via cfg
        stop_loss_pct=float(rr.get("stop_loss_pct", 1.0)),
        take_profit_pct=float(rr.get("take_profit_pct", 1.5)),
        min_net=float(params.get("min_expected_net_usdt", 0.05)),
    )
    if cfg.get("_equity_usdt"):
        net_ok, net_detail = _expected_net_ok(
            equity=float(cfg["_equity_usdt"]),
            stop_loss_pct=float(rr.get("stop_loss_pct", 1.0)),
            take_profit_pct=float(rr.get("take_profit_pct", 1.5)),
            min_net=float(params.get("min_expected_net_usdt", 0.05)),
        )
    checks.append(ConditionCheck("fee_adjusted_expected_reward_ok", net_ok, net_detail))

    valid = all(c.passed for c in checks)
    hint = 100.0 * sum(1 for c in checks if c.passed) / max(len(checks), 1)
    return StrategyEval(
        strategy_id="strategy_a_ema_rsi_pullback",
        enabled=bool(cfg.get("enabled", True)),
        valid=valid and bool(cfg.get("enabled", True)),
        score_hint=hint,
        conditions=checks,
        reasons=[c.id for c in checks if c.passed],
    )


def evaluate_strategy_b(
    *,
    analysis: AnalysisSnapshot,
    market: MarketSnapshot,
    mtf: dict[str, Any] | None,
    cfg: dict[str, Any],
) -> StrategyEval:
    params = cfg.get("indicator_parameters") or {}
    v = _vals(analysis)
    reg = analysis.regression or {}
    channel = reg.get("channel_signals") or {}
    direction = (mtf or {}).get("direction") or {}
    structure = (market.market_structure or market.structure or {})
    checks: list[ConditionCheck] = []

    bias = direction.get("bias")
    htf_ok = bias in {"bullish", "neutral"} or str(reg.get("classification") or "") in {
        "bullish",
        "neutral_bullish",
        "sideways",
    }
    checks.append(ConditionCheck("htf_bullish_or_neutral_bullish", htf_ok, f"1h={bias} reg={reg.get('classification')}"))

    near_lower = bool(reg.get("near_lower"))
    checks.append(ConditionCheck("price_at_lower_regression_channel", near_lower, f"near_lower={near_lower}"))

    reclaim = "lower_channel_reclaim" in list(channel.get("buy_candidates") or channel.get("active_codes") or [])
    inside = reclaim or (near_lower and float(reg.get("channel_position") or 0) >= 0)
    checks.append(ConditionCheck("close_back_inside_channel", inside, f"reclaim={reclaim}"))

    rsi = float(v.get("rsi") or 0)
    rsi_ok = rsi >= float(params.get("rsi_recover_above", 40)) or bool(v.get("rsi_rising"))
    checks.append(ConditionCheck("rsi_recovers", rsi_ok, f"rsi={rsi}"))

    vol_ratio = float(v.get("volume_ratio") or (market.volume or {}).get("ratio") or 0)
    struct_ok = (structure.get("trend") in {"uptrend", "bullish"}) or bool(
        (structure.get("bos") or [])
    )
    vol_ok = vol_ratio >= float(params.get("min_volume_ratio", 1.0)) or vol_ratio <= 0
    checks.append(
        ConditionCheck(
            "volume_and_structure_confirm",
            vol_ok and struct_ok,
            f"vol_ratio={vol_ratio} structure={structure.get('trend')}",
        )
    )

    valid = all(c.passed for c in checks)
    hint = 100.0 * sum(1 for c in checks if c.passed) / max(len(checks), 1)
    return StrategyEval(
        strategy_id="strategy_b_regression_channel_reclaim",
        enabled=bool(cfg.get("enabled", True)),
        valid=valid and bool(cfg.get("enabled", True)),
        score_hint=hint,
        conditions=checks,
        reasons=[c.id for c in checks if c.passed],
    )


def evaluate_strategy_c(
    *,
    analysis: AnalysisSnapshot,
    market: MarketSnapshot,
    mtf: dict[str, Any] | None,
    cfg: dict[str, Any],
) -> StrategyEval:
    """Volume Breakout + Retest — primary Top 100 strategy.

    Rules: 15m close above resistance; volume > 20-candle avg; retest holds as support;
    5m bullish confirm; reject late pump / wide spread / weak HTF; ENP must cover costs.
    SL planned below retest swing low; TP1 1.5R / TP2 2.5R wired via risk_reward.
    """
    params = cfg.get("indicator_parameters") or {}
    v = _vals(analysis)
    reg = analysis.regression or {}
    channel = reg.get("channel_signals") or {}
    direction = (mtf or {}).get("direction") or {}
    confirmation = (mtf or {}).get("confirmation") or {}
    execution = (mtf or {}).get("execution") or (mtf or {}).get("entry") or {}
    sr = market.support_resistance or {}
    structure = market.market_structure or {}
    br = (structure.get("breakout_retest") or structure.get("breakout_retest_fake") or {}) if isinstance(
        structure, dict
    ) else {}
    checks: list[ConditionCheck] = []

    close = float(v.get("close") or 0)
    resistance = float(
        (sr.get("resistance") or [0])[0]
        if isinstance(sr.get("resistance"), list)
        else (sr.get("resistance") or 0) or 0
    )
    bos_up = any((b or {}).get("direction") == "bullish" for b in (structure.get("bos") or []))
    breakout_code = "regression_breakout_up" in list(
        channel.get("active_codes") or channel.get("buy_candidates") or []
    )
    struct_break = any(
        (b or {}).get("code") in {"breakout_resistance", "breakout_up"}
        or (b or {}).get("direction") == "up"
        for b in (br.get("breakouts") or [])
    )
    # Prefer confirmed 15m-style close above resistance (confirmation bias helps).
    m15_ok = confirmation.get("bias") in {None, "bullish"} or confirmation.get("bias") == "bullish"
    above = ((resistance > 0 and close > resistance) or bos_up or breakout_code or struct_break) and (
        m15_ok or confirmation.get("bias") is None
    )
    checks.append(
        ConditionCheck(
            "close_above_confirmed_resistance",
            above,
            f"close={close} res={resistance} bos_up={bos_up} breakout={breakout_code} m15={confirmation.get('bias')}",
        )
    )

    vol_ratio, volume_breakout, vol_source = _resolve_volume_ratio(vals=v, market=market)
    min_vol = float(params.get("min_volume_ratio", 0.0))
    # Hard volume floor optional — default 0 disables gate (still recorded for journals).
    vol_ok = True if min_vol <= 0 else (vol_ratio >= min_vol or volume_breakout)
    checks.append(
        ConditionCheck(
            "volume_exceeds_average",
            vol_ok,
            f"vol_ratio={vol_ratio:.4f} min={min_vol} source={vol_source} "
            f"gate={'off' if min_vol <= 0 else 'on'} ma_bars={params.get('volume_ma_bars', 20)}",
        )
    )

    atr = float(v.get("atr") or 0)
    tick = market.ticker or {}
    chg24 = float(
        v.get("change_24h_pct")
        or (market.volume or {}).get("change_24h_pct")
        or tick.get("price_change_pct")
        or tick.get("change_24h_pct")
        or 0
    )
    # Prefer scanner 24h when candle path left it at 0.
    if chg24 == 0:
        try:
            from spot_ta_bot.modules.market_scanner import load_results, normalize_symbol

            sym_raw = normalize_symbol(str(getattr(market, "symbol", "") or ""))
            for row in (load_results() or {}).get("rows") or []:
                if normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or "")) == sym_raw:
                    chg24 = float(row.get("change_24h_pct") or 0)
                    break
        except Exception:  # noqa: BLE001
            pass
    soft_chg = float(params.get("max_entry_change_24h_pct", 12.0))
    chase_chg = float(params.get("max_chase_change_24h_pct", 22.0))
    extension_atr = None
    ext_ok = True
    max_ext = float(params.get("max_extension_atr", 2.5))
    if atr > 0 and resistance > 0 and close > 0:
        extension_atr = (close - resistance) / atr
        # Epsilon: float division can print 2.5000000002 at the boundary.
        ext_ok = extension_atr <= (max_ext + 1e-6)
    # Absolute chase is always extended; soft 12% is handled by structured rejects below.
    if chg24 > chase_chg:
        ext_ok = False
    # Early pumps: allow ATR overshoot up to 1.5× max while under chase cap.
    if (
        not ext_ok
        and extension_atr is not None
        and chg24 <= chase_chg
        and extension_atr <= (max_ext * 1.5 + 1e-6)
    ):
        ext_ok = True
    checks.append(
        ConditionCheck(
            "breakout_not_excessively_extended",
            ext_ok,
            f"atr={atr} chg24={chg24} soft={soft_chg} chase={chase_chg} ext_atr={extension_atr}",
        )
    )

    retest = "regression_retest_support" in list(
        channel.get("buy_candidates") or channel.get("active_codes") or []
    ) or bool(v.get("retest_support"))
    retest = retest or any(
        (r or {}).get("code") == "retest_resistance_as_support" for r in (br.get("retests") or [])
    )
    retest_kind = "classic_retest" if retest else "none"
    # Soft near-level only with structure evidence + non-collapsing volume (not "still near breakout").
    if not retest and resistance > 0 and close > 0 and above:
        soft_pct = float(params.get("max_soft_retest_pct", 0.008))
        near = abs(close - resistance) / max(resistance, 1e-9) <= soft_pct
        structure_break = bool(bos_up or breakout_code or struct_break)
        if near and structure_break:
            retest = True
            retest_kind = "soft_near_retest"
    # Break-and-hold: close holding above breakout under chase (no ≥1.5× volume hard gate).
    hold_ext_ok = ext_ok or (
        extension_atr is not None
        and chg24 <= chase_chg
        and extension_atr <= (max_ext * 1.5 + 1e-6)
    )
    if (
        not retest
        and resistance > 0
        and close >= resistance
        and above
        and hold_ext_ok
        and chg24 <= chase_chg
    ):
        retest = True
        retest_kind = "break_and_hold"
    checks.append(
        ConditionCheck("retest_confirms_support", retest, f"retest={retest} kind={retest_kind}")
    )

    # Trade LTF confirm: require 15m bullish (DOGE/UNI-style). Candle alone is not enough.
    confirm_bias = confirmation.get("bias")
    exec_bias = execution.get("bias")
    ltf_ok = confirm_bias == "bullish" or (
        # Soft: bullish candle only if exec TF is also 15m-aligned bullish.
        bool(v.get("bullish_candle")) and exec_bias == "bullish"
    )
    checks.append(
        ConditionCheck(
            "five_m_bullish_confirm",  # id kept for journals; evaluates 15m/LTF
            ltf_ok,
            f"confirm15m={confirm_bias} exec={exec_bias} candle={v.get('bullish_candle')} tf=15m_30m",
        )
    )

    # Direction TF is 30m — must be bullish together with regression (manual dual-TF gate).
    htf_ok = direction.get("bias") == "bullish"
    reg_ok = str(reg.get("classification") or "") in {"bullish", "neutral_bullish"} or reg.get("trend") == "up"
    checks.append(
        ConditionCheck(
            "regression_and_htf_agree",
            htf_ok and reg_ok,
            f"dir30m={direction.get('bias')} conf15m={confirm_bias} reg={reg.get('classification')}",
        )
    )

    spread_bps = float((market.order_book or {}).get("spread_bps") or 0)
    max_spread = _vbr_max_spread_bps(params)
    # Absurd spreads still hard-fail even if env is raised.
    absurd_spread = float(os.getenv("VBR_ABSURD_SPREAD_BPS") or 100.0)
    spread_ok = spread_bps <= 0 or (spread_bps <= max_spread and spread_bps < absurd_spread)
    # ENP gate: reuse fee-adjusted expected reward when equity provided
    rr = cfg.get("risk_reward") or {}
    net_ok, net_detail = _expected_net_ok(
        equity=float(cfg.get("_equity_usdt") or 100.0),
        stop_loss_pct=float(rr.get("stop_loss_pct", 1.0)),
        take_profit_pct=float(rr.get("tp1_rr") or rr.get("min_rr") or rr.get("take_profit_pct") or 1.5),
        min_net=float(params.get("min_expected_net_usdt", 0.05)),
    )
    checks.append(
        ConditionCheck(
            "spread_and_enp_ok",
            spread_ok and net_ok,
            f"spread_bps={spread_bps} max={max_spread} {net_detail}",
        )
    )

    # BTC 24h from ticker injection, strategy cfg, or latest scanner snapshot.
    btc_chg = None
    if tick.get("btc_change_24h_pct") is not None:
        try:
            btc_chg = float(tick.get("btc_change_24h_pct"))
        except (TypeError, ValueError):
            btc_chg = None
    if btc_chg is None and cfg.get("_btc_change_24h_pct") is not None:
        try:
            btc_chg = float(cfg.get("_btc_change_24h_pct"))
        except (TypeError, ValueError):
            btc_chg = None
    if btc_chg is None:
        try:
            from spot_ta_bot.modules.market_scanner import load_results, normalize_symbol

            sym_raw = normalize_symbol(str(getattr(market, "symbol", "") or ""))
            if sym_raw == "BTCUSDT":
                btc_chg = chg24
            else:
                for row in (load_results() or {}).get("rows") or []:
                    if normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or "")) == "BTCUSDT":
                        btc_chg = float(row.get("change_24h_pct") or 0)
                        break
        except Exception:  # noqa: BLE001
            btc_chg = None

    # 24h USDT quote volume — hard ≥$1M floor via rejects (illiquid junk blocked).
    quote_vol_24h = float(
        (market.volume or {}).get("quote_volume_24h")
        or (market.volume or {}).get("quote_volume")
        or tick.get("quote_volume")
        or tick.get("quoteVolume")
        or 0
    )
    if quote_vol_24h <= 0:
        try:
            from spot_ta_bot.modules.market_scanner import load_results, normalize_symbol

            sym_raw = normalize_symbol(str(getattr(market, "symbol", "") or ""))
            for row in (load_results() or {}).get("rows") or []:
                if normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or "")) == sym_raw:
                    quote_vol_24h = float(row.get("quote_volume_24h") or 0)
                    break
        except Exception:  # noqa: BLE001
            pass

    # Attach reject filter metadata — late pump / low quote vol / weak BTC hard-block winner.
    try:
        from spot_ta_bot.modules.volume_breakout_top100.rejects import evaluate_entry_rejects

        rejects = evaluate_entry_rejects(
            volume_ratio=vol_ratio,
            change_24h_pct=chg24,
            spread_bps=spread_bps,
            btc_change_24h_pct=btc_chg,
            extension_atr=extension_atr,
            retest_ok=bool(retest),
            expected_net_usdt=None,
            round_trip_cost_usdt=None,
            signal_score=None,
            quote_volume_24h=quote_vol_24h if quote_vol_24h > 0 else None,
        )
    except Exception:  # noqa: BLE001
        rejects = {"rejected": False, "reasons": []}

    structure_optional = _vbr_c_structure_optional()
    if structure_optional:
        # Annotate soft structure checks so journals show optional=on.
        for i, c in enumerate(checks):
            if c.id in _C_OPTIONAL_STRUCTURE_IDS:
                checks[i] = ConditionCheck(
                    c.id,
                    c.passed,
                    f"{c.detail} optional=on",
                )
        required = [c for c in checks if c.id not in _C_OPTIONAL_STRUCTURE_IDS]
        # Absolute chase still hard-fails even when structure is optional.
        chase_hard = chg24 > chase_chg
        valid = all(c.passed for c in required) and not bool(rejects.get("rejected")) and not chase_hard
    else:
        valid = all(c.passed for c in checks) and not bool(rejects.get("rejected"))
    hint = 100.0 * sum(1 for c in checks if c.passed) / max(len(checks), 1)
    return StrategyEval(
        strategy_id="strategy_c_volume_breakout_retest",
        enabled=bool(cfg.get("enabled", True)),
        valid=valid and bool(cfg.get("enabled", True)),
        score_hint=hint,
        conditions=checks,
        reasons=[c.id for c in checks if c.passed]
        + ([f"reject:{r}" for r in (rejects.get("reasons") or [])])
        + (["structure_optional"] if structure_optional else []),
    )


def evaluate_strategy_d(
    *,
    analysis: AnalysisSnapshot,
    market: MarketSnapshot,
    mtf: dict[str, Any] | None,
    cfg: dict[str, Any],
) -> StrategyEval:
    params = cfg.get("indicator_parameters") or {}
    rr = cfg.get("risk_reward") or {}
    v = _vals(analysis)
    reg = analysis.regression or {}
    checks: list[ConditionCheck] = []

    adx = float(v.get("adx") or 0)
    sideways = (
        str(reg.get("classification") or "") == "sideways"
        or (adx > 0 and adx <= float(params.get("adx_max_for_sideways", 22)))
        or (market.structure or {}).get("trend") == "range"
    )
    checks.append(ConditionCheck("market_regime_sideways", sideways, f"adx={adx} reg={reg.get('classification')}"))

    close = float(v.get("close") or 0)
    bb_lower = float(v.get("bb_lower") or v.get("bollinger_lower") or 0)
    bb_mid = float(v.get("bb_mid") or v.get("bollinger_mid") or 0)
    reclaim = bool(v.get("bb_lower_reclaim"))
    if not reclaim and bb_lower > 0 and close > 0:
        reclaim = close >= bb_lower and (bb_mid <= 0 or close <= bb_mid)
    checks.append(ConditionCheck("price_reclaims_lower_bollinger", reclaim, f"close={close} bb_lower={bb_lower}"))

    rsi = float(v.get("rsi") or 0)
    rsi_ok = rsi >= float(params.get("rsi_recover_above", 35)) or bool(v.get("rsi_rising"))
    checks.append(ConditionCheck("rsi_recovery_confirms", rsi_ok, f"rsi={rsi}"))

    minus_di = float(v.get("minus_di") or 0)
    plus_di = float(v.get("plus_di") or 0)
    opposing = adx >= float(params.get("adx_opposing_threshold", 25)) and minus_di > plus_di > 0
    checks.append(ConditionCheck("adx_not_strong_opposing", not opposing, f"adx={adx} +DI={plus_di} -DI={minus_di}"))

    net_ok, net_detail = _expected_net_ok(
        equity=float(cfg.get("_equity_usdt") or 100.0),
        stop_loss_pct=float(rr.get("stop_loss_pct", 1.0)),
        take_profit_pct=float(rr.get("take_profit_pct", 1.5)),
        min_net=float(params.get("min_expected_net_usdt", 0.05)),
    )
    checks.append(ConditionCheck("expected_net_reward_sufficient", net_ok, net_detail))

    valid = all(c.passed for c in checks)
    hint = 100.0 * sum(1 for c in checks if c.passed) / max(len(checks), 1)
    return StrategyEval(
        strategy_id="strategy_d_bollinger_mean_reversion",
        enabled=bool(cfg.get("enabled", True)),
        valid=valid and bool(cfg.get("enabled", True)),
        score_hint=hint,
        conditions=checks,
        reasons=[c.id for c in checks if c.passed],
    )


_EVALUATORS = {
    "strategy_a_ema_rsi_pullback": evaluate_strategy_a,
    "strategy_b_regression_channel_reclaim": evaluate_strategy_b,
    "strategy_c_volume_breakout_retest": evaluate_strategy_c,
    "strategy_d_bollinger_mean_reversion": evaluate_strategy_d,
}


def _vbr_strict_mode() -> bool:
    return (os.getenv("VBR_STRICT_STRATEGY") or "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _vbr_c_structure_optional() -> bool:
    """When on, ATR extension + retest are soft (recorded) — not hard C validity gates.

    User: Strategy C optional so high pipeline scores can still produce a C winner / setup.
    Absolute chase (> max_chase_change_24h) remains a hard reject.
    """
    return (os.getenv("VBR_STRATEGY_C_OPTIONAL") or "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


# Soft structure ids — optional under VBR_STRATEGY_C_OPTIONAL (default on).
_C_OPTIONAL_STRUCTURE_IDS = frozenset(
    {
        "breakout_not_excessively_extended",
        "retest_confirms_support",
    }
)


def evaluate_all_strategies(
    *,
    analysis: AnalysisSnapshot,
    market: MarketSnapshot,
    mtf: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
    equity_usdt: float | None = None,
) -> dict[str, Any]:
    catalog = catalog or load_strategies()
    vbr_strict = _vbr_strict_mode()
    # Runtime clamp: persisted JSON may still have A/B/D enabled — never let them win on VBR path.
    shadow_ids: set[str] = set()
    if vbr_strict:
        try:
            from spot_ta_bot.modules.volume_breakout_top100.config import (
                PRIMARY_STRATEGY_ID,
                SHADOW_STRATEGY_IDS,
            )

            shadow_ids = set(SHADOW_STRATEGY_IDS)
            primary_id = PRIMARY_STRATEGY_ID
        except Exception:  # noqa: BLE001
            shadow_ids = {
                "strategy_a_ema_rsi_pullback",
                "strategy_b_regression_channel_reclaim",
                "strategy_d_bollinger_mean_reversion",
            }
            primary_id = "strategy_c_volume_breakout_retest"
    else:
        primary_id = "strategy_c_volume_breakout_retest"

    results: list[StrategyEval] = []
    for sid in STRATEGY_IDS:
        cfg = dict((catalog.get("strategies") or {}).get(sid) or _default_strategy(sid))
        if vbr_strict and sid in shadow_ids:
            cfg["enabled"] = False
        if vbr_strict and sid == primary_id:
            cfg["enabled"] = True
        if equity_usdt is not None:
            cfg["_equity_usdt"] = float(equity_usdt)
        fn = _EVALUATORS[sid]
        results.append(fn(analysis=analysis, market=market, mtf=mtf, cfg=cfg))

    valid = [r for r in results if r.valid]
    if vbr_strict:
        # Only Strategy C may win — A/B/D were flooding false winners (e.g. BB reclaim on pumps).
        valid = [r for r in valid if r.strategy_id == primary_id]
    winner: StrategyEval | None = None
    soft_winner = False
    priority_index = {sid: i for i, sid in enumerate(STRATEGY_PRIORITY)}
    if valid:
        # Dedupe: highest score_hint, then priority order
        valid.sort(key=lambda r: (-r.score_hint, priority_index.get(r.strategy_id, 99)))
        winner = valid[0]
    else:
        # Live soft path (OFF by default for VBR — soft winners were a false-entry vector).
        soft_on = (os.getenv("LIVE_SOFT_STRATEGY") or "0").strip().lower() in {"1", "true", "yes", "on"}
        live_mode = (os.getenv("TRADING_MODE") or "").strip().lower() == "live"
        soft_floor = float(os.getenv("LIVE_SOFT_STRATEGY_HINT_MIN") or 85)
        if soft_on and live_mode and not vbr_strict:
            soft = [r for r in results if r.enabled and float(r.score_hint or 0) >= soft_floor]
            if soft:
                soft.sort(key=lambda r: (-r.score_hint, priority_index.get(r.strategy_id, 99)))
                winner = soft[0]
                soft_winner = True

    return {
        "section": "10_strategy_management",
        "evaluations": [r.as_dict() for r in results],
        "valid_strategy_ids": [r.strategy_id for r in valid],
        "winner": (
            {**(winner.as_dict()), "soft_live": True} if (winner and soft_winner) else (winner.as_dict() if winner else None)
        ),
        "dedupe": {
            "mode": "single_winner",
            "suppressed": [r.strategy_id for r in valid[1:]] if len(valid) > 1 else [],
            "note": (
                "VBR strict: only Strategy C may win."
                if vbr_strict
                else "Only one primary strategy may generate a BUY for a market event."
            ),
            "soft_live_winner": soft_winner,
            "vbr_strict": vbr_strict,
        },
        "any_primary_setup": bool(winner),
        "soft_live_winner": soft_winner,
        "vbr_strict": vbr_strict,
    }


def build_strategy_submissions(
    *,
    symbol: str,
    evaluation: dict[str, Any],
    catalog: dict[str, Any] | None = None,
) -> list[StrategySubmission]:
    """Submit enabled strategies; only the winner gets BUY contributions (dedupe)."""
    catalog = catalog or load_strategies()
    winner_id = ((evaluation.get("winner") or {}) or {}).get("strategy_id")
    submissions: list[StrategySubmission] = []
    for ev in evaluation.get("evaluations") or []:
        sid = ev["strategy_id"]
        cfg = (catalog.get("strategies") or {}).get(sid) or {}
        if not cfg.get("enabled", True):
            continue
        contribs: list[FactorContribution] = []
        meta = {
            "label": STRATEGY_LABELS.get(sid, sid),
            "valid": ev.get("valid"),
            "score_hint": ev.get("score_hint"),
            "conditions_passed": ev.get("passed_count"),
            "conditions_total": ev.get("total_conditions"),
            "min_signal_score": cfg.get("min_signal_score"),
            "risk_reward": cfg.get("risk_reward"),
            "winner": sid == winner_id,
            "suppressed_duplicate": bool(ev.get("valid") and sid != winner_id),
        }
        soft_live = bool((evaluation.get("winner") or {}).get("soft_live")) or bool(
            evaluation.get("soft_live_winner")
        )
        if sid == winner_id and (ev.get("valid") or soft_live):
            contribs.append(
                FactorContribution(
                    factor="multi_timeframe_trend" if "ema" in sid or "pullback" in sid else "regression_trend",
                    side="buy",
                    weight=0.85,
                    code=f"{sid}_setup_valid" + ("_soft_live" if soft_live and not ev.get("valid") else ""),
                    detail=f"conditions={ev.get('passed_count')}/{ev.get('total_conditions')}",
                )
            )
            # Tag primary setup for §9.2
            contribs.append(
                FactorContribution(
                    factor="regression_trend",
                    side="buy",
                    weight=0.4,
                    code="primary_strategy_setup",
                    detail=STRATEGY_LABELS.get(sid, sid),
                )
            )
        submissions.append(
            StrategySubmission(
                strategy_id=sid,
                symbol=symbol,
                contributions=contribs,
                meta=meta,
                priority=1.0 if sid == winner_id else 0.2,
            )
        )
    return submissions


def record_paper_signal(strategy_id: str) -> dict[str, Any]:
    if strategy_id not in STRATEGY_IDS:
        return load_strategies()
    catalog = load_strategies()
    stats = dict(catalog["strategies"][strategy_id].get("paper_trading_stats") or {})
    stats["signals"] = int(stats.get("signals") or 0) + 1
    stats["last_signal_at"] = time.time()
    catalog["strategies"][strategy_id]["paper_trading_stats"] = stats
    return save_strategies(catalog)


def record_paper_entry(strategy_id: str) -> dict[str, Any]:
    if strategy_id not in STRATEGY_IDS:
        return load_strategies()
    catalog = load_strategies()
    stats = dict(catalog["strategies"][strategy_id].get("paper_trading_stats") or {})
    stats["entries"] = int(stats.get("entries") or 0) + 1
    stats["open"] = int(stats.get("open") or 0) + 1
    stats["last_entry_at"] = time.time()
    catalog["strategies"][strategy_id]["paper_trading_stats"] = stats
    return save_strategies(catalog)


def record_paper_exit(strategy_id: str, *, pnl: float, fee: float = 0.0) -> dict[str, Any]:
    if strategy_id not in STRATEGY_IDS:
        return load_strategies()
    catalog = load_strategies()
    st = catalog["strategies"][strategy_id]
    paper = dict(st.get("paper_trading_stats") or {})
    hist = dict(st.get("historical_performance") or {})
    paper["exits"] = int(paper.get("exits") or 0) + 1
    paper["open"] = max(0, int(paper.get("open") or 0) - 1)
    paper["realized_pnl_usdt"] = float(paper.get("realized_pnl_usdt") or 0) + float(pnl)
    paper["fees_usdt"] = float(paper.get("fees_usdt") or 0) + float(fee)
    hist["trades"] = int(hist.get("trades") or 0) + 1
    if pnl > 0:
        hist["wins"] = int(hist.get("wins") or 0) + 1
    elif pnl < 0:
        hist["losses"] = int(hist.get("losses") or 0) + 1
    trades = max(1, int(hist["trades"]))
    hist["win_rate"] = float(hist.get("wins") or 0) / trades
    hist["realized_pnl_usdt"] = float(hist.get("realized_pnl_usdt") or 0) + float(pnl)
    hist["updated_at"] = time.time()
    st["paper_trading_stats"] = paper
    st["historical_performance"] = hist
    catalog["strategies"][strategy_id] = st
    return save_strategies(catalog)


def catalog_summary(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog = catalog or load_strategies()
    strategies = []
    for sid in STRATEGY_IDS:
        s = catalog["strategies"][sid]
        strategies.append(
            {
                "id": sid,
                "label": s.get("label"),
                "enabled": s.get("enabled"),
                "min_signal_score": s.get("min_signal_score"),
                "timeframes": s.get("timeframes"),
                "risk_reward": s.get("risk_reward"),
                "entry_conditions": s.get("entry_conditions"),
                "exit_conditions": s.get("exit_conditions"),
                "indicator_parameters": s.get("indicator_parameters"),
                "historical_performance": s.get("historical_performance"),
                "paper_trading_stats": s.get("paper_trading_stats"),
            }
        )
    return {
        "section": "10_strategy_management",
        "count": len(strategies),
        "enabled_count": sum(1 for s in strategies if s.get("enabled")),
        "dedupe": catalog.get("dedupe"),
        "strategies": strategies,
        "updated_at": catalog.get("updated_at"),
    }


def as_status_block(evaluation: dict[str, Any] | None = None) -> dict[str, Any]:
    summary = catalog_summary()
    out = {
        **summary,
        "evaluation": None,
    }
    if evaluation:
        out["evaluation"] = {
            "winner": evaluation.get("winner"),
            "valid_strategy_ids": evaluation.get("valid_strategy_ids"),
            "dedupe": evaluation.get("dedupe"),
            "any_primary_setup": evaluation.get("any_primary_setup"),
            "evaluations": evaluation.get("evaluations"),
        }
    return out
