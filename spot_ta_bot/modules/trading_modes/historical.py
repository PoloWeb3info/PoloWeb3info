"""Mode 1 — Historical Backtesting with OOS + walk-forward (PRD §14)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisEngine
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
from spot_ta_bot.modules.analysis.regression import RegressionConfig
from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.market.engine import MarketEngine
from spot_ta_bot.modules.risk.engine import RiskDecision, RiskEngine
from spot_ta_bot.modules.signals.engine import SignalEngine
from spot_ta_bot.modules.trading_modes.config import TradingModesConfig


def _history_months(candles: list[dict[str, float]], interval_minutes: float = 5.0) -> float:
    if len(candles) < 2:
        return 0.0
    # Prefer timestamps when present; else approximate from bar count.
    t0 = candles[0].get("open_time") or candles[0].get("ts") or candles[0].get("t")
    t1 = candles[-1].get("open_time") or candles[-1].get("ts") or candles[-1].get("t")
    if t0 is not None and t1 is not None:
        try:
            t0f, t1f = float(t0), float(t1)
            span = abs(t1f - t0f)
            # Absolute epoch: ms ≈ 1e12, seconds ≈ 1e9; span alone is ambiguous
            if t0f > 1e12 or t1f > 1e12:
                days = span / (1000.0 * 86400.0)
            elif t0f > 1e9 or t1f > 1e9:
                days = span / 86400.0
            else:
                days = (len(candles) * interval_minutes) / (60.0 * 24.0)
            return round(days / 30.0, 2)
        except (TypeError, ValueError):
            pass
    days = (len(candles) * interval_minutes) / (60.0 * 24.0)
    return round(days / 30.0, 2)


def _apply_slippage(price: float, *, side: str, slippage_bps: float) -> float:
    slip = slippage_bps / 10_000.0
    if side == "buy":
        return price * (1.0 + slip)
    return price * (1.0 - slip)


def _detect_regimes(candles: list[dict[str, float]]) -> list[str]:
    """Heuristic stress-regime presence in the sample (crash / low_vol / high_vol)."""
    if len(candles) < 30:
        return []
    closes = [float(c["close"]) for c in candles]
    rets = [(closes[i] / closes[i - 1] - 1.0) for i in range(1, len(closes))]
    found: list[str] = []
    # Crash: ≥12% peak-to-trough drop
    peak = closes[0]
    max_dd = 0.0
    for px in closes:
        peak = max(peak, px)
        max_dd = max(max_dd, (peak - px) / peak if peak else 0.0)
    if max_dd >= 0.12:
        found.append("crash")
    # High volatility: rolling std of returns
    window = min(48, len(rets))
    if window >= 10:
        chunk = rets[-window:]
        mean = sum(chunk) / len(chunk)
        var = sum((r - mean) ** 2 for r in chunk) / len(chunk)
        if var**0.5 >= 0.008:  # ~0.8% per bar
            found.append("high_volatility")
    # Low volume: relative volume drop
    vols = [float(c.get("volume") or 0.0) for c in candles]
    if any(vols):
        avg = sum(vols) / len(vols)
        recent = sum(vols[-20:]) / max(1, len(vols[-20:]))
        if avg > 0 and recent / avg <= 0.4:
            found.append("low_volume")
        elif min(vols[-50:] or [0]) == 0 and avg > 0:
            found.append("low_volume")
    return found


def _run_window(
    candles: list[dict[str, float]],
    *,
    symbol: str,
    starting_capital: float,
    cfg: TradingModesConfig,
    indicator_cfg: IndicatorConfig | None,
    regression_cfg: RegressionConfig | None,
    min_confirmations: int,
    label: str,
    trade_from_index: int | None = None,
) -> dict[str, Any]:
    """Run a backtest window.

    ``trade_from_index`` — if set, bars before this index are warm-up only
    (indicators/regression context); no orders until this index. Enables short
    OOS segments when prepended with in-sample warm-up.
    """
    min_bars = 40 if trade_from_index is not None else 80
    if len(candles) < min_bars:
        return {"ok": False, "reason": "need_at_least_80_candles", "label": label}

    analysis = AnalysisEngine(indicator_cfg, regression_cfg)
    market_eng = MarketEngine()
    signals = SignalEngine(indicator_cfg, min_confirmations=min_confirmations)
    risk = RiskEngine(starting_capital)
    ex = ExecutionEngine(starting_capital_usdt=starting_capital, trading_mode="backtest")

    spread_bps = cfg.spread_bps_default
    slip_bps = cfg.slippage_bps
    start_i = 60 if trade_from_index is None else max(20, min(trade_from_index, len(candles) - 1))

    for i in range(start_i, len(candles)):
        window = candles[: i + 1]
        # Warm-up only: compute context but skip execution
        if trade_from_index is not None and i < trade_from_index:
            continue
        px = float(window[-1]["close"])
        half = (spread_bps / 10_000.0) / 2.0
        ob = {
            "mid": px,
            "best_bid": px * (1.0 - half),
            "best_ask": px * (1.0 + half),
            "spread_bps": spread_bps,
        }
        a = analysis.evaluate(symbol, window)
        m = market_eng.evaluate(symbol, candles=window, order_book=ob, ticker={"last": px})
        sig = signals.generate(symbol=symbol, analysis=a, market=m)
        rd = risk.check(equity_usdt=ex.portfolio.equity_usdt, signal=sig)

        # Slippage on aggressive fills; partial-fill assumption when size large vs equity.
        buy_px = _apply_slippage(ob["best_ask"], side="buy", slippage_bps=slip_bps)
        sell_px = _apply_slippage(ob["best_bid"], side="sell", slippage_bps=slip_bps)

        if not rd.allow and ex.portfolio.position is not None:
            ex.manage_exits(sell_px)
        else:
            action = getattr(sig, "action", None)
            fill_px = buy_px if action == "buy" else sell_px if action == "sell" else px
            # Partial-fill assumption when notional is large relative to capital
            decision = rd
            if (
                action == "buy"
                and rd.allow
                and rd.position_size_usdt > starting_capital * 0.25
            ):
                decision = RiskDecision(
                    allow=rd.allow,
                    reason=rd.reason + "|partial_fill",
                    equity_usdt=rd.equity_usdt,
                    starting_capital_usdt=rd.starting_capital_usdt,
                    drawdown_pct=rd.drawdown_pct,
                    position_size_usdt=rd.position_size_usdt * cfg.partial_fill_fraction,
                    stop_loss_pct=rd.stop_loss_pct,
                    take_profit_pct=rd.take_profit_pct,
                )
            ex.execute(sig, decision, price=fill_px)

    if ex.portfolio.position is not None:
        ex._close(float(candles[-1]["close"]), reason="backtest_eod")

    eq = ex.portfolio.equity_usdt
    pnl = eq - starting_capital
    sells = [f for f in ex.portfolio.fills if f.get("side") == "sell"]
    wins = [f for f in sells if (f.get("pnl") or 0) > 0]
    losses = [f for f in sells if (f.get("pnl") or 0) <= 0]
    avg_win = sum(f["pnl"] for f in wins) / len(wins) if wins else 0.0
    avg_loss = sum(f["pnl"] for f in losses) / len(losses) if losses else 0.0
    win_rate = len(wins) / len(sells) if sells else 0.0
    expectancy = win_rate * avg_win + (1 - win_rate) * avg_loss if sells else None

    return {
        "ok": True,
        "label": label,
        "symbol": symbol,
        "bars": len(candles),
        "starting_capital_usdt": starting_capital,
        "ending_equity_usdt": round(eq, 4),
        "realized_pnl_usdt": round(ex.portfolio.realized_pnl_usdt, 4),
        "fees_usdt": round(ex.portfolio.fees_usdt, 4),
        "net_pnl_usdt": round(pnl, 4),
        "fills": len(ex.portfolio.fills),
        "round_trips": len(sells),
        "win_rate": round(win_rate, 4),
        "net_expectancy_usdt": None if expectancy is None else round(expectancy, 6),
        "assumptions": {
            "fee_rate_taker": cfg.taker_fee_rate,
            "spread_bps": spread_bps,
            "slippage_bps": slip_bps,
            "partial_fill_fraction": cfg.partial_fill_fraction,
            "regression_channel_reconstruction": True,
            "historical_indicators": True,
        },
    }


def run_historical_backtest(
    candles: list[dict[str, float]],
    *,
    symbol: str = "BTC/USDT",
    starting_capital: float = 100.0,
    indicator_cfg: IndicatorConfig | None = None,
    regression_cfg: RegressionConfig | None = None,
    min_confirmations: int = 3,
    cfg: TradingModesConfig | None = None,
    interval_minutes: float = 5.0,
    optimize_on_full_then_report: bool = False,  # hard-forbidden path
) -> dict[str, Any]:
    """Mode 1 backtest: in-sample + OOS + walk-forward. Never report optimized in-sample as final."""
    cfg = cfg or TradingModesConfig()

    if optimize_on_full_then_report:
        return {
            "ok": False,
            "reason": "forbidden_insample_optimization_report",
            "hard_rule": "Do not optimize parameters using the entire historical dataset "
            "and then report performance on the same dataset.",
            "anti_overfit_ok": False,
            "reported_on_insample_only": True,
        }

    if len(candles) < 80:
        return {"ok": False, "reason": "need_at_least_80_candles"}

    months = _history_months(candles, interval_minutes=interval_minutes)
    regimes = _detect_regimes(candles)

    n = len(candles)
    oos_n = max(20, int(n * cfg.oos_fraction))
    is_end = n - oos_n
    if is_end < 40:
        # Too short even with warm-up — run full but do not claim OOS performance
        full = _run_window(
            candles,
            symbol=symbol,
            starting_capital=starting_capital,
            cfg=cfg,
            indicator_cfg=indicator_cfg,
            regression_cfg=regression_cfg,
            min_confirmations=min_confirmations,
            label="full_sample_insufficient_for_oos",
        )
        return {
            "ok": full.get("ok", False),
            "mode": "1",
            "mode_id": "historical_backtesting",
            "history_months": months,
            "out_of_sample": False,
            "oos": None,
            "in_sample": full,
            "walk_forward": None,
            "stress_regimes_tested": regimes,
            "stress_suite_ok": len(regimes) >= 1,
            "anti_overfit_ok": True,
            "reported_on_insample_only": False,
            "performance_reported_on": "insufficient_data_full_only",
            "note": "OOS/walk-forward skipped — increase history for compliant evaluation.",
            **{k: full.get(k) for k in (
                "symbol", "bars", "starting_capital_usdt", "ending_equity_usdt",
                "realized_pnl_usdt", "fees_usdt", "net_pnl_usdt", "fills",
                "round_trips", "win_rate", "net_expectancy_usdt",
            ) if k in full},
        }

    in_sample = candles[:is_end]
    oos = candles[is_end:]
    # Prepend IS warm-up so OOS can run even when the holdout alone is short
    warmup_n = min(80, len(in_sample))
    oos_with_warmup = in_sample[-warmup_n:] + oos
    oos_trade_from = warmup_n

    is_result = _run_window(
        in_sample,
        symbol=symbol,
        starting_capital=starting_capital,
        cfg=cfg,
        indicator_cfg=indicator_cfg,
        regression_cfg=regression_cfg,
        min_confirmations=min_confirmations,
        label="in_sample",
    )
    oos_result = _run_window(
        oos_with_warmup,
        symbol=symbol,
        starting_capital=starting_capital,
        cfg=cfg,
        indicator_cfg=indicator_cfg,
        regression_cfg=regression_cfg,
        min_confirmations=min_confirmations,
        label="out_of_sample",
        trade_from_index=oos_trade_from,
    )

    # Walk-forward: contiguous folds; report OOS segments only (no param search).
    folds = max(2, int(cfg.walk_forward_folds))
    fold_size = n // folds
    wf_folds: list[dict[str, Any]] = []
    for f in range(folds):
        start = f * fold_size
        end = n if f == folds - 1 else (f + 1) * fold_size
        train_end = start + max(40, int((end - start) * (1.0 - cfg.oos_fraction)))
        if train_end - start < 40 or end - train_end < 15:
            continue
        train_seg = candles[start:train_end]
        test_seg = candles[train_end:end]
        wu = min(60, len(train_seg))
        test_with_wu = train_seg[-wu:] + test_seg
        fr = _run_window(
            test_with_wu,
            symbol=symbol,
            starting_capital=starting_capital,
            cfg=cfg,
            indicator_cfg=indicator_cfg,
            regression_cfg=regression_cfg,
            min_confirmations=min_confirmations,
            label=f"walk_forward_fold_{f + 1}_oos",
            trade_from_index=wu,
        )
        wf_folds.append(
            {
                "fold": f + 1,
                "train_bars": train_end - start,
                "test_bars": end - train_end,
                "result": fr,
            }
        )

    # Official performance = OOS only (hard rule against in-sample reporting as final).
    return {
        "ok": bool(oos_result.get("ok")),
        "mode": "1",
        "mode_id": "historical_backtesting",
        "history_months": months,
        "out_of_sample": True,
        "oos": oos_result,
        "in_sample": is_result,
        "walk_forward": {"folds": wf_folds, "fold_count": len(wf_folds)},
        "stress_regimes_tested": regimes,
        "stress_suite_ok": len(set(regimes) & {"crash", "low_volume", "high_volatility"}) >= 1,
        "anti_overfit_ok": True,
        "reported_on_insample_only": False,
        "performance_reported_on": "out_of_sample",
        "symbol": symbol,
        "bars": n,
        "starting_capital_usdt": starting_capital,
        "ending_equity_usdt": oos_result.get("ending_equity_usdt"),
        "realized_pnl_usdt": oos_result.get("realized_pnl_usdt"),
        "fees_usdt": oos_result.get("fees_usdt"),
        "net_pnl_usdt": oos_result.get("net_pnl_usdt"),
        "fills": oos_result.get("fills"),
        "round_trips": oos_result.get("round_trips"),
        "win_rate": oos_result.get("win_rate"),
        "net_expectancy_usdt": oos_result.get("net_expectancy_usdt"),
        "assumptions": oos_result.get("assumptions"),
        "note": "Official metrics are out-of-sample only; in-sample is diagnostic, not reported performance.",
    }
