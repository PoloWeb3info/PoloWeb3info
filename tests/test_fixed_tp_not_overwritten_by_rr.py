"""Fixed TAKE_PROFIT_PCT must not be collapsed by RR_TP rebuild."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from futures_ai_bot.config.settings import FuturesSettings
from futures_ai_bot.execution.live import LiveBroker
from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
from futures_ai_bot.risk import AccountRiskState


def test_fixed_tp_pct_survives_require_tp_path() -> None:
    placed: list[dict[str, Any]] = []

    def transport(method: str, path: str, params: dict[str, Any]) -> Any:
        if path.endswith("/leverage"):
            return {}
        if path.endswith("/marginType"):
            return {}
        if path.endswith("/order"):
            return {"orderId": 1, "avgPrice": "100.0", "status": "FILLED"}
        if path.endswith("/algoOrder"):
            placed.append(dict(params))
            return {"algoId": len(placed), "type": params.get("type")}
        if path.endswith("/openAlgoOrders"):
            return [
                {"algoId": 1, "type": "STOP_MARKET", "triggerPrice": "99.3"},
                {"algoId": 2, "type": "TAKE_PROFIT_MARKET", "triggerPrice": "101.2"},
            ]
        if path.endswith("/positionRisk"):
            return [
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.01",
                    "entryPrice": "100.0",
                    "markPrice": "100.0",
                    "unRealizedProfit": "0",
                    "leverage": "5",
                    "marginType": "cross",
                }
            ]
        raise AssertionError(f"unexpected {method} {path} {params}")

    settings = replace(
        FuturesSettings(),
        trading_mode="live",
        futures_live_enabled=True,
        paper_limits_validated_for_live=True,
        stop_loss_pct=0.7,
        take_profit_pct=1.2,
        use_fixed_take_profit=True,
        smart_sl_tp=False,
        rr_tp=1.0,  # would wrongly collapse TP to 1R if rebuild always runs
    )
    settings.validate()
    client = BinanceFuturesSignedClient(
        api_key="k", api_secret="s", transport=transport  # type: ignore[arg-type]
    )
    # Avoid exchangeInfo lookup failures — patch tick via filters helper path
    broker = LiveBroker(
        settings=settings,
        client=client,
        state=AccountRiskState(
            wallet_balance_usdt=1000,
            available_balance_usdt=1000,
            equity_usdt=1000,
            peak_equity_usdt=1000,
            open_positions=0,
        ),
    )

    # Force known tick by monkeypatching round path inputs through client filters
    import futures_ai_bot.execution.live as live_mod

    orig = getattr(broker.client, "symbol_filters", None)

    def _filters(symbol: str) -> dict[str, Any]:
        return {"tickSize": 0.1, "stepSize": 0.001, "minQty": 0.001, "minNotional": 5}

    broker.client.symbol_filters = _filters  # type: ignore[method-assign]
    try:
        res = broker.open_entry(
            symbol="BTCUSDT",
            side="BUY",
            mark_price=100.0,
            quantity=0.01,
            structure_type="test",
            score=88.0,
            require_tp=True,
            sl_price=None,
            tp_price=None,
        )
    finally:
        if orig is not None:
            broker.client.symbol_filters = orig  # type: ignore[method-assign]

    assert res.get("ok") is True, res
    tp_orders = [p for p in placed if str(p.get("type") or "").upper() == "TAKE_PROFIT_MARKET"]
    assert tp_orders, placed
    tp = float(tp_orders[0]["triggerPrice"])
    # Must stay at ~1.2% (100 → 101.2), NOT RR_TP=1 → 100.7
    assert abs(tp - 101.2) < 0.15, (tp, placed)
    assert abs(tp - 100.7) > 0.2, (tp, "collapsed_to_1R")
