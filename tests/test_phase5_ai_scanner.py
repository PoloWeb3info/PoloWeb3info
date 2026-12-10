from ai_futures_pro.scanner.rank import (
    MAX_TRADE_CANDIDATES,
    score_trade_worthiness,
    select_trade_candidates,
)
from ai_futures_pro.scanner.selective import SelectiveScanner
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.candles.engine import CandleEngine


def test_score_rejects_wait_and_cancelled():
    wait = score_trade_worthiness({"decision": "WAIT", "score": 90, "confirmations": [{"ok": True}] * 3})
    assert wait["should_trade"] is False
    cancelled = score_trade_worthiness(
        {
            "decision": "LONG",
            "score": 85,
            "signal_cancelled": True,
            "confirmations": [{"ok": True}] * 3,
            "risk_class": "standard",
            "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
        }
    )
    assert cancelled["should_trade"] is False
    assert "signal_cancelled_data_quality" in cancelled["why_not"]


def test_score_accepts_aligned_long():
    ok = score_trade_worthiness(
        {
            "decision": "LONG",
            "score": 82,
            "signal_cancelled": False,
            "risk_class": "standard",
            "confirmations": [{"ok": True}, {"ok": True}, {"ok": True}],
            "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
            "data_quality": {"cancel_signal": False},
            "special_signals": {"primary": {"id": "price_up_oi_up"}, "crowding_risks": []},
        }
    )
    assert ok["should_trade"] is True
    assert ok["priority"] > 82


def test_select_trade_candidates_idle_and_cap():
    rows = [
        {
            "symbol": "AAAUSDT",
            "decision": "LONG",
            "score": 90,
            "trade_worthiness": score_trade_worthiness(
                {
                    "decision": "LONG",
                    "score": 90,
                    "confirmations": [{"ok": True}] * 3,
                    "risk_class": "standard",
                    "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
                }
            ),
        },
        {
            "symbol": "BBBUSDT",
            "decision": "WAIT",
            "score": 50,
            "trade_worthiness": score_trade_worthiness({"decision": "WAIT", "score": 50}),
        },
    ]
    sel = select_trade_candidates(rows, max_candidates=MAX_TRADE_CANDIDATES)
    assert sel["step"] in {"5", "5.2"}
    assert sel["idle"] is False
    assert sel["candidate_count"] == 1
    assert sel["trade_candidates"][0]["symbol"] == "AAAUSDT"
    assert sel["rule"] == "scan_ne_take_trades_idle_days_valid"

    idle = select_trade_candidates(
        [{"symbol": "X", "decision": "WAIT", "score": 10, "trade_worthiness": score_trade_worthiness({"decision": "WAIT", "score": 10})}]
    )
    assert idle["idle"] is True
    assert idle["candidate_count"] == 0


def test_decision_exposes_should_trade():
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(80):
        c = px + 0.25
        rows.append([t + i * 900_000, str(px), str(c + 0.2), str(px - 0.2), str(c), "40"])
        px = c
    series = CandleEngine().parse("SOLUSDT", "15m", rows)
    rep = AIDecisionEngine(min_confirmations=3).evaluate(series)
    assert rep["phase"] == 5
    assert rep["step"] in {"5", "5.2", "5.3", "5.4"}
    assert "ai_score" in rep
    assert "trade_decision" in rep
    assert "ai_models" in rep
    assert "should_trade" in rep
    assert "trade_worthiness" in rep
    assert "scan_ne_take_trades_idle_days_valid" in rep["rules"]


class _FakeMD:
    def universe(self, n, min_quote):
        return [
            {"symbol": "AAAUSDT", "last": 1.0, "quote_volume": 5e6, "change_pct": 1.0},
            {"symbol": "BBBUSDT", "last": 2.0, "quote_volume": 4e6, "change_pct": -0.5},
        ]

    def klines(self, symbol, timeframe, limit):
        rows = []
        px = 100.0
        t = 1_700_000_000_000
        for i in range(limit):
            c = px + (0.2 if symbol.startswith("A") else -0.05)
            rows.append([t + i * 900_000, str(px), str(max(px, c) + 0.1), str(min(px, c) - 0.1), str(c), "20"])
            px = c
        return rows


def test_scanner_two_pass_returns_selection():
    class _Dec:
        def evaluate(self, series, futures_intel=None, **kwargs):
            side = "LONG" if series.symbol.startswith("A") else "WAIT"
            score = 88 if side == "LONG" else 40
            confs = [{"name": f"c{i}", "ok": True} for i in range(3)] if side == "LONG" else []
            return {
                "symbol": series.symbol,
                "decision": side,
                "score": score,
                "last_close": series.closes[-1],
                "reasons": [],
                "confirmations": confs,
                "risk_class": "standard" if side == "LONG" else "none",
                "signal_cancelled": False,
                "structure": {"bias": "bullish" if side == "LONG" else "range"},
                "volatility": {"atr": 1.0},
                "technical": {
                    "indicators": {"atr14": 1.0},
                    "tech_score": {"bias": "bull" if side == "LONG" else "neutral"},
                },
                "multi_timeframe": {
                    "classification": {"alignment": "aligned_trend" if side == "LONG" else "no_setup"}
                },
                "data_quality": {"cancel_signal": False},
                "special_signals": {"primary": None, "crowding_risks": []},
                "layers": {},
            }

    class _Client:
        pass

    scan = SelectiveScanner(
        _Client(),
        universe_size=2,
        watchlist_size=8,
        market_data=_FakeMD(),
        decision=_Dec(),
        futures_intel=None,
        max_trade_candidates=2,
    )
    result = scan.run()
    assert result.phase == 5
    assert result.step == "5.1"
    assert result.scanned == 2
    assert result.eligible_pairs == 2
    assert result.selection["engine"] == "ai_scanner_decision_v1"
    # No fake live trade signals from light/scanner score alone
    assert result.trade_candidates == []
    aaa = next(w for w in result.watchlist if w["symbol"] == "AAAUSDT")
    assert aaa.get("should_trade") is False
    assert aaa.get("provisional_setup") is True
    assert "market_wide_ten_filters" in result.selection["rule"] or "no_fake" in result.selection["rule"]
