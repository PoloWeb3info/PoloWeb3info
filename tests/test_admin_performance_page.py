"""Performance Analytics admin module — dedicated payload (not raw analytics dump)."""

from __future__ import annotations

from spot_ta_bot.admin.modules import performance as perf_mod


def test_performance_endpoint_returns_flat_metrics(monkeypatch) -> None:
    st = {
        "trading_mode": "live",
        "symbol": "BTC/USDT",
        "primary_symbol": "BTC/USDT",
        "price": 90000.0,
        "cycle": 3,
        "balance_source": "binance_live",
        "performance": {
            "total_realized_net_pnl_usdt": 1.25,
            "unrealized_pnl_usdt": -0.5,
            "daily_pnl_usdt": 0.2,
            "weekly_pnl_usdt": 0.8,
            "monthly_pnl_usdt": 1.25,
            "total_trading_fees_usdt": 0.1,
            "win_rate": 0.5,
            "win_rate_pct": 50.0,
            "profit_factor": 1.4,
            "profit_factor_display": "1.40",
            "maximum_drawdown_pct": 2.5,
            "closed_trades": 4,
            "winning_trades": 2,
            "currency": "USDT",
        },
        "account_overview": {
            "initial_capital_usdt": 100.0,
            "current_simulated_equity_usdt": 101.0,
            "available_balance_usdt": 50.0,
            "active_positions": 2,
            "balance_source": "binance_live",
        },
        "capital": {"equity_usdt": 101.0},
        "analytics": {"equity_usdt": 101.0},
    }
    monkeypatch.setattr(perf_mod, "current_status", lambda: st)
    monkeypatch.setattr(
        perf_mod,
        "account_overview_from_status",
        lambda _st: st["account_overview"],
    )
    monkeypatch.setattr(perf_mod, "performance_from_status", lambda _st: dict(st["performance"]))

    class _Sec:
        live_orders_allowed = True

    monkeypatch.setattr(perf_mod, "security_state", lambda: _Sec())

    import asyncio

    out = asyncio.run(perf_mod.performance(None))
    assert out["ok"] is True
    assert out["title"] == "Performance Analytics"
    assert out["total_realized_net_pnl"] == 1.25
    assert out["win_rate_pct"] == 50.0
    assert out["profit_factor_display"] == "1.40"
    assert out["equity_usdt"] == 101.0
    assert "Analytics ·" not in str(out.get("note") or "")
