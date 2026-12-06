"""Multi-pair router — select matching USDT pair for the trade pipeline."""

from __future__ import annotations

from spot_ta_bot.modules.multi_pair import rank_scanner_candidates, select_cycle_symbol


def _row(sym: str, score: float, *, passed: bool = True, tradable: bool = True, qv: float = 1e7):
    return {
        "symbol": sym.replace("USDT", "/USDT") if "/" not in sym else sym,
        "symbol_raw": sym.replace("/", ""),
        "signal_score": score,
        "passed_filters": passed,
        "tradable": tradable,
        "quote_volume_24h": qv,
        "market_trend": "bullish",
    }


def test_rank_prefers_higher_score() -> None:
    ranked = rank_scanner_candidates(
        [_row("ETHUSDT", 60), _row("BTCUSDT", 80), _row("SOLUSDT", 70)],
        min_scanner_score=55,
    )
    assert [r["symbol_raw"] for r in ranked] == ["BTCUSDT", "SOLUSDT", "ETHUSDT"]


def test_rank_skips_failed_filters_and_low_score() -> None:
    ranked = rank_scanner_candidates(
        [
            _row("ETHUSDT", 90, passed=False),
            _row("BTCUSDT", 40),
            _row("SOLUSDT", 70, tradable=False),
            _row("XRPUSDT", 66),
        ],
        min_scanner_score=55,
    )
    assert [r["symbol_raw"] for r in ranked] == ["XRPUSDT"]


def test_open_position_wins() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[_row("ETHUSDT", 95), _row("BTCUSDT", 60)],
        open_position_symbol="SOL/USDT",
        multi_pair_enabled=True,
    )
    assert out["active_symbol"] == "SOL/USDT"
    assert out["reason"] == "open_position_management"
    assert out["selected_from"] == "open_position"


def test_best_scanner_match_routes_trade_pair() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[_row("ETHUSDT", 88), _row("BTCUSDT", 61), _row("ADAUSDT", 50)],
        open_position_symbol=None,
        multi_pair_enabled=True,
        min_scanner_score=55,
        cycle_index=0,
        rotate_top_n=1,
    )
    assert out["active_symbol"] == "ETH/USDT"
    assert out["selected_score"] == 88


def test_rotation_hunts_next_candidate() -> None:
    rows = [_row("ETHUSDT", 88), _row("SOLUSDT", 80), _row("BNBUSDT", 77)]
    a = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=rows,
        open_position_symbol=None,
        cycle_index=0,
        rotate_top_n=3,
    )
    b = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=rows,
        open_position_symbol=None,
        cycle_index=1,
        rotate_top_n=3,
    )
    assert a["active_symbol"] != b["active_symbol"]
    assert a["reason"] == "rotated_scanner_hunt"
    assert {a["active_symbol"], b["active_symbol"]} <= {"ETH/USDT", "SOL/USDT", "BNB/USDT"}


def test_disabled_stays_on_primary() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[_row("ETHUSDT", 99)],
        open_position_symbol=None,
        multi_pair_enabled=False,
    )
    assert out["active_symbol"] == "BTC/USDT"
    assert out["enabled"] is False
    assert out["reason"] == "multi_pair_disabled"


def test_excluded_stable_bases_defined() -> None:
    from spot_ta_bot.modules.market_scanner import EXCLUDED_UNIVERSE_BASES

    assert "USDC" in EXCLUDED_UNIVERSE_BASES
    assert "FDUSD" in EXCLUDED_UNIVERSE_BASES
    assert "BTC" not in EXCLUDED_UNIVERSE_BASES


def test_unlimited_universe_default_and_cap_zero() -> None:
    from spot_ta_bot.modules.market_scanner import ScannerConfig

    cfg = ScannerConfig()
    assert cfg.max_universe_pairs == 0
    assert cfg.min_universe_quote_volume == 0.0
    assert cfg.deep_scan_top_n == 25


def test_ticker_route_score_bounds() -> None:
    from spot_ta_bot.modules.market_scanner import _ticker_route_score

    hi = _ticker_route_score(change_pct=40, quote_volume=1e9, max_quote_volume=1e9)
    lo = _ticker_route_score(change_pct=-40, quote_volume=0, max_quote_volume=1e9)
    assert 0 <= lo <= 100
    assert 0 <= hi <= 100
    assert hi > lo
