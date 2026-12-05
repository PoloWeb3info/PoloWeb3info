from binance_spot_grid.hot_scanner import (
    HotPair,
    HotScannerConfig,
    HotScannerState,
    _is_tradable_usdt,
    maybe_pick_switch,
    score_pair_from_klines,
)


def _kline(vol_quote: float, close: float) -> list:
    return [0, "1", "1", "1", str(close), "1", 0, str(vol_quote), 0, "0", "0", "0"]


def test_denylist_leverage_and_stables():
    cfg = HotScannerConfig()
    assert _is_tradable_usdt("XPLUSDT", cfg)
    assert not _is_tradable_usdt("BTCUPUSDT", cfg)
    assert not _is_tradable_usdt("USDCUSDT", cfg)
    assert not _is_tradable_usdt("XPLBTC", cfg)


def _surge_k5(*, close_end: float = 1.03) -> list:
    quiet = [_kline(4000, 1.0) for _ in range(12)]
    surge = [_kline(9000, 1.0 + i * 0.002) for i in range(11)]
    surge.append(_kline(12000, close_end))
    return quiet + surge


def test_score_detects_30m_vol_and_gain():
    cfg = HotScannerConfig(
        min_vol_ratio_5m=1.2,
        min_vol_ratio_30m=1.5,
        min_vol_ratio_1h=1.5,
        min_gain_bps=200,
        min_hot_score=1.0,
        prefer_price_up=True,
        min_prev_quote_vol_5m=3000,
        min_now_quote_vol_5m=8000,
        max_vol_ratio=8,
    )
    k5 = _surge_k5(close_end=1.04)
    k5[-1] = _kline(12000, 1.05)
    k5[-2] = _kline(11000, 1.03)
    k5[-3] = _kline(10000, 1.02)
    k5[-4] = _kline(9500, 1.00)
    k15 = [_kline(20000, 1.0), _kline(22000, 1.0), _kline(40000, 1.05)]
    pair = score_pair_from_klines(
        symbol_ccxt="AAA/USDT",
        binance="AAAUSDT",
        k5=k5,
        k15=k15,
        quote_volume_24h=1_000_000,
        price_change_pct_24h=5.0,
        last_price=1.05,
        cfg=cfg,
    )
    assert pair is not None
    assert (
        pair.vol_ratio_30m >= 1.5
        or pair.vol_ratio_1h >= 1.5
        or pair.vol_ratio_5m >= 1.2
    )
    assert pair.change_15m_bps >= 150 or pair.change_5m_bps >= 150


def test_skips_volume_surge_on_dump():
    cfg = HotScannerConfig(
        min_vol_ratio_5m=1.3,
        min_vol_ratio_30m=1.5,
        min_gain_bps=200,
        min_hot_score=1.0,
        prefer_price_up=True,
        min_prev_quote_vol_5m=3000,
        min_now_quote_vol_5m=8000,
    )
    k5 = [_kline(4000, 1.05) for _ in range(20)]
    k5 += [
        _kline(20000, 0.90),
        _kline(25000, 0.85),
        _kline(30000, 0.80),
        _kline(35000, 0.75),
    ]
    k15 = [_kline(8000, 1.05), _kline(25000, 0.75)]
    pair = score_pair_from_klines(
        symbol_ccxt="BBB/USDT",
        binance="BBBUSDT",
        k5=k5,
        k15=k15,
        quote_volume_24h=1_000_000,
        price_change_pct_24h=-8.0,
        last_price=0.75,
        cfg=cfg,
    )
    assert pair is None


def test_flat_switch_cooloff():
    cfg = HotScannerConfig(
        enabled=True,
        switch_cooloff_sec=60,
        min_hold_before_switch_sec=30,
        flat_scan_interval_sec=1,
    )
    state = HotScannerState(
        last_scan_ts=1e12,
        last_switch_ts=1e12 - 10,
        top=[
            HotPair(
                symbol="HOT/USDT",
                binance="HOTUSDT",
                score=3.0,
                vol_ratio_5m=2,
                vol_ratio_10m=2,
                vol_ratio_15m=2,
                vol_ratio_30m=2,
                vol_ratio_1h=2,
                change_5m_bps=250,
                change_15m_bps=300,
                quote_volume_24h=1e6,
                price_change_pct_24h=5,
                last_price=1.0,
            )
        ],
    )
    sym, reason = maybe_pick_switch(
        state, cfg, current_symbol="COLD/USDT", flat=True, now=1e12, force_scan=False
    )
    assert sym is None
    assert "cooloff" in reason or "min_hold" in reason
