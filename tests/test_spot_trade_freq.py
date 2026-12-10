"""Spot trade-frequency surge (≥3× baseline) confirms Futures breakout."""

from ai_futures_pro.order_flow.spot_trade_freq import analyze_spot_trade_frequency
from ai_futures_pro.decision.trade_decision import candle_entry_quality


def _trades(start_ms: int, n: int, *, every_ms: int, buyer_maker: bool = False):
    rows = []
    for i in range(n):
        rows.append(
            {
                "T": start_ms + i * every_ms,
                "q": "1.0",
                "m": buyer_maker,
                "p": "100",
            }
        )
    return rows


def test_quiet_tape_no_surge():
    # Steady ~2 trades/sec for 33s
    now = 1_700_000_033_000
    rows = _trades(now - 33_000, 66, every_ms=500)
    out = analyze_spot_trade_frequency(rows, symbol="BTCUSDT", now_ms=now)
    assert out["ok"] is True
    assert out["surge"] is False
    assert out["places_alone"] is False


def test_breakout_3x_surge():
    # Baseline 30s @ ~2/s, then last 3s @ ~20/s
    now = 1_700_000_033_000
    baseline = _trades(now - 33_000, 60, every_ms=500)  # ~2/s for 30s prior
    burst = _trades(now - 3_000, 60, every_ms=50)  # ~20/s current
    out = analyze_spot_trade_frequency(
        baseline + burst, symbol="ETHUSDT", now_ms=now, surge_mult=3.0
    )
    assert out["surge"] is True
    assert out["ratio"] >= 3.0
    assert out["aggressor"] == "buyers"
    assert out["current_tps"] >= 15


def test_hh_supply_allowed_only_with_spot_surge():
    base = {
        "decision": "LONG",
        "structure": {
            "bias": "bullish",
            "event": "BOS_up",
            "trend_state": "continuation_bullish",
            "labels": ["HL", "HH", "HL", "HH"],
        },
        "pattern_context": {
            "usable": False,
            "bias": "bull",
            "zone": "supply",
            "zone_aligned": False,
            "primary": {"name": "Marubozu", "side": "bull"},
        },
        "candle_behavior": {
            "location": {"zone": "supply", "near_supply": True},
            "psychology": {"momentum": True, "rejection_down": False},
        },
        "liquidity": {"entry_eligible": False, "sweeps": []},
    }
    blocked = candle_entry_quality(base, "LONG")
    assert blocked["ok"] is False
    assert blocked["reason"] == "long_chase_hh_supply"

    ok = candle_entry_quality(
        {
            **base,
            "spot_trade_freq": {
                "surge": True,
                "ratio": 4.2,
                "current_tps": 28.0,
                "baseline_tps": 6.0,
                "aggressor": "buyers",
            },
        },
        "LONG",
    )
    assert ok["ok"] is True
    assert ok["reason"] == "spot_freq_breakout_confirm"
