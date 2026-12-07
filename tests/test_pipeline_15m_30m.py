"""Pipeline upgrade: trades authorize from 15m + 30m signals only."""

from __future__ import annotations

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.analysis.multi_timeframe import MultiTimeframeConfig
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.mandatory_conditions import evaluate_mandatory_buy_conditions
from spot_ta_bot.modules.strategy_management import evaluate_strategy_c


def test_mtf_defaults_to_30m_15m() -> None:
    mtf = MultiTimeframeConfig().normalized()
    assert mtf.direction_timeframe == "30m"
    assert mtf.confirmation_timeframe == "15m"
    assert mtf.entry_timeframe == "15m"
    assert mtf.execution_timeframe == "15m"
    assert "30m" in mtf.timeframes and "15m" in mtf.timeframes
    assert "1h" not in mtf.required_timeframes
    assert set(mtf.required_timeframes) == {"30m", "15m"}


def test_strategy_c_uses_15m_confirm_not_5m_exec(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRATEGY_C_OPTIONAL", "1")
    analysis = AnalysisSnapshot(
        symbol="ORDI/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": 12.0,
                "atr": 0.2,
                "volume_ratio": 1.7,
                "volume_breakout": True,
                "bullish_candle": True,
                "change_24h_pct": 8.0,
            },
        },
        regression={
            "ready": True,
            "classification": "bullish",
            "trend": "up",
            "near_upper": False,
            "channel_signals": {"buy_candidates": [], "active_codes": []},
        },
    )
    market = MarketSnapshot(
        symbol="ORDI/USDT",
        ready=True,
        market_structure={
            "breakout_retest": {
                "breakouts": [{"code": "breakout_resistance", "direction": "up"}],
                "retests": [],
            }
        },
        support_resistance={"resistance": 11.0, "support": 10.0},
        volume={"ratio": 1.7, "change_24h_pct": 8.0},
        order_book={"spread_bps": 8.0, "depth_quote": 80_000, "mid": 12.0},
        ticker={"price_change_pct": 8.0},
    )
    # 30m bullish + 15m bullish; 5m-style exec bearish must NOT block.
    mtf = {
        "ready": True,
        "direction": {"bias": "bullish", "strength": "moderate"},
        "confirmation": {"bias": "bullish", "strength": "strong"},
        "execution": {"bias": "bearish"},
        "config": {"direction_timeframe": "30m", "confirmation_timeframe": "15m"},
    }
    cfg = {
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
    ev = evaluate_strategy_c(analysis=analysis, market=market, mtf=mtf, cfg=cfg)
    ltf = next(c for c in ev.conditions if c.id == "five_m_bullish_confirm")
    htf = next(c for c in ev.conditions if c.id == "regression_and_htf_agree")
    assert ltf.passed is True
    assert "confirm15m=bullish" in (ltf.detail or "")
    assert htf.passed is True
    assert ev.valid is True


def test_mandatory_htf_uses_30m_not_legacy_1h(monkeypatch) -> None:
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
    analysis = AnalysisSnapshot(
        symbol="ORDI/USDT",
        ready=True,
        indicators={"ready": True, "values": {"close": 12.0, "volume_ratio": 1.7}},
        regression={
            "ready": True,
            "classification": "bullish",
            "trend": "up",
            "near_upper": False,
            "channel_signals": {"buy_candidates": [], "active_codes": []},
        },
    )
    market = MarketSnapshot(
        symbol="ORDI/USDT",
        ready=True,
        order_book={"spread_bps": 5.0, "depth_quote": 100_000, "mid": 12.0, "liquidity_quote": 100_000},
    )
    mtf = {
        "ready": True,
        "direction": {"bias": "bullish"},  # 30m
        "confirmation": {"bias": "bullish"},  # 15m
        "confluence": {"veto": False, "buy_candidate": True},
        "config": MultiTimeframeConfig().as_dict(),
    }
    out = evaluate_mandatory_buy_conditions(
        symbol="ORDI/USDT",
        analysis=analysis,
        market=market,
        mtf=mtf,
        scored={"score": 82, "classification": "qualified_candidate", "action": "buy", "allow_trade": True},
        portfolio=None,
        requested_mode="simulation",
        strategy_eval={
            "winner": {"strategy_id": "strategy_c_volume_breakout_retest", "valid": True},
            "any_primary_setup": True,
        },
        price=12.0,
    )
    by_id = {c["id"]: c for c in out["conditions"]}
    assert by_id["higher_timeframe_confirmation"]["passed"] is True
    assert "30m=" in by_id["higher_timeframe_confirmation"]["detail"]
    assert "15m=" in by_id["higher_timeframe_confirmation"]["detail"]
