from binance_spot_grid.hot_scanner import (
    HotPair,
    HotScannerConfig,
    HotScannerState,
    _is_tradable_usdt,
    maybe_pick_switch,
    score_pair_from_klines,
)


def _kline(vol_quote: float, close: float) -> list:
    # open time, o,h,l,c, vol, close time, quote vol, ...
    return [0, "1", "1", "1", str(close), "1", 0, str(vol_quote), 0, "0", "0", "0"]


def test_denylist_leverage_and_stables():
    cfg = HotScannerConfig()
    assert _is_tradable_usdt("XPLUSDT", cfg)
    assert not _is_tradable_usdt("BTCUPUSDT", cfg)
    assert not _is_tradable_usdt("USDCUSDT", cfg)
    assert not _is_tradable_usdt("XPLBTC", cfg)


def test_score_detects_volume_surge():
    cfg = HotScannerConfig(min_vol_ratio_5m=1.3, min_hot_score=1.2, prefer_price_up=True)
    k5 = [
        _kline(100, 1.0),
        _kline(100, 1.0),
        _kline(110, 1.0),
        _kline(120, 1.01),
        _kline(130, 1.02),
        _kline(400, 1.03),  # surge + green
    ]
    k15 = [_kline(300, 1.0), _kline(280, 1.0), _kline(900, 1.03)]
    pair = score_pair_from_klines(
        symbol_ccxt="AAA/USDT",
        binance="AAAUSDT",
        k5=k5,
        k15=k15,
        quote_volume_24h=1_000_000,
        price_change_pct_24h=5.0,
        last_price=1.03,
        cfg=cfg,
    )
    assert pair is not None
    assert pair.vol_ratio_5m > 2.0
    assert pair.score >= cfg.min_hot_score


def test_skips_volume_surge_on_dump():
    cfg = HotScannerConfig(min_vol_ratio_5m=1.3, min_hot_score=1.0, prefer_price_up=True)
    k5 = [
        _kline(100, 1.05),
        _kline(100, 1.04),
        _kline(100, 1.03),
        _kline(100, 1.02),
        _kline(100, 1.01),
        _kline(500, 0.95),  # volume up but price dump
    ]
    k15 = [_kline(200, 1.05), _kline(800, 0.95)]
    pair = score_pair_from_klines(
        symbol_ccxt="BBB/USDT",
        binance="BBBUSDT",
        k5=k5,
        k15=k15,
        quote_volume_24h=1_000_000,
        price_change_pct_24h=-8.0,
        last_price=0.95,
        cfg=cfg,
    )
    assert pair is None


def test_switch_only_when_flat_and_cooloff_ok():
    cfg = HotScannerConfig(
        enabled=True,
        scan_interval_sec=9999,
        switch_cooloff_sec=60,
        min_hold_before_switch_sec=30,
    )
    st = HotScannerState()
    st.last_scan_ts = 1e18  # prevent rescan
    st.top = [
        HotPair(
            symbol="HOT/USDT",
            binance="HOTUSDT",
            score=2.0,
            vol_ratio_5m=2.0,
            vol_ratio_10m=1.8,
            vol_ratio_15m=1.6,
            change_5m_bps=20,
            quote_volume_24h=1e6,
            price_change_pct_24h=4,
            last_price=1.0,
        )
    ]
    now = 1_000_000.0
    sym, reason = maybe_pick_switch(
        st, cfg, current_symbol="XPL/USDT", flat=False, now=now
    )
    assert sym is None
    assert "wait_flat" in reason

    sym2, reason2 = maybe_pick_switch(
        st, cfg, current_symbol="XPL/USDT", flat=True, now=now
    )
    assert sym2 == "HOT/USDT"
    assert "switch_" in reason2
