"""Step 7.2 — AI Analysis Page (advanced per-coin view)."""

from ai_futures_pro import __version__
from ai_futures_pro.dashboard.ai_analysis import (
    ANALYSIS_PAGE_SECTIONS,
    build_ai_analysis_page,
)


def test_version_at_least_072():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 1]


def test_sections_complete():
    for s in (
        "header",
        "live_chart",
        "signal_ready",
        "multi_timeframe",
        "analysis_findings",
        "candle_inspector",
        "market_structure_viewer",
        "futures_intelligence",
        "ai_explanation",
    ):
        assert s in ANALYSIS_PAGE_SECTIONS


def test_live_chart_and_signal_ready_from_klines():
    # Binance-style kline rows: openTime, o,h,l,c,volume
    klines = [
        [1_700_000_000_000, "100", "105", "99", "104", "12"],
        [1_700_000_900_000, "104", "108", "103", "107", "15"],
    ]
    page = build_ai_analysis_page(
        {
            "report": {
                "symbol": "ETHUSDT",
                "decision": "SHORT",
                "setup_score": 72.0,
                "should_trade": False,
                "last_close": 107.0,
                "provisional_setup": False,
                "trade_decision": {
                    "decision": "WAIT",
                    "should_trade": False,
                    "candle_entry": {
                        "ok": False,
                        "gates": {
                            "pullback_zone": False,
                            "pressure_fade": True,
                            "candle_confirm": False,
                        },
                    },
                    "trade_blocks": {"ok": True, "blocks": []},
                    "late_entry": {"ok": True, "late": False},
                    "adaptive_entry": {"ok": False, "failed_step": "adaptive_fail_confirmation"},
                },
                "multi_timeframe": {
                    "classification": {
                        "alignment": "aligned_trend",
                        "gates": {"exec_5m": "bearish"},
                    }
                },
                "technical": {"indicators": {"ema21": 110.0}},
            },
            "plan": {
                "entry": 107.0,
                "stop_loss": 109.5,
                "take_profits": [{"price": 102.0}],
            },
        },
        symbol="ETHUSDT",
        klines=klines,
    )
    assert page["live_chart"]["bar_count"] == 2
    assert page["live_chart"]["bars"][0]["open"] == 100.0
    assert page["live_chart"]["overlays"]["entry"] == 107.0
    assert page["live_chart"]["overlays"]["stop"] == 109.5
    assert page["live_chart"]["overlays"]["decision"] in {"SHORT", "WAIT"}
    assert "marker_text" in page["live_chart"]["overlays"]
    sr = page["signal_ready"]
    assert sr["ready"] is False
    assert sr["total"] >= 10
    assert any(s["id"] == "should_trade" for s in sr["steps"])
    assert "pullback" in sr["rule"]


def test_build_ai_analysis_page_shape():
    detail = {
        "report": {
            "symbol": "BTCUSDT",
            "decision": "LONG",
            "setup_score": 88.0,
            "classification_label": "Strong Setup Candidate",
            "calibrated_probability": 0.74,
            "should_trade": True,
            "entry_confirmation": True,
            "invalidation": 64000.0,
            "reasons": [
                "multi_confirm_long=4",
                "bullish_bos",
                "liquidity_sweep_confirmed",
            ],
            "confirmations": [
                {"name": "structure", "ok": True},
                {"name": "volume", "ok": True},
                {"name": "mtf", "ok": True},
                {"name": "funding", "ok": False},
            ],
            "anatomy": {
                "open": 100,
                "high": 105,
                "low": 99,
                "close": 104,
                "volume": 1200,
                "body_frac": 0.66,
                "upper_wick_frac": 0.16,
                "lower_wick_frac": 0.16,
                "side": "bull",
                "rejection_down": False,
                "rejection_up": False,
                "buyer_strength": 0.8,
                "seller_strength": 0.2,
                "range": 6,
            },
            "patterns": [{"name": "Bullish Engulfing"}],
            "volume": {"rel_volume": 1.5, "elevated": True, "last": 1200, "avg": 800},
            "market_structure": {
                "event": "BOS",
                "bias": "bullish",
                "flags": {"bos": True},
                "pivots": [
                    {"kind": "HH", "price": 105},
                    {"kind": "HL", "price": 99},
                ],
            },
            "liquidity": {
                "sweeps": [{"side": "bullish_sweep", "confirmed": True}],
                "structure_confirmation": {"confirmed": True},
                "order_blocks": [{"top": 101, "bottom": 100}],
                "fair_value_gaps": [{"top": 103, "bottom": 102, "unfilled": True}],
                "buy_side_liquidity": {"price": 106},
                "sell_side_liquidity": {"price": 98},
            },
            "smart_money": {
                "order_blocks": [{"top": 101, "bottom": 100}],
                "fair_value_gaps": [{"top": 103, "bottom": 102}],
            },
            "multi_timeframe": {
                "readings": [
                    {"timeframe": "1d", "bias": "bullish", "role": "macro"},
                    {"timeframe": "4h", "bias": "bullish", "role": "structure"},
                    {"timeframe": "1h", "bias": "bullish", "role": "setup"},
                    {"timeframe": "15m", "bias": "bullish", "role": "confirm"},
                    {"timeframe": "5m", "bias": "bullish", "role": "execution"},
                ]
            },
            "futures_intel": {
                "oi": {"latest": 1_000_000, "direction": "increasing", "change_pct": 2.1},
                "funding": {"last_funding_rate": 0.0001},
                "long_short": {"ratio": 1.2, "long_pct": 55, "short_pct": 45},
                "cvd": {"bias": "buy", "slope": 0.3},
                "order_book": {"imbalance": 0.12},
            },
            "trade_decision": {
                "reasons": ["Bullish market structure", "Liquidity sweep"],
                "invalidation": 64000.0,
                "entry_confirmation": True,
            },
        },
        "plan": {"stop_loss": 64000.0},
    }
    klines = [[1_700_000_000_000, "100", "105", "99", "104", "1200"]]
    page = build_ai_analysis_page(detail, symbol="BTCUSDT", klines=klines)

    assert page["step"] == "7.2"
    assert page["engine"] == "ai_analysis_page_v1"
    assert page["header"]["symbol"] == "BTCUSDT"
    assert page["header"]["pair_label"] == "BTC / USDT"
    assert page["header"]["decision"] == "LONG"
    assert page["header"]["decision_label"] in {"READY LONG", "LONG", "Illustrative LONG"}
    assert "LONG" in page["header"]["decision_label"]
    assert page["header"]["setup_score"] == 88.0
    assert "live_chart" in page and "signal_ready" in page
    mp = page["header"]["model_probability"]
    assert mp["live_prediction"] is False
    assert mp["illustrative"] is True
    assert mp["display_pct"] == 74.0
    assert "Live Prediction" in mp["disclaimer"] or "live" in mp["disclaimer"].lower()

    rows = {r["timeframe"]: r["direction"] for r in page["multi_timeframe"]["rows"]}
    assert rows["1D"] == "Bullish"
    assert rows["4H"] == "Bullish"
    assert "Bullish BOS" in " ".join(page["analysis_findings"]) or any(
        "BOS" in f for f in page["analysis_findings"]
    )

    ci = page["candle_inspector"]
    assert ci["ohlcv"]["close"] == 104
    assert ci["body_wick_pct"]["body_pct"] == 66.0
    assert "Bullish Engulfing" in ci["pattern_detection"]
    assert ci["candle_formation_time"]

    msv = page["market_structure_viewer"]
    assert msv["bos_choch"]["event"] == "BOS"
    assert msv["order_blocks"]
    assert msv["fvg"]

    fi = page["futures_intelligence"]
    assert fi["oi_chart"]["direction"] == "increasing"
    assert fi["funding_history"]["last_funding_rate"] == 0.0001
    assert fi["cvd"]["bias"] == "buy"

    ex = page["ai_explanation"]
    assert ex["confirmations_got"]
    assert "funding" in ex["confirmations_missing"]
    assert ex["invalidation_price"] == 64000.0
    assert ex["signal_cancel_conditions"]
    assert page["hidden_from_admin"] is False


def test_empty_detail_still_has_sections():
    page = build_ai_analysis_page(None)
    for s in ANALYSIS_PAGE_SECTIONS:
        assert s in page
    assert page["header"]["model_probability"]["live_prediction"] is False
