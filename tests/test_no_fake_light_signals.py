"""Regression: light score bias must not flash as trade signals for 2–3s."""

from ai_futures_pro.scanner.selective import SelectiveScanner


class _FakeMD:
    def universe(self, n, min_quote):
        return [
            {
                "symbol": "AAAUSDT",
                "quote_volume": 9e9,
                "last": 100.0,
                "change_pct": 1.0,
            },
            {
                "symbol": "BBBUSDT",
                "quote_volume": 8e9,
                "last": 50.0,
                "change_pct": -1.0,
            },
        ][:n]

    def klines(self, symbol, timeframe, limit=120):
        base = 100.0 if symbol.startswith("A") else 50.0
        return [[0, base, base + 1, base - 1, base, 1000, 0, 0, 0, 0, 0, 0] for _ in range(80)]


class _Dec:
    def evaluate(self, series, futures_intel=None, **kwargs):
        side = "SHORT" if series.symbol.startswith("A") else "WAIT"
        return {
            "symbol": series.symbol,
            "decision": side,
            "score": 81 if side == "SHORT" else 40,
            "setup_score": 81 if side == "SHORT" else 40,
            "last_close": series.closes[-1],
            "reasons": [],
            "confirmations": [{"name": f"c{i}", "ok": True} for i in range(4)]
            if side == "SHORT"
            else [],
            "risk_class": "standard" if side == "SHORT" else "none",
            "signal_cancelled": False,
            "structure": {"bias": "bearish" if side == "SHORT" else "range"},
            "volatility": {"atr": 1.0},
            "technical": {
                "indicators": {"atr14": 1.0},
                "tech_score": {"bias": "bear" if side == "SHORT" else "neutral"},
            },
            "multi_timeframe": {
                "classification": {
                    "alignment": "aligned_trend" if side == "SHORT" else "no_setup"
                }
            },
            "data_quality": {"cancel_signal": False},
            "special_signals": {"primary": None, "crowding_risks": []},
            "layers": {},
        }


def test_light_high_score_is_provisional_not_trade_candidate():
    scan = SelectiveScanner(
        type("C", (), {})(),
        universe_size=2,
        watchlist_size=8,
        market_data=_FakeMD(),
        decision=_Dec(),
        futures_intel=None,
        max_trade_candidates=3,
    )
    result = scan.run()
    assert result.trade_candidates == []
    aaa = next(w for w in result.watchlist if w["symbol"] == "AAAUSDT")
    assert aaa["decision"] == "SHORT"
    assert float(aaa.get("score") or 0) >= 70
    assert aaa.get("should_trade") is False
    assert aaa.get("selected_for_trade") is False
    assert aaa.get("provisional_setup") is True
    prov = result.selection.get("provisional_setups") or []
    assert any(p.get("symbol") == "AAAUSDT" for p in prov)
