"""PRD §9.2 — Mandatory Signal Conditions for executable BUY candidates.

All ten gates must pass before a BUY is treated as executable.
Signals carry unique IDs and retain a complete analysis snapshot.
"""

from __future__ import annotations

import calendar
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import TradeSignal
from spot_ta_bot.security import live_execution_authorized, security_state


def _futures_mtf_confluence_ok(mtf: dict[str, Any] | None, scored: dict[str, Any] | None) -> bool:
    """Futures path: 15m+30m agree + score floor — bypass spot-era regression/setup only.

    Requires explicit MARKET_TYPE=futures (no default) so spot-era unit tests stay strict.
    """
    raw = (os.getenv("MARKET_TYPE") or os.getenv("TRADE_MARKET") or "").strip().lower()
    if raw not in {"futures", "usdtm", "perp", "perpetual", "fapi"}:
        return False
    try:
        from spot_ta_bot.modules.futures.config import load_futures_config

        min_score = float(load_futures_config().min_signal_score or 80)
    except Exception:  # noqa: BLE001
        min_score = 80.0
    mtf = mtf or {}
    scored = scored or {}
    direction = mtf.get("direction") if isinstance(mtf.get("direction"), dict) else {}
    confirmation = mtf.get("confirmation") if isinstance(mtf.get("confirmation"), dict) else {}
    d = str(direction.get("bias") or "").lower()
    c = str(confirmation.get("bias") or "").lower()
    score = float(scored.get("score") or 0)
    return d == c and d in {"bullish", "bearish"} and score >= min_score

MANDATORY_CONDITIONS: tuple[str, ...] = (
    "higher_timeframe_confirmation",
    "primary_strategy_setup",
    "regression_valid",
    "spread_and_liquidity",
    "expected_net_profit_positive",
    "risk_reward_minimum",
    "sufficient_balance",
    "no_conflicting_position_or_entry",
    "daily_loss_limit",
    "execution_mode_and_legal",
)

CONDITION_LABELS: dict[str, str] = {
    "higher_timeframe_confirmation": "Required 30m direction + 15m confirmation (trade TFs)",
    "primary_strategy_setup": "At least one primary strategy setup valid",
    "regression_valid": "Regression Trend Engine buy signal required (ready + bullish setup)",
    "spread_and_liquidity": "Spread and liquidity filters",
    "expected_net_profit_positive": "Expected net profit positive after fees & slippage",
    "risk_reward_minimum": "Risk/Reward meets configured minimum",
    "sufficient_balance": "Available balance sufficient",
    "no_conflicting_position_or_entry": "No conflicting open position or entry order",
    "daily_loss_limit": "Daily loss limit not reached",
    "execution_mode_and_legal": "Execution mode and legal authorization permit action",
}


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return float(default)
    try:
        return float(raw)
    except ValueError:
        return float(default)


def _bool_env(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return bool(default)
    return raw in {"1", "true", "yes", "on"}


# Regression Trend Engine codes that authorize a spot BUY (never shorts).
# Real channel setups that authorize a BUY (classification alone is not enough under VBR).
REGRESSION_BUY_SETUP_CODES: frozenset[str] = frozenset(
    {
        "lower_channel_reclaim",
        "regression_breakout_up",
        "regression_retest_support",
        "reg_near_lower_uptrend",
    }
)
# Legacy alias — includes classification tag used by Signal Engine factor votes.
REGRESSION_BUY_SIGNAL_CODES: frozenset[str] = frozenset(
    {*REGRESSION_BUY_SETUP_CODES, "regression_bullish"}
)


@dataclass
class MandatoryConditionsConfig:
    max_spread_bps: float = field(
        default_factory=lambda: _env_float("VBR_MAX_SPREAD_BPS", _env_float("MAX_SPREAD_BPS", 50.0))
    )
    # Live alts often sit under 5k top-of-book; env override for hunting.
    min_liquidity_quote: float = field(default_factory=lambda: _env_float("MIN_LIQUIDITY_QUOTE", 2_000.0))
    min_rr: float = 1.5
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    slippage_bps_one_way: float = 5.0  # estimated entry or exit slippage
    taker_fee_rate: float = 0.001
    min_position_usdt: float = 5.0
    max_daily_loss_pct: float = 5.0  # of starting capital
    max_daily_loss_usdt: float | None = None
    require_h1_bullish_for_buy: bool = True
    require_m15_not_bearish: bool = True
    # Hard rule: every BUY needs a Regression Trend Engine buy signal.
    require_regression_trend_signal: bool = field(
        default_factory=lambda: _bool_env("REQUIRE_REGRESSION_TREND_SIGNAL", True)
    )

    def normalized(self) -> "MandatoryConditionsConfig":
        return MandatoryConditionsConfig(
            max_spread_bps=float(self.max_spread_bps),
            min_liquidity_quote=float(self.min_liquidity_quote),
            min_rr=float(self.min_rr),
            stop_loss_pct=float(self.stop_loss_pct),
            take_profit_pct=float(self.take_profit_pct),
            slippage_bps_one_way=float(self.slippage_bps_one_way),
            taker_fee_rate=float(self.taker_fee_rate),
            min_position_usdt=float(self.min_position_usdt),
            max_daily_loss_pct=float(self.max_daily_loss_pct),
            max_daily_loss_usdt=(
                float(self.max_daily_loss_usdt) if self.max_daily_loss_usdt is not None else None
            ),
            require_h1_bullish_for_buy=bool(self.require_h1_bullish_for_buy),
            require_m15_not_bearish=bool(self.require_m15_not_bearish),
            require_regression_trend_signal=bool(self.require_regression_trend_signal),
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "max_spread_bps": c.max_spread_bps,
            "min_liquidity_quote": c.min_liquidity_quote,
            "min_rr": c.min_rr,
            "stop_loss_pct": c.stop_loss_pct,
            "take_profit_pct": c.take_profit_pct,
            "slippage_bps_one_way": c.slippage_bps_one_way,
            "taker_fee_rate": c.taker_fee_rate,
            "min_position_usdt": c.min_position_usdt,
            "max_daily_loss_pct": c.max_daily_loss_pct,
            "max_daily_loss_usdt": c.max_daily_loss_usdt,
            "require_h1_bullish_for_buy": c.require_h1_bullish_for_buy,
            "require_m15_not_bearish": c.require_m15_not_bearish,
            "require_regression_trend_signal": c.require_regression_trend_signal,
            "regression_buy_signal_codes": sorted(REGRESSION_BUY_SIGNAL_CODES),
            "conditions": list(MANDATORY_CONDITIONS),
            "section": "9.2_mandatory_signal_conditions",
        }


@dataclass
class ConditionResult:
    id: str
    passed: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": CONDITION_LABELS.get(self.id, self.id),
            "passed": self.passed,
            "detail": self.detail,
        }


def new_signal_id() -> str:
    return f"sig_{uuid.uuid4().hex}"


def _daily_realized_pnl(fills: list[dict[str, Any]] | None) -> float:
    """Sum realized PnL from fills with timestamps on the current UTC day."""
    if not fills:
        return 0.0
    now = time.gmtime()
    day_start = calendar.timegm((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, 0))
    total = 0.0
    for f in fills:
        ts = float(f.get("ts") or 0)
        if ts >= day_start:
            total += float(f.get("pnl") or 0)
    return total


def _position_size_usdt(
    *,
    equity_usdt: float,
    available_quote: float,
    stop_loss_pct: float,
    risk_per_trade_pct: float = 1.0,
    max_position_frac: float = 0.25,
) -> float:
    if stop_loss_pct <= 0 or equity_usdt <= 0:
        return 0.0
    risk_budget = equity_usdt * (risk_per_trade_pct / 100.0)
    notional = risk_budget / (stop_loss_pct / 100.0)
    cap = equity_usdt * max_position_frac
    return max(0.0, min(notional, cap, available_quote, equity_usdt))


def build_analysis_snapshot(
    *,
    signal_id: str,
    symbol: str,
    analysis: AnalysisSnapshot | None,
    market: MarketSnapshot | None,
    mtf: dict[str, Any] | None,
    scored: dict[str, Any] | None,
    price: float | None = None,
) -> dict[str, Any]:
    """Complete analysis snapshot retained with the signal."""
    analysis = analysis or AnalysisSnapshot(symbol=symbol, ready=False)
    market = market or MarketSnapshot(symbol=symbol, ready=False)
    scored = scored or {}
    ind = analysis.indicators or {}
    reg = analysis.regression or {}
    return {
        "signal_id": signal_id,
        "symbol": symbol,
        "captured_at": time.time(),
        "price": price,
        "section": "9.2_mandatory_signal_conditions",
        "indicators": {
            "ready": ind.get("ready"),
            "values": ind.get("values"),
            "config": ind.get("config"),
        },
        "regression": {
            "ready": reg.get("ready"),
            "classification": reg.get("classification"),
            "trend": reg.get("trend"),
            "near_lower": reg.get("near_lower"),
            "near_upper": reg.get("near_upper"),
            "channel_position": reg.get("channel_position"),
            "r_squared": reg.get("r_squared"),
            "channel_signals": reg.get("channel_signals"),
            "reason": reg.get("reason"),
        },
        "market": {
            "ready": market.ready,
            "structure": market.structure,
            "support_resistance": {
                "support": (market.support_resistance or {}).get("support"),
                "resistance": (market.support_resistance or {}).get("resistance"),
            },
            "order_book": {
                k: (market.order_book or {}).get(k)
                for k in (
                    "mid",
                    "spread_bps",
                    "best_bid",
                    "best_ask",
                    "depth_quote",
                    "liquidity_quote",
                    "bid_depth_quote",
                    "ask_depth_quote",
                )
            },
            "volume": market.volume,
            "volatility": market.volatility,
            "market_structure_trend": (market.market_structure or {}).get("trend"),
            "bos_count": len((market.market_structure or {}).get("bos") or []),
            "choch_count": len((market.market_structure or {}).get("choch") or []),
        },
        "multi_timeframe": {
            "ready": (mtf or {}).get("ready"),
            "sync": (mtf or {}).get("sync"),
            "direction": (mtf or {}).get("direction"),
            "confirmation": (mtf or {}).get("confirmation"),
            "entry": (mtf or {}).get("entry"),
            "confluence": (mtf or {}).get("confluence"),
        },
        "scoring": scored.get("scoring"),
        "classification": scored.get("classification"),
        "score": scored.get("score"),
        "factor_breakdown": scored.get("factor_breakdown"),
        "action": scored.get("action"),
        "allow_trade": scored.get("allow_trade"),
    }


def evaluate_mandatory_buy_conditions(
    *,
    symbol: str,
    analysis: AnalysisSnapshot,
    market: MarketSnapshot,
    mtf: dict[str, Any] | None,
    scored: dict[str, Any],
    portfolio: Any | None,
    requested_mode: str,
    cfg: MandatoryConditionsConfig | None = None,
    risk_per_trade_pct: float = 1.0,
    max_position_frac: float = 0.25,
    price: float | None = None,
    signal_id: str | None = None,
    strategy_eval: dict[str, Any] | None = None,
    market_detection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate all §9.2 gates for an executable BUY candidate."""
    cfg = (cfg or MandatoryConditionsConfig()).normalized()
    sid = signal_id or new_signal_id()
    results: list[ConditionResult] = []
    mtf = mtf or {}
    reg = analysis.regression or {}
    channel = reg.get("channel_signals") or {}
    book = market.order_book or {}
    sec = security_state()
    strategy_eval = strategy_eval or {}
    market_detection = market_detection or {}

    # Portfolio context
    quote = float(getattr(portfolio, "quote_usdt", 0) or 0) if portfolio is not None else 0.0
    equity = float(getattr(portfolio, "equity_usdt", quote) or quote) if portfolio is not None else quote
    starting = float(getattr(portfolio, "starting_capital_usdt", equity) or equity) if portfolio is not None else equity
    position = None
    open_count = 0
    max_positions = max(1, int(os.getenv("MAX_SIMULTANEOUS_POSITIONS") or 6))
    if portfolio is not None:
        try:
            position = portfolio.position_for(symbol)  # type: ignore[attr-defined]
            open_count = int(portfolio.open_position_count())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            position = getattr(portfolio, "position", None)
            open_count = 1 if position is not None else 0
    pending = list(getattr(portfolio, "pending_orders", None) or []) if portfolio is not None else []
    fills = list(getattr(portfolio, "fills", None) or []) if portfolio is not None else []

    size = _position_size_usdt(
        equity_usdt=equity,
        available_quote=quote,
        stop_loss_pct=cfg.stop_loss_pct,
        risk_per_trade_pct=risk_per_trade_pct,
        max_position_frac=max_position_frac,
    )

    # 1) Trade TF confirmation — direction (default 30m) + confirmation (default 15m).
    # 1h/5m are not required for entry under the 15m/30m pipeline upgrade.
    direction = mtf.get("direction") if isinstance(mtf.get("direction"), dict) else {}
    confirmation = mtf.get("confirmation") if isinstance(mtf.get("confirmation"), dict) else {}
    conf = mtf.get("confluence") or {}
    mtf_cfg = mtf.get("config") if isinstance(mtf.get("config"), dict) else {}
    dir_tf = str(mtf_cfg.get("direction_timeframe") or "30m")
    conf_tf = str(mtf_cfg.get("confirmation_timeframe") or "15m")
    winner_meta = strategy_eval.get("winner") if isinstance(strategy_eval.get("winner"), dict) else {}
    soft_live = bool(strategy_eval.get("soft_live_winner") or (winner_meta or {}).get("soft_live"))
    live_mode = str(requested_mode or os.getenv("TRADING_MODE") or "").strip().lower() == "live"
    soft_htf_on = (os.getenv("LIVE_SOFT_HTF") or "1").strip().lower() in {"1", "true", "yes", "on"}
    fut_confluence = _futures_mtf_confluence_ok(
        mtf if isinstance(mtf, dict) else {},
        scored if isinstance(scored, dict) else {},
    )
    h1_ok = True
    h1_detail = "mtf_unavailable"
    if mtf.get("ready") and conf.get("veto"):
        h1_ok = False
        h1_detail = f"veto:{conf.get('veto_reason')}"
    elif fut_confluence and mtf.get("ready"):
        # Futures long/short: both TFs agree — do not require spot-era bullish-only HTF.
        h1_ok = True
        h1_detail = (
            f"futures_mtf_aligned {dir_tf}={direction.get('bias')} {conf_tf}={confirmation.get('bias')}"
        )
    elif mtf.get("ready"):
        if conf.get("veto"):
            h1_ok = False
            h1_detail = f"veto:{conf.get('veto_reason')}"
        elif cfg.require_h1_bullish_for_buy and direction.get("bias") != "bullish":
            # Allow direction-neutral when 15m confirmation bullish + EMA/soft/volume.
            m15_bias = str(confirmation.get("bias") or "")
            dir_ema_ok = bool(direction.get("ema_alignment_bullish"))
            vals_htf = ((analysis.indicators or {}) if analysis else {}).get("values") or {}
            vol_htf = float(vals_htf.get("volume_ratio") or (market.volume or {}).get("ratio") or 0)
            vbr_vol_ok = vol_htf >= 1.5 or bool(vals_htf.get("volume_breakout"))
            soft_ok = (
                soft_htf_on
                and live_mode
                and m15_bias == "bullish"
                and (soft_live or dir_ema_ok or vbr_vol_ok)
                and str(direction.get("bias") or "") in {"neutral", "flat", ""}
            )
            if soft_ok:
                h1_ok = True
                h1_detail = (
                    f"soft_live_htf:{dir_tf}={direction.get('bias')} {conf_tf}={m15_bias} "
                    f"ema_align={dir_ema_ok} soft_winner={soft_live} vbr_vol={vbr_vol_ok}"
                )
            else:
                h1_ok = False
                h1_detail = f"{dir_tf}_bias={direction.get('bias')}"
        elif cfg.require_m15_not_bearish and confirmation.get("bias") == "bearish":
            h1_ok = False
            h1_detail = f"{conf_tf}_bias={confirmation.get('bias')}"
        else:
            h1_detail = f"{dir_tf}={direction.get('bias')} {conf_tf}={confirmation.get('bias')}"
    else:
        h1_ok = False
        h1_detail = "mtf_not_ready"
    results.append(ConditionResult("higher_timeframe_confirmation", h1_ok, h1_detail))

    # 2) Primary strategy setup — §11 Step 1 opportunity and/or §10 winner (never RSI-alone)
    buy_codes = list(channel.get("buy_candidates") or [])
    winner = strategy_eval.get("winner") if isinstance(strategy_eval, dict) else None
    opp = bool(market_detection.get("opportunity_detected"))
    setup_ok = bool(
        opp
        or (winner and winner.get("strategy_id"))
        or strategy_eval.get("any_primary_setup")
        or (
            buy_codes
            and conf.get("buy_candidate")
            and (reg.get("near_lower") or "lower_channel_reclaim" in buy_codes)
        )
        or fut_confluence
    )
    results.append(
        ConditionResult(
            "primary_strategy_setup",
            setup_ok,
            f"opp={opp} winner={(winner or {}).get('strategy_id')} channel={buy_codes} "
            f"mtf_buy={bool(conf.get('buy_candidate'))} futures_confluence={fut_confluence}",
        )
    )

    # 3) Regression Trend Engine — data ready AND buy signal (hard gate for all trades)
    reg_ready = bool(reg.get("ready"))
    reg_reason = str(reg.get("reason") or "")
    data_ok = reg_ready and reg_reason not in {"insufficient_candles", "insufficient_data"}
    buy_codes = [str(c) for c in list(channel.get("buy_candidates") or [])]
    active_codes = [str(c) for c in list(channel.get("active_codes") or [])]
    setup_hit = any(
        c in REGRESSION_BUY_SETUP_CODES
        or (c.startswith("reg5_4_") and "down" not in c and "exit" not in c and "warn" not in c)
        for c in (buy_codes + active_codes)
    )
    cls = str(reg.get("classification") or "")
    trend = str(reg.get("trend") or "")
    class_buy = cls in {"bullish", "neutral_bullish"} or trend in {"up", "bullish"}
    near_lower = bool(reg.get("near_lower"))
    # Factor path: prefer real setup codes over bare "regression_bullish" classification vote
    factors = scored.get("factor_breakdown") or scored.get("factors") or []
    factor_setup = False
    factor_class_only = False
    if isinstance(factors, list):
        for f in factors:
            if not isinstance(f, dict):
                continue
            if str(f.get("factor") or "") != "regression_trend":
                continue
            if str(f.get("side") or "").lower() != "buy":
                continue
            code = str(f.get("code") or "")
            if code in REGRESSION_BUY_SETUP_CODES or code.startswith("reg5_4_"):
                factor_setup = True
            elif code in {"regression_bullish", "reg_near_lower_uptrend"} or "bullish" in code:
                factor_class_only = True
    struct_buy = bool(near_lower and class_buy)
    # VBR volume-breakout hold: strong surge + bullish regression counts as setup
    # (classic reclaim/retest often never prints on vertical pumps — MINA-class miss).
    vals = ((analysis.indicators or {}) if analysis else {}).get("values") or {}
    vol_ratio = float(vals.get("volume_ratio") or (market.volume or {}).get("ratio") or 0)
    if vol_ratio < 1.5:
        try:
            from spot_ta_bot.modules.market_scanner import load_results, normalize_symbol

            sym_raw = normalize_symbol(str(getattr(market, "symbol", "") or ""))
            for row in (load_results() or {}).get("rows") or []:
                if normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or "")) == sym_raw:
                    vol_ratio = max(vol_ratio, float(row.get("volume_ratio") or 0))
                    break
        except Exception:  # noqa: BLE001
            pass
    vbr_break_hold = bool(
        class_buy
        and (vol_ratio >= 2.0 or bool(vals.get("volume_breakout")))
        and not bool(reg.get("near_upper"))
    )
    # Strategy C winner (including optional-structure soft C) counts as regression setup
    # so §9.2 regression_valid tracks primary_strategy_setup instead of double-blocking.
    winner_id = str((winner or {}).get("strategy_id") or "")
    vbr_c_setup = bool(
        winner_id == "strategy_c_volume_breakout_retest"
        and class_buy
        and not bool(reg.get("near_upper"))
    )
    # VBR strict: classification alone / soft factor_buy is not enough — need a channel setup
    # OR a documented volume-breakout hold OR Strategy C winner setup.
    import os as _os

    vbr_strict = (_os.getenv("VBR_STRICT_STRATEGY") or "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    require_setup = vbr_strict or (_os.getenv("REG_REQUIRE_SETUP") or "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if require_setup:
        has_reg_buy_signal = bool(
            setup_hit or factor_setup or struct_buy or vbr_break_hold or vbr_c_setup
        )
    else:
        has_reg_buy_signal = bool(
            setup_hit
            or factor_setup
            or factor_class_only
            or struct_buy
            or vbr_break_hold
            or vbr_c_setup
        )
    if cfg.require_regression_trend_signal:
        reg_ok = data_ok and has_reg_buy_signal
        # Futures long/short confluence does not require spot-era bullish regression reclaim.
        if fut_confluence and data_ok:
            reg_ok = True
        reg_detail = (
            f"ready={reg_ready} reason={reg_reason or 'ok'} class={cls} "
            f"buy_codes={buy_codes} setup={setup_hit} factor_setup={factor_setup} "
            f"near_lower={near_lower} vbr_c_setup={vbr_c_setup} "
            f"require_setup={int(require_setup)} signal_ok={has_reg_buy_signal} "
            f"futures_confluence={fut_confluence}"
        )
    else:
        reg_ok = data_ok
        reg_detail = f"ready={reg_ready} reason={reg_reason or 'ok'} classification={cls} require_signal=0"
    results.append(ConditionResult("regression_valid", reg_ok, reg_detail))

    # 4) Spread and liquidity
    spread = float(book.get("spread_bps") or 0)
    depth = float(book.get("depth_quote") or book.get("liquidity_quote") or 0)
    spread_ok = spread <= 0 or spread <= cfg.max_spread_bps
    liq_ok = depth <= 0 or depth >= cfg.min_liquidity_quote
    # Require known good book when mid present
    if book.get("mid") and spread <= 0 and depth <= 0:
        micro_ok = False
        micro_detail = "order_book_incomplete"
    else:
        micro_ok = spread_ok and liq_ok
        micro_detail = f"spread_bps={spread:.2f} depth={depth:.0f}"
    results.append(ConditionResult("spread_and_liquidity", micro_ok, micro_detail))

    # 5) Expected net profit after fees + slippage
    expected_gross = size * (cfg.take_profit_pct / 100.0)
    round_trip_fee = size * cfg.taker_fee_rate * 2.0
    slippage_cost = size * (cfg.slippage_bps_one_way / 10_000.0) * 2.0
    expected_net = expected_gross - round_trip_fee - slippage_cost
    net_ok = size >= cfg.min_position_usdt and expected_net > 0
    results.append(
        ConditionResult(
            "expected_net_profit_positive",
            net_ok,
            f"gross={expected_gross:.4f} fees={round_trip_fee:.4f} slip={slippage_cost:.4f} net={expected_net:.4f} size={size:.2f}",
        )
    )

    # 6) Risk/Reward minimum
    rr = (cfg.take_profit_pct / cfg.stop_loss_pct) if cfg.stop_loss_pct > 0 else 0.0
    rr_ok = rr >= cfg.min_rr
    results.append(ConditionResult("risk_reward_minimum", rr_ok, f"rr={rr:.3f} min={cfg.min_rr}"))

    # 7) Sufficient balance
    bal_ok = quote >= max(cfg.min_position_usdt, size) and size >= cfg.min_position_usdt
    results.append(
        ConditionResult(
            "sufficient_balance",
            bal_ok,
            f"quote={quote:.2f} size={size:.2f} equity={equity:.2f}",
        )
    )

    # 8) No conflicting open position or entry order on THIS symbol;
    #    also respect max simultaneous positions across the book.
    open_entry = [
        o
        for o in pending
        if getattr(o, "status", "open") == "open"
        and getattr(o, "side", "") == "buy"
        and str(getattr(o, "symbol", symbol) or "").replace("/", "")
        == str(symbol or "").replace("/", "")
    ]
    same_symbol_conflict = position is not None or bool(open_entry)
    at_max = open_count >= max_positions and position is None
    conflict = same_symbol_conflict or at_max
    results.append(
        ConditionResult(
            "no_conflicting_position_or_entry",
            not conflict,
            f"position={'yes' if position else 'no'} open_buy_orders={len(open_entry)} "
            f"open_positions={open_count}/{max_positions}",
        )
    )

    # 9) Daily loss limit
    day_pnl = _daily_realized_pnl(fills)
    max_loss_usdt = (
        float(cfg.max_daily_loss_usdt)
        if cfg.max_daily_loss_usdt is not None
        else starting * (cfg.max_daily_loss_pct / 100.0)
    )
    # day_pnl negative means loss
    loss_hit = day_pnl <= -abs(max_loss_usdt) if max_loss_usdt > 0 else False
    results.append(
        ConditionResult(
            "daily_loss_limit",
            not loss_hit,
            f"day_pnl={day_pnl:.4f} max_loss_usdt={max_loss_usdt:.4f}",
        )
    )

    # 10) Execution mode and legal authorization
    # Futures: FUTURES_LIVE_ENABLED path (spot LIVE_TRADING_ENABLED stays false by design).
    mode = (requested_mode or "simulation").lower()
    if mode in {"simulation", "paper", "backtest"}:
        mode_ok = True
        mode_detail = f"mode={mode}_permitted"
    elif mode == "live":
        mode_ok, live_reason = live_execution_authorized()
        mode_detail = f"live allowed={mode_ok} reason={live_reason} spot_sec={sec.reason}"
    else:
        mode_ok = False
        mode_detail = f"unknown_mode={mode}"
    results.append(ConditionResult("execution_mode_and_legal", mode_ok, mode_detail))

    all_passed = all(r.passed for r in results)
    failed = [r.id for r in results if not r.passed]
    snapshot = build_analysis_snapshot(
        signal_id=sid,
        symbol=symbol,
        analysis=analysis,
        market=market,
        mtf=mtf,
        scored=scored,
        price=price,
    )

    return {
        "section": "9.2_mandatory_signal_conditions",
        "sections": ["9_signal_generation_engine", "9.1_signal_scoring", "9.2_mandatory_signal_conditions"],
        "signal_id": sid,
        "symbol": symbol,
        "executable_buy_candidate": all_passed,
        "all_passed": all_passed,
        "failed": failed,
        "conditions": [r.as_dict() for r in results],
        "economics": {
            "position_size_usdt": round(size, 4),
            "expected_gross_usdt": round(expected_gross, 6),
            "round_trip_fee_usdt": round(round_trip_fee, 6),
            "slippage_cost_usdt": round(slippage_cost, 6),
            "expected_net_usdt": round(expected_net, 6),
            "rr": round(rr, 4),
            "min_rr": cfg.min_rr,
        },
        "analysis_snapshot": snapshot,
        "config": cfg.as_dict(),
        "note": "All mandatory conditions must pass before an executable BUY candidate.",
    }


def apply_mandatory_gate_to_scored(
    scored: dict[str, Any],
    mandatory: dict[str, Any],
) -> dict[str, Any]:
    """Attach mandatory results; demote BUY if any gate fails."""
    out = dict(scored)
    out["signal_id"] = mandatory.get("signal_id")
    out["mandatory_conditions"] = {
        k: mandatory.get(k)
        for k in (
            "section",
            "executable_buy_candidate",
            "all_passed",
            "failed",
            "conditions",
            "economics",
            "note",
            "config",
        )
    }
    out["analysis_snapshot"] = mandatory.get("analysis_snapshot")
    out["executable_buy_candidate"] = bool(mandatory.get("executable_buy_candidate"))

    reasons = list(out.get("reasons") or [])
    if out.get("action") == "buy" and not mandatory.get("all_passed"):
        out["allow_trade"] = False
        out["action"] = "hold"
        out["executable_buy_candidate"] = False
        failed = mandatory.get("failed") or []
        reasons.append("mandatory_conditions_failed")
        reasons.extend(f"mandatory:{f}" for f in failed)
        # Rebuild TradeSignal if present
        sig = out.get("signal")
        if isinstance(sig, TradeSignal):
            out["signal"] = TradeSignal(
                action="hold",
                symbol=sig.symbol,
                confidence=sig.confidence,
                reasons=tuple(reasons),
                allow_trade=False,
                confirmations=sig.confirmations,
                required_confirmations=sig.required_confirmations,
                factor_breakdown=sig.factor_breakdown,
                inputs_used=sig.inputs_used,
                section=sig.section,
                signal_id=str(mandatory.get("signal_id") or getattr(sig, "signal_id", "") or ""),
            )
    else:
        # Stamp signal_id onto existing signal
        sig = out.get("signal")
        if isinstance(sig, TradeSignal):
            out["signal"] = TradeSignal(
                action=sig.action,
                symbol=sig.symbol,
                confidence=sig.confidence,
                reasons=sig.reasons,
                allow_trade=sig.allow_trade,
                confirmations=sig.confirmations,
                required_confirmations=sig.required_confirmations,
                factor_breakdown=sig.factor_breakdown,
                inputs_used=sig.inputs_used,
                section=sig.section,
                signal_id=str(mandatory.get("signal_id") or getattr(sig, "signal_id", "") or ""),
            )
        if out.get("action") == "buy" and mandatory.get("all_passed"):
            reasons.append("mandatory_conditions_passed")

    out["reasons"] = reasons
    return out


def _history_path() -> Path:
    raw = (
        os.getenv("SIGNAL_SNAPSHOT_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base / "signal_snapshots.json"


def persist_signal_snapshot(mandatory: dict[str, Any], *, limit: int = 500) -> dict[str, Any]:
    """Retain complete analysis snapshots keyed by unique signal_id."""
    path = _history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {"ok": True, "snapshots": []}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            existing = {"ok": True, "snapshots": []}
    snaps = list(existing.get("snapshots") or [])
    entry = {
        "signal_id": mandatory.get("signal_id"),
        "symbol": mandatory.get("symbol"),
        "executable_buy_candidate": mandatory.get("executable_buy_candidate"),
        "failed": mandatory.get("failed"),
        "conditions": mandatory.get("conditions"),
        "economics": mandatory.get("economics"),
        "analysis_snapshot": mandatory.get("analysis_snapshot"),
        "saved_at": time.time(),
    }
    # Upsert by signal_id
    snaps = [s for s in snaps if s.get("signal_id") != entry["signal_id"]]
    snaps.append(entry)
    if limit and len(snaps) > limit:
        snaps = snaps[-limit:]
    payload = {"ok": True, "snapshots": snaps, "updated_at": time.time()}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)
    return {"ok": True, "path": str(path), "count": len(snaps), "signal_id": entry["signal_id"]}


def load_signal_snapshots(*, limit: int = 100) -> dict[str, Any]:
    path = _history_path()
    if not path.is_file():
        return {"ok": True, "snapshots": [], "path": str(path)}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {"ok": True, "snapshots": [], "path": str(path)}
    snaps = list(raw.get("snapshots") or [])
    if limit:
        snaps = snaps[-limit:]
    return {"ok": True, "snapshots": snaps, "path": str(path), "updated_at": raw.get("updated_at")}
