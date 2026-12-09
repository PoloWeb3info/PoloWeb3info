from ai_futures_pro.analysis.indicators import bollinger, correlation_matrix, pearson, stochastic_rsi, vwap
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.technical.engine import TechnicalEngine


def _up_rows(n=120):
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(n):
        o = px
        c = px * 1.0015
        h = max(o, c) * 1.001
        l = min(o, c) * 0.999
        v = 1000 + (i % 7) * 50
        rows.append([t + i * 900_000, str(o), str(h), str(l), str(c), str(v)])
        px = c
    return rows


def test_full_indicator_set_present():
    series = CandleEngine().parse("BTCUSDT", "15m", _up_rows())
    out = TechnicalEngine().compute(series)
    assert out["step"] == "3.4"
    assert out["status"] == "ok"
    ind = out["indicators"]
    for k in [
        "ema9",
        "ema21",
        "ema50",
        "ema200",
        "rsi14",
        "macd",
        "macd_hist",
        "atr14",
        "vwap",
        "bollinger",
        "adx",
        "stoch_rsi_k",
        "volume_ma20",
    ]:
        assert k in ind
    assert out["roles"]["ema9"] == "short_momentum"
    assert out["roles"]["ema200"] == "long_trend"
    fs = out["feature_selection"]
    assert "selected" in fs and "family_votes" in fs
    assert fs["rule"] == "correlated_indicators_count_once_per_family"
    assert out["rule"] == "all_indicators_together_do_not_increase_accuracy"


def test_correlation_and_feature_drop():
    # Highly correlated series should produce high corr and possible drops
    a = list(range(40))
    b = [x * 1.01 for x in a]
    assert pearson(a, b) is not None and pearson(a, b) > 0.99
    mat = correlation_matrix({"x": a, "y": b}, lookback=40)
    assert mat["x"]["y"] is not None and abs(mat["x"]["y"]) > 0.9


def test_vwap_bollinger_stoch_helpers():
    c = [100 + i * 0.1 for i in range(30)]
    h = [x + 0.2 for x in c]
    l = [x - 0.2 for x in c]
    v = [1000.0] * 30
    vw = vwap(h, l, c, v)
    assert vw[-1] is not None
    u, m, lo = bollinger(c, 20, 2.0)
    assert m[-1] is not None and u[-1] > lo[-1]
    k, d = stochastic_rsi(c)
    assert len(k) == len(c)
