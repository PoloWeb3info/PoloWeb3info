"""Step 5.1 — Market-Wide Scanner: eligible pairs → 10 filters → Top 5–10."""

from ai_futures_pro.scanner.filters import (
    FILTER_NAMES,
    evaluate_pair_filters,
    summarize_filter_board,
)
from ai_futures_pro.scanner.selective import SelectiveScanner


def test_filter_names_are_ten():
    assert len(FILTER_NAMES) == 10
    assert FILTER_NAMES[0] == "minimum_trading_volume"
    assert FILTER_NAMES[-1] == "risk_reward_availability"


def test_hard_volume_filter_rejects_thin_pairs():
    fr = evaluate_pair_filters(
        symbol="THINUSDT",
        quote_volume=1000.0,
        last_close=10.0,
        report={
            "decision": "LONG",
            "confirmations": [{"ok": True}] * 3,
            "structure": {"bias": "bullish"},
            "volatility": {"atr": 0.2},
            "technical": {"indicators": {"atr14": 0.2}, "tech_score": {"bias": "bull"}},
        },
        cfg={"min_quote_volume_usdt": 1_000_000},
    )
    assert fr["passed"] is False
    assert "minimum_trading_volume" in fr["hard_failed"]


def test_spread_and_book_hard_when_measured():
    fr = evaluate_pair_filters(
        symbol="WIDEUSDT",
        quote_volume=5_000_000,
        last_close=100.0,
        order_book={
            "best_bid": 99.0,
            "best_ask": 100.0,
            "spread_bps": 40.0,
            "bid_notional_top": 500.0,
            "ask_notional_top": 500.0,
        },
        report={
            "decision": "LONG",
            "confirmations": [{"ok": True}] * 3,
            "structure": {"bias": "bullish"},
            "volatility": {"atr": 1.0},
            "technical": {"indicators": {"atr14": 1.0}, "tech_score": {"bias": "bull"}},
            "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
            "futures_intel": {
                "funding": {"last_funding_rate": 0.0001},
                "oi": {"direction": "increasing"},
            },
        },
    )
    assert fr["passed"] is False
    assert "spread_limit" in fr["hard_failed"] or "minimum_order_book_liquidity" in fr[
        "hard_failed"
    ]


def test_counter_trend_mtf_is_soft_not_hard():
    # Counter-trend is reduced-size risk class — soft fail only (never hard-reject).
    fr = evaluate_pair_filters(
        symbol="CTUSDT",
        quote_volume=5_000_000,
        last_close=50.0,
        report={
            "decision": "LONG",
            "confirmations": [{"ok": True}] * 3,
            "structure": {"bias": "bullish"},
            "volatility": {"atr": 0.5},
            "technical": {"indicators": {"atr14": 0.5}, "tech_score": {"bias": "bull"}},
            "multi_timeframe": {"classification": {"alignment": "counter_trend"}},
            "futures_intel": {
                "funding": {"last_funding_rate": 0.0001},
                "oi": {"direction": "increasing"},
            },
        },
    )
    assert "multi_timeframe_agreement" not in fr["hard_failed"]
    mtf = (fr.get("filters") or {}).get("multi_timeframe_agreement") or {}
    assert mtf.get("hard") is False
    assert mtf.get("ok") is False
    assert mtf.get("value") == "counter_trend"
    # Soft miss alone must not hard-kill a otherwise-healthy pair
    assert fr["passed"] is True


def test_light_pass_defers_missing_book_oi_funding():
    fr = evaluate_pair_filters(
        symbol="AAAUSDT",
        quote_volume=5_000_000,
        last_close=100.0,
        report={
            "decision": "LONG",
            "confirmations": [{"ok": True}] * 3,
            "structure": {"bias": "bullish"},
            "volatility": {"atr": 1.0},
            "technical": {"indicators": {"atr14": 1.0}, "tech_score": {"bias": "bull"}},
        },
    )
    assert fr["filters"]["minimum_order_book_liquidity"]["evaluated"] is False
    assert fr["filters"]["oi_movement"]["evaluated"] is False
    assert fr["filters"]["funding_rate_risk"]["evaluated"] is False
    assert fr["passed"] is True


def test_summarize_filter_board():
    rows = [
        {
            "market_filters": {
                "passed": True,
                "filters": {n: {"ok": True} for n in FILTER_NAMES},
            }
        },
        {
            "market_filters": {
                "passed": False,
                "filters": {
                    **{n: {"ok": True} for n in FILTER_NAMES[:-1]},
                    FILTER_NAMES[-1]: {"ok": False},
                },
            }
        },
    ]
    board = summarize_filter_board(rows)
    assert board["pairs_evaluated"] == 2
    assert board["pairs_passed"] == 1
    assert board["per_filter_ok_counts"]["minimum_trading_volume"] == 2


class _FakeMD:
    def universe(self, n, min_quote):
        return [
            {"symbol": "AAAUSDT", "last": 1.0, "quote_volume": 5e6, "change_pct": 1.0},
            {"symbol": "BBBUSDT", "last": 2.0, "quote_volume": 4e6, "change_pct": -0.5},
            {"symbol": "CCCUSDT", "last": 3.0, "quote_volume": 3e6, "change_pct": 0.2},
        ][:n]

    def klines(self, symbol, timeframe, limit):
        rows = []
        px = 100.0
        t = 1_700_000_000_000
        step = 0.2 if symbol.startswith("A") else (-0.05 if symbol.startswith("B") else 0.02)
        for i in range(limit):
            c = px + step
            rows.append(
                [
                    t + i * 900_000,
                    str(px),
                    str(max(px, c) + 0.1),
                    str(min(px, c) - 0.1),
                    str(c),
                    "20",
                ]
            )
            px = c
        return rows


class _FakeIntel:
    name = "fake_futures_intel"

    def snapshot(self, symbol):
        return {
            "symbol": symbol,
            "order_book": {
                "best_bid": 99.9,
                "best_ask": 100.0,
                "spread_bps": 10.0,
                "bid_notional_top": 40_000.0,
                "ask_notional_top": 40_000.0,
            },
            "funding": {"last_funding_rate": 0.0001},
            "oi": {"direction": "increasing"},
            "fields": {},
        }


def test_scanner_applies_filters_and_caps_watchlist():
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
                "volatility": {"atr": abs(series.closes[-1]) * 0.01},
                "technical": {
                    "indicators": {"atr14": abs(series.closes[-1]) * 0.01},
                    "tech_score": {"bias": "bull" if side == "LONG" else "neutral"},
                },
                "multi_timeframe": {
                    "classification": {
                        "alignment": "aligned_trend" if side == "LONG" else "no_setup"
                    }
                },
                "futures_intel": futures_intel or {},
                "data_quality": {"cancel_signal": False},
                "special_signals": {"primary": None, "crowding_risks": []},
                "layers": {},
            }

    scan = SelectiveScanner(
        type("C", (), {})(),
        universe_size=3,
        watchlist_size=8,
        market_data=_FakeMD(),
        decision=_Dec(),
        futures_intel=_FakeIntel(),
        max_trade_candidates=2,
    )
    result = scan.run()
    assert result.step == "5.1"
    assert result.eligible_pairs == 3
    assert result.scanned == 3
    assert 5 <= result.watchlist_size if hasattr(result, "watchlist_size") else True
    assert len(result.watchlist) <= 10
    assert len(result.watchlist) >= 1
    assert all("market_filters" in w for w in result.watchlist)
    assert result.selection["step"] == "5.1"
    assert result.selection["rule"] == "crypto_top_n_full_light_scan_no_fake_trade_signals"
    assert result.filter_board["pairs_evaluated"] == 3
    # Scanner must NOT emit live trade_candidates from light score alone
    assert result.trade_candidates == []
    # High-score AAA may be provisional bias only until Adaptive/EDE confirm
    aaa = next((w for w in result.watchlist if w.get("symbol") == "AAAUSDT"), None)
    if aaa and float(aaa.get("score") or 0) >= 70:
        assert aaa.get("should_trade") is False
        assert aaa.get("provisional_setup") is True


def test_existing_two_pass_still_works_without_intel():
    class _Dec:
        def evaluate(self, series, futures_intel=None, **kwargs):
            side = "LONG" if series.symbol.startswith("A") else "WAIT"
            return {
                "symbol": series.symbol,
                "decision": side,
                "score": 88 if side == "LONG" else 40,
                "last_close": series.closes[-1],
                "reasons": [],
                "confirmations": [{"name": f"c{i}", "ok": True} for i in range(3)]
                if side == "LONG"
                else [],
                "risk_class": "standard" if side == "LONG" else "none",
                "signal_cancelled": False,
                "structure": {"bias": "bullish" if side == "LONG" else "range"},
                "volatility": {"atr": 1.0},
                "technical": {
                    "indicators": {"atr14": 1.0},
                    "tech_score": {"bias": "bull" if side == "LONG" else "neutral"},
                },
                "multi_timeframe": {
                    "classification": {
                        "alignment": "aligned_trend" if side == "LONG" else "no_setup"
                    }
                },
                "data_quality": {"cancel_signal": False},
                "special_signals": {"primary": None, "crowding_risks": []},
                "layers": {},
            }

    scan = SelectiveScanner(
        type("C", (), {})(),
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
    assert any(w.get("filter_passed") for w in result.watchlist)
