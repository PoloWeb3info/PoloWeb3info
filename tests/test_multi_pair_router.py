"""Multi-pair router — select matching USDT pair for the trade pipeline."""

from __future__ import annotations

from spot_ta_bot.modules.multi_pair import rank_scanner_candidates, select_cycle_symbol


def _row(
    sym: str,
    score: float,
    *,
    passed: bool = True,
    tradable: bool = True,
    qv: float = 1e7,
    tier: str = "deep",
    change_24h_pct: float = 2.0,
    volume_ratio: float = 2.0,
    volume_breakout: bool = True,
    market_trend: str = "bullish",
    ema_trend: str = "bullish",
):
    return {
        "symbol": sym.replace("USDT", "/USDT") if "/" not in sym else sym,
        "symbol_raw": sym.replace("/", ""),
        "signal_score": score,
        "passed_filters": passed,
        "tradable": tradable,
        "quote_volume_24h": qv,
        "market_trend": market_trend,
        "ema_trend": ema_trend,
        "scan_tier": tier,
        "change_24h_pct": change_24h_pct,
        "volume_ratio": volume_ratio,
        "volume_breakout": volume_breakout,
    }


def test_rank_prefers_volume_pump_over_high_score_dead_volume() -> None:
    ranked = rank_scanner_candidates(
        [
            _row("DEADUSDT", 95, volume_ratio=0.8, volume_breakout=False, change_24h_pct=1.0),
            _row("PUMPUSDT", 82, volume_ratio=2.6, change_24h_pct=9.0),
            _row("MIDUSDT", 88, volume_ratio=1.6, change_24h_pct=4.0),
        ],
        min_scanner_score=80,
    )
    assert ranked[0]["symbol_raw"] == "PUMPUSDT"
    assert float(ranked[0].get("volume_ratio") or 0) >= 2.5


def test_rank_skips_failed_filters_and_low_score() -> None:
    ranked = rank_scanner_candidates(
        [
            _row("ETHUSDT", 90, passed=False),
            _row("BTCUSDT", 40),
            _row("SOLUSDT", 70, tradable=False),
            _row("XRPUSDT", 86),
        ],
        min_scanner_score=80,
    )
    assert [r["symbol_raw"] for r in ranked] == ["XRPUSDT"]


def test_rank_keeps_early_pump_under_scan_cap() -> None:
    ranked = rank_scanner_candidates(
        [
            _row("EARLYUSDT", 86, change_24h_pct=18.0, volume_ratio=2.2),
            _row("ETHUSDT", 86, change_24h_pct=4.0, volume_ratio=2.0),
        ],
        min_scanner_score=80,
        max_entry_change_24h_pct=12.0,
        max_scan_change_24h_pct=28.0,
    )
    assert "EARLYUSDT" in [r["symbol_raw"] for r in ranked]
    assert "ETHUSDT" in [r["symbol_raw"] for r in ranked]


def test_rank_skips_absolute_parabolic_above_scan_cap() -> None:
    ranked = rank_scanner_candidates(
        [
            _row("PUMPUSDT", 95, change_24h_pct=35.0, volume_ratio=3.0),
            _row("ETHUSDT", 86, change_24h_pct=4.0),
        ],
        min_scanner_score=80,
        max_scan_change_24h_pct=28.0,
    )
    assert [r["symbol_raw"] for r in ranked] == ["ETHUSDT"]


def test_rank_require_deep_skips_lightweight() -> None:
    ranked = rank_scanner_candidates(
        [
            _row("LITEUSDT", 99, tier="lightweight"),
            _row("DEEPUSDT", 86, tier="deep"),
        ],
        min_scanner_score=80,
        require_deep=True,
    )
    assert [r["symbol_raw"] for r in ranked] == ["DEEPUSDT"]


def test_open_position_wins() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[_row("ETHUSDT", 95), _row("BTCUSDT", 86)],
        open_position_symbol="SOL/USDT",
        multi_pair_enabled=True,
        cycle_index=0,  # manage tick (every 5th)
    )
    assert out["active_symbol"] == "SOL/USDT"
    assert out["reason"] == "open_position_management"
    assert out["selected_from"] == "open_position"


def test_under_capacity_hunts_on_non_manage_cycle() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[_row("ETHUSDT", 95), _row("SOLUSDT", 90)],
        open_position_symbol="ADA/USDT",
        open_position_symbols=["ADA/USDT"],
        multi_pair_enabled=True,
        cycle_index=1,  # not manage tick → hunt
        rotate_top_n=2,
        max_open_positions=4,
    )
    assert out["reason"] == "rotated_scanner_hunt"
    assert out["active_symbol"] in {"ETH/USDT", "SOL/USDT"}
    assert out["active_symbol"] != "ADA/USDT"


def test_at_capacity_only_manages_opens() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[_row("ETHUSDT", 99)],
        open_position_symbols=["ADA/USDT", "XRP/USDT", "SOL/USDT", "BNB/USDT"],
        open_position_symbol="ADA/USDT",
        multi_pair_enabled=True,
        cycle_index=3,
        max_open_positions=4,
    )
    assert out["reason"] == "open_position_management"
    assert out["at_capacity"] is True
    assert out["active_symbol"] in {"ADA/USDT", "XRP/USDT", "SOL/USDT", "BNB/USDT"}
    assert isinstance(out.get("signal_watch"), list)


def test_best_scanner_match_routes_trade_pair() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[_row("ETHUSDT", 88), _row("BTCUSDT", 82), _row("ADAUSDT", 50)],
        open_position_symbol=None,
        multi_pair_enabled=True,
        min_scanner_score=80,
        cycle_index=0,
        rotate_top_n=1,
    )
    assert out["active_symbol"] == "ETH/USDT"
    assert out["selected_score"] == 88


def test_rotation_hunts_next_candidate() -> None:
    rows = [_row("ETHUSDT", 88), _row("SOLUSDT", 86), _row("BNBUSDT", 85)]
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


def test_no_soft_rotate_on_dead_volume_junk() -> None:
    """Soft rotate (min_score=0) removed — junk without volume must not become active."""
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[
            _row("JUNKUSDT", 40, volume_ratio=0.5, volume_breakout=False, change_24h_pct=0.5),
            _row("GRINDUSDT", 55, volume_ratio=0.9, volume_breakout=False, change_24h_pct=1.0),
        ],
        open_position_symbol=None,
        min_scanner_score=80,
        cycle_index=0,
        rotate_top_n=3,
    )
    assert out["active_symbol"] == "BTC/USDT"
    assert out["reason"] == "primary_fallback_empty_scanner"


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


def test_top100_universe_default_and_unlimited_cap() -> None:
    from spot_ta_bot.modules.market_scanner import ScannerConfig

    cfg = ScannerConfig()
    # Phase 1 default: Top 100 by quote volume (0 still means unlimited when set).
    assert cfg.max_universe_pairs == 100
    assert cfg.ranking_mode == "volume_breakout_top100"
    assert cfg.min_universe_quote_volume == 0.0
    assert cfg.deep_scan_top_n == 40
    assert cfg.min_scanner_score_for_route == 80.0
    assert cfg.max_entry_change_24h_pct == 12.0
    assert cfg.max_scan_change_24h_pct == 28.0
    unlimited = ScannerConfig(max_universe_pairs=0)
    assert unlimited.max_universe_pairs == 0


def test_ticker_route_score_bounds() -> None:
    from spot_ta_bot.modules.market_scanner import _ticker_route_score

    mild = _ticker_route_score(change_pct=5, quote_volume=1e9, max_quote_volume=1e9)
    pump = _ticker_route_score(change_pct=40, quote_volume=1e9, max_quote_volume=1e9)
    dump = _ticker_route_score(change_pct=-40, quote_volume=0, max_quote_volume=1e9)
    assert 0 <= dump <= 100
    assert 0 <= pump <= 100
    assert 0 <= mild <= 100
    # Mild continuation beats parabolic pump; dump stays weakest.
    assert mild > pump
    assert pump > dump


def test_hunt_prefers_deep_over_lightweight_pump() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[
            _row("PUMPUSDT", 99, tier="lightweight", change_24h_pct=35.0, volume_ratio=3.0),
            _row("ETHUSDT", 86, tier="deep", change_24h_pct=3.0),
        ],
        open_position_symbol=None,
        min_scanner_score=80,
        cycle_index=0,
        rotate_top_n=1,
    )
    assert out["active_symbol"] == "ETH/USDT"
