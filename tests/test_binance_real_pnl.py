"""Binance-real Performance: no fake loss on auto-buy; symbol-scoped entry."""

from __future__ import annotations

from spot_ta_bot.modules.account_overview import merge_live_binance_overview
from spot_ta_bot.modules.performance_metrics import _fifo_match_trades, performance_from_portfolio
from spot_ta_bot.modules.trade_placement.protection_exit import average_entry_from_fills
from spot_ta_bot.modules.execution.engine import ExecutionEngine, OpenPosition


def test_average_entry_filters_by_symbol() -> None:
    fills = [
        {"side": "buy", "symbol": "MAGIC/USDT", "qty": 1000.0, "price": 0.10},
        {"side": "buy", "symbol": "VET/USDT", "qty": 5000.0, "price": 0.02},
        {"side": "sell", "symbol": "MAGIC/USDT", "qty": 100.0, "price": 0.11},
    ]
    avg, qty = average_entry_from_fills(fills, side="buy", symbol="VET/USDT")
    assert qty == 5000.0
    assert abs(avg - 0.02) < 1e-12
    avg_m, qty_m = average_entry_from_fills(fills, side="buy", symbol="MAGICUSDT")
    assert qty_m == 1000.0
    assert abs(avg_m - 0.10) < 1e-12


def test_merge_live_equity_values_all_holdings_not_just_cycle_base() -> None:
    """Auto-buy drops free USDT but coin MTM must keep equity flat (no fake loss)."""
    sim = {
        "initial_capital_usdt": 100.0,
        "current_simulated_equity_usdt": 100.0,
        "available_balance_usdt": 100.0,
        "locked_balance_usdt": 0.0,
        "active_positions": 0,
        "total_trades": 0,
        "total_buy_orders": 0,
        "total_sell_orders": 0,
        "currency": "USDT",
        "spot_only": True,
        "balance_source": "simulation",
    }
    # After buying MAGIC for ~20 USDT while cycling VET:
    live = {
        "ok": True,
        "usdt_free": 80.0,
        "usdt_locked": 0.0,
        "usdt_total": 80.0,
        "base_asset": "VET",
        "base_total": 100.0,
        "assets": [
            {"asset": "USDT", "free": 80.0, "locked": 0.0, "total": 80.0},
            {"asset": "MAGIC", "free": 0.0, "locked": 200.0, "total": 200.0},
            {"asset": "VET", "free": 0.0, "locked": 100.0, "total": 100.0},
        ],
        "non_zero_asset_count": 3,
        "can_trade": True,
        "fetched_at": 1.0,
    }
    out = merge_live_binance_overview(
        sim,
        live,
        price=0.02,  # VET mark
        symbol="VET/USDT",
        asset_mids={"MAGIC": 0.10, "VET": 0.02},
    )
    # 80 USDT + 200*0.10 MAGIC + 100*0.02 VET = 80 + 20 + 2 = 102
    assert out["balance_source"] == "binance_live"
    assert abs(out["current_simulated_equity_usdt"] - 102.0) < 1e-6
    assert out["available_balance_usdt"] == 80.0


def test_fifo_match_trades_realized_and_open_basis() -> None:
    trades = [
        {"isBuyer": True, "qty": "10", "price": "1.0", "commission": "0.01", "commissionAsset": "USDT", "time": 1000},
        {"isBuyer": False, "qty": "4", "price": "1.5", "commission": "0.006", "commissionAsset": "USDT", "time": 2000},
        {"isBuyer": False, "qty": "3", "price": "0.8", "commission": "0.0024", "commissionAsset": "USDT", "time": 3000},
    ]
    closed, open_qty, open_cost = _fifo_match_trades(trades)
    assert len(closed) == 2
    assert abs(open_qty - 3.0) < 1e-9
    assert abs(open_cost - 3.0) < 1e-9  # 3 left @ 1.0
    # First close: (1.5-1)*4 - fees
    assert closed[0]["pnl"] > 0
    assert closed[1]["pnl"] < 0


def test_corrupt_local_realized_clamped_vs_starting() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.realized_pnl_usdt = 13542.44
    exe.portfolio.fills = [
        {
            "side": "sell",
            "symbol": "VET/USDT",
            "qty": 3000.0,
            "price": 4.68,
            "pnl": 13542.44,
            "ts": 1.0,
        }
    ]
    exe.portfolio.position = OpenPosition(
        symbol="MAGIC/USDT",
        qty=100.0,
        entry_px=0.011,
        stop_px=0.01,
        take_px=0.012,
        opened_at=0.0,
        size_usdt=1.1,
    )
    exe.portfolio.mark_prices["MAGICUSDT"] = 0.011
    perf = performance_from_portfolio(exe.portfolio)
    # Must not echo the absurd 13k local book.
    assert abs(perf["total_realized_net_pnl_usdt"]) < 200.0
