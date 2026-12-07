"""Strategy C structure optional — extension/retest soft so score path can win."""

from __future__ import annotations

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.mandatory_conditions import evaluate_mandatory_buy_conditions
from spot_ta_bot.modules.strategy_management import evaluate_strategy_c


def _analysis(*, close: float = 100.0, atr: float = 1.0) -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": close,
                "ema_trend": "bullish",
                "rsi": 58.0,
                "macd_hist": 0.01,
                "volume_ratio": 1.2,
                "volume_breakout": False,
                "atr": atr,
                "bullish_candle": True,
                "change_24h_pct": 8.0,
            },
        },
        regression={
            "ready": True,
            "classification": "bullish",
            "trend": "up",
            "near_upper": False,
            "near_lower": False,
            "channel_signals": {"buy_candidates": [], "active_codes": []},
        },
    )


def _market(*, resistance: float = 91.6) -> MarketSnapshot:
    # close 100, res 91.6, atr 1 → ext_atr ≈ 8.4 (live BTC-style)
    return MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        market_structure={
            "breakout_retest": {
                "breakouts": [{"code": "breakout_resistance", "direction": "up"}],
                "retests": [],
            }
        },
        support_resistance={"resistance": resistance, "support": 88.0},
        volume={"ratio": 1.2, "change_24h_pct": 8.0},
        order_book={"spread_bps": 5.0, "depth_quote": 500_000, "mid": 100.0},
        ticker={"price_change_pct": 8.0},
    )


def _mtf() -> dict:
    return {
        "ready": True,
        "direction": {"bias": "bullish", "strength": "moderate"},
        "confirmation": {"bias": "bullish", "strength": "strong"},
        "execution": {"bias": "bullish"},
        "confluence": {},
    }


def _cfg() -> dict:
    return {
        "enabled": True,
        "indicator_parameters": {
            "min_volume_ratio": 0.0,
            "max_entry_change_24h_pct": 12.0,
            "max_chase_change_24h_pct": 22.0,
            "max_extension_atr": 2.5,
            "max_spread_bps": 50.0,
        },
        "risk_reward": {"stop_loss_pct": 1.0, "tp1_rr": 1.5, "take_profit_pct": 1.5},
        "_equity_usdt": 300,
    }


def test_c_valid_when_structure_optional_despite_high_ext(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRATEGY_C_OPTIONAL", "1")
    monkeypatch.setenv("VBR_STRICT_STRATEGY", "1")
    ev = evaluate_strategy_c(
        analysis=_analysis(),
        market=_market(),
        mtf=_mtf(),
        cfg=_cfg(),
    )
    ext = next(c for c in ev.conditions if c.id == "breakout_not_excessively_extended")
    retest = next(c for c in ev.conditions if c.id == "retest_confirms_support")
    assert ext.passed is False
    assert "optional=on" in (ext.detail or "")
    assert retest.passed is False
    assert ev.valid is True
    assert "structure_optional" in ev.reasons


def test_c_invalid_when_structure_required(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRATEGY_C_OPTIONAL", "0")
    ev = evaluate_strategy_c(
        analysis=_analysis(),
        market=_market(),
        mtf=_mtf(),
        cfg=_cfg(),
    )
    assert ev.valid is False


def test_c_still_rejects_absolute_chase_when_optional(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRATEGY_C_OPTIONAL", "1")
    analysis = _analysis()
    analysis.indicators["values"]["change_24h_pct"] = 28.0
    market = _market()
    market.volume["change_24h_pct"] = 28.0
    market.ticker["price_change_pct"] = 28.0
    ev = evaluate_strategy_c(
        analysis=analysis,
        market=market,
        mtf=_mtf(),
        cfg=_cfg(),
    )
    assert ev.valid is False


def test_mandatory_passes_with_optional_c_winner(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRATEGY_C_OPTIONAL", "1")
    monkeypatch.setenv("VBR_STRICT_STRATEGY", "1")
    monkeypatch.setattr(
        "spot_ta_bot.modules.signals.mandatory_conditions.security_state",
        lambda: type(
            "S",
            (),
            {
                "live_orders_allowed": True,
                "reason": "authorized",
                "legal_requirements_verified": True,
            },
        )(),
    )
    scored = {
        "score": 82.25,
        "classification": "Qualified Candidate",
        "factor_breakdown": [],
        "action": "buy",
        "allow_trade": True,
    }
    strategy_eval = {
        "winner": {
            "strategy_id": "strategy_c_volume_breakout_retest",
            "valid": True,
            "score_hint": 71.0,
        },
        "any_primary_setup": True,
        "soft_live_winner": False,
    }
    out = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_analysis(),
        market=_market(),
        mtf=_mtf(),
        scored=scored,
        portfolio=None,
        requested_mode="simulation",
        strategy_eval=strategy_eval,
        market_detection={"opportunity_detected": False},
        price=100.0,
    )
    by_id = {c["id"]: c for c in out["conditions"]}
    assert by_id["primary_strategy_setup"]["passed"] is True
    assert by_id["regression_valid"]["passed"] is True
    assert "vbr_c_setup=True" in by_id["regression_valid"]["detail"]
    assert "primary_strategy_setup" not in out["failed"]
    assert "regression_valid" not in out["failed"]
