"""PRD §13 — Fee and Net Profit Engine (admin)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.fee_net_profit import (
    REQUIRED_DATA,
    DATA_LABELS,
    FeeNetProfitConfig,
    evaluate_fee_net_profit,
)
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/fee-net-profit", tags=["Admin: Fee Net Profit §13"])


@router.get("/")
async def fee_net_profit_overview(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    cfg = FeeNetProfitConfig()
    return {
        "ok": True,
        "module": "fee_net_profit",
        "section": "13_fee_and_net_profit_engine",
        "required_data": [{"id": d, "label": DATA_LABELS.get(d, d)} for d in REQUIRED_DATA],
        "config": cfg.as_dict(),
        "status": st.get("fee_net_profit"),
        "fee_preview": (st.get("stages") or {}).get("fee_and_risk_calculation")
        if isinstance(st.get("stages"), dict)
        else None,
        "features": [
            "pre_entry_profitability",
            "maker_taker_classification",
            "applicable_discounts",
            "entry_exit_fees",
            "spread_and_slippage",
            "commission_asset_conversion",
            "net_equals_gross_minus_fees_and_costs",
            "min_net_three_times_cost",
            "reject_insufficient_expected_net",
            "not_positive_price_move_alone",
        ],
        "formula": "Net PnL = Gross PnL - Entry Fee - Exit Fee - Other Execution Costs",
        "initial_rule": "Expected Net Profit >= 3x estimated total transaction cost",
        "hard_rule": "reject_insufficient_expected_net;not_positive_move_alone",
        "note": (
            "Calculate profitability before every proposed entry. "
            "Do not execute a trade just because the price movement is positive."
        ),
    }


@router.get("/evaluate")
async def fee_net_profit_evaluate(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    existing = st.get("fee_net_profit")
    if existing and "net_pnl_usdt" in existing:
        return {
            "ok": True,
            "module": "fee_net_profit",
            "section": "13_fee_and_net_profit_engine",
            "evaluation": existing,
            "places_order": False,
            "hard_rule": "reject_insufficient_expected_net;not_positive_move_alone",
        }

    entry = float(st.get("price") or 0)
    sizing = st.get("position_sizing") or {}
    prices = sizing.get("prices") or {}
    exit_px = float(prices.get("estimated_exit_price") or 0) or (entry * 1.015 if entry else 0)
    qty = float(sizing.get("quantity") or 0)
    size = float(sizing.get("position_size_usdt") or 0)
    book = (st.get("market") or {}).get("order_book")
    style = ((st.get("order_placement") or {}).get("style")) or "limit"

    bot = get_bot()
    if bot is not None and hasattr(bot, "backend"):
        evaluation = bot.backend.fees.evaluate_entry(
            entry_price=entry,
            exit_price=exit_px,
            quantity=qty,
            position_size_usdt=size,
            order_book=book if isinstance(book, dict) else None,
            order_style=str(style),
        )
    else:
        evaluation = evaluate_fee_net_profit(
            entry_price=entry,
            exit_price=exit_px,
            quantity=qty,
            position_size_usdt=size,
            order_book=book if isinstance(book, dict) else None,
            order_style=str(style),
            cfg=FeeNetProfitConfig(),
        ).as_dict()

    return {
        "ok": True,
        "module": "fee_net_profit",
        "section": "13_fee_and_net_profit_engine",
        "evaluation": evaluation,
        "places_order": False,
        "hard_rule": "reject_insufficient_expected_net;not_positive_move_alone",
    }
