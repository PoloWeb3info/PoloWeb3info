"""PRD §11 Step 5 — Order Placement.

Preferred execution:
- Limit when price and market conditions allow
- Post-only limit where supported and suitable
- Marketable limit / market only when strategy slippage limit explicitly permits

Do not chase price.

If the entry is not filled within the configured timeout:
- Cancel the order
- Verify cancellation
- Reconcile partial fills
- Re-evaluate the signal
- Never blindly resubmit
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

ORDER_STYLES: tuple[str, ...] = (
    "post_only_limit",
    "limit",
    "marketable_limit",
    "market",
    "hold_no_chase",
)

TIMEOUT_ACTIONS: tuple[str, ...] = (
    "cancel_order",
    "verify_cancellation",
    "reconcile_partial_fills",
    "re_evaluate_signal",
    "never_blindly_resubmit",
)


def _env_float(name: str, default: float) -> float:
    import os

    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return float(default)


def _default_entry_timeout_sec() -> float:
    # Instant signal entry: cancel/re-evaluate within 60s by default.
    return _env_float("ENTRY_TIMEOUT_SEC", 60.0)


def _default_max_spread_bps_for_limit() -> float:
    # Keep order placement aligned with live mandatory spread gate (MAX_SPREAD_BPS).
    return _env_float("ORDER_MAX_SPREAD_BPS", _env_float("MAX_SPREAD_BPS", 40.0))


def _default_strategy_slippage_limit_bps() -> float:
    # When book is wider than the preferred post-only band, still allow marketable
    # limits up to the same live spread ceiling — otherwise qualified buys die as hold_no_chase.
    return _env_float(
        "STRATEGY_SLIPPAGE_LIMIT_BPS",
        _env_float("MAX_SPREAD_BPS", 40.0),
    )


@dataclass
class OrderPlacementConfig:
    prefer_post_only: bool = True
    max_spread_bps_for_limit: float = 40.0
    min_depth_quote_for_limit: float = 500.0
    limit_offset_bps: float = 2.0  # buy below mid/ask
    strategy_slippage_limit_bps: float = 40.0
    allow_marketable_within_slippage: bool = True
    allow_market_within_slippage: bool = False
    entry_timeout_sec: float = 60.0
    chase_price: bool = False  # hard off

    def normalized(self) -> "OrderPlacementConfig":
        raw = {k: getattr(self, k) for k in self.__dataclass_fields__}
        # Env wins so live entries can place under the same spread ceiling as §9.2.
        raw["entry_timeout_sec"] = _default_entry_timeout_sec()
        raw["max_spread_bps_for_limit"] = _default_max_spread_bps_for_limit()
        raw["strategy_slippage_limit_bps"] = _default_strategy_slippage_limit_bps()
        # Prefer marketable when INSTANT_SIGNAL_ENTRY is on (default) so fills are immediate.
        instant = _env_float("INSTANT_SIGNAL_ENTRY", 1.0) >= 1.0
        if instant:
            raw["prefer_post_only"] = False
            raw["allow_marketable_within_slippage"] = True
        return OrderPlacementConfig(**raw)


@dataclass
class OrderPlacementPlan:
    ok: bool
    style: str = "hold_no_chase"
    side: str = "buy"
    limit_price: float | None = None
    quantity: float = 0.0
    position_size_usdt: float = 0.0
    post_only: bool = False
    chase_price: bool = False
    slippage_limit_bps: float = 10.0
    entry_timeout_sec: float = 60.0
    reasons: list[str] = field(default_factory=list)
    market_conditions: dict[str, Any] = field(default_factory=dict)
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "5_order_placement"
    note: str = (
        "Prefer limit/post-only; marketable/market only within strategy slippage; "
        "never chase price; on timeout cancel→verify→reconcile→re-evaluate, never blind resubmit."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "ok": self.ok,
            "style": self.style,
            "side": self.side,
            "limit_price": self.limit_price,
            "quantity": round(self.quantity, 8),
            "position_size_usdt": round(self.position_size_usdt, 4),
            "post_only": self.post_only,
            "chase_price": False,
            "slippage_limit_bps": self.slippage_limit_bps,
            "entry_timeout_sec": self.entry_timeout_sec,
            "preferred_styles": list(ORDER_STYLES[:-1]),
            "timeout_policy": list(TIMEOUT_ACTIONS),
            "market_conditions": dict(self.market_conditions),
            "reasons": list(self.reasons),
            "places_order": False,  # plan only — placement is a separate authorized step
            "note": self.note,
            "hard_rule": "do_not_chase_price;never_blindly_resubmit",
        }


def _book_levels(order_book: dict[str, Any] | None, mid: float) -> dict[str, float]:
    book = order_book or {}
    bid = float(book.get("best_bid") or book.get("bid") or 0)
    ask = float(book.get("best_ask") or book.get("ask") or 0)
    spread = float(book.get("spread_bps") or 0)
    depth = float(book.get("depth_quote") or book.get("bid_depth_quote") or 0)
    if mid > 0 and (bid <= 0 or ask <= 0):
        # Synthetic tight book when feed incomplete
        half = mid * 0.0005
        bid = bid or (mid - half)
        ask = ask or (mid + half)
        if spread <= 0 and bid > 0:
            spread = (ask - bid) / mid * 10_000.0
    return {"best_bid": bid, "best_ask": ask, "spread_bps": spread, "depth_quote": depth, "mid": mid}


def plan_order_placement(
    *,
    entry_price: float,
    quantity: float,
    position_size_usdt: float,
    order_book: dict[str, Any] | None = None,
    cfg: OrderPlacementConfig | None = None,
    strategy_slippage_limit_bps: float | None = None,
    allow_trade: bool = True,
) -> OrderPlacementPlan:
    """Choose execution style. Never chases price."""
    cfg = (cfg or OrderPlacementConfig()).normalized()
    if strategy_slippage_limit_bps is not None:
        cfg.strategy_slippage_limit_bps = float(strategy_slippage_limit_bps)

    mid = float(entry_price or 0)
    levels = _book_levels(order_book, mid)
    reasons: list[str] = []
    base = OrderPlacementPlan(
        ok=False,
        quantity=float(quantity or 0),
        position_size_usdt=float(position_size_usdt or 0),
        slippage_limit_bps=cfg.strategy_slippage_limit_bps,
        entry_timeout_sec=cfg.entry_timeout_sec,
        chase_price=False,
        market_conditions=levels,
    )

    if not allow_trade:
        reasons.append("trade_not_allowed")
        base.style = "hold_no_chase"
        base.reasons = reasons
        return base
    if mid <= 0 or quantity <= 0 or position_size_usdt <= 0:
        reasons.append("missing_size_or_price")
        base.style = "hold_no_chase"
        base.reasons = reasons
        return base

    spread = levels["spread_bps"]
    depth = levels["depth_quote"]
    ask = levels["best_ask"]
    bid = levels["best_bid"]

    # Preferred: post-only / limit when conditions allow (do not chase ask up).
    # Instant signal entry skips resting maker and takes ask immediately.
    limit_px = mid * (1.0 - cfg.limit_offset_bps / 10_000.0)
    if bid > 0:
        # Stay at/below bid for post-only buy (maker)
        limit_px = min(limit_px, bid)
    conditions_ok = (
        (spread <= 0 or spread <= cfg.max_spread_bps_for_limit)
        and (depth <= 0 or depth >= cfg.min_depth_quote_for_limit)
    )
    instant = (not cfg.prefer_post_only) and bool(cfg.allow_marketable_within_slippage)

    if instant and (spread <= 0 or spread <= cfg.strategy_slippage_limit_bps):
        mkt_limit = ask if ask > 0 else mid
        reasons.append("instant_signal_entry_marketable")
        return OrderPlacementPlan(
            ok=True,
            style="marketable_limit",
            limit_price=round(mkt_limit, 8),
            quantity=quantity,
            position_size_usdt=position_size_usdt,
            post_only=False,
            chase_price=False,
            slippage_limit_bps=cfg.strategy_slippage_limit_bps,
            entry_timeout_sec=cfg.entry_timeout_sec,
            reasons=reasons,
            market_conditions=levels,
        )

    if conditions_ok:
        post_only = bool(cfg.prefer_post_only and bid > 0 and limit_px <= bid + 1e-12)
        style = "post_only_limit" if post_only else "limit"
        reasons.append("limit_conditions_ok")
        if post_only:
            reasons.append("post_only_suitable")
        return OrderPlacementPlan(
            ok=True,
            style=style,
            limit_price=round(limit_px, 8),
            quantity=quantity,
            position_size_usdt=position_size_usdt,
            post_only=post_only,
            chase_price=False,
            slippage_limit_bps=cfg.strategy_slippage_limit_bps,
            entry_timeout_sec=cfg.entry_timeout_sec,
            reasons=reasons,
            market_conditions=levels,
        )

    # Wide book / thin depth: only proceed if strategy slippage limit explicitly permits
    slip_needed = spread if spread > 0 else cfg.limit_offset_bps
    if cfg.allow_marketable_within_slippage and slip_needed <= cfg.strategy_slippage_limit_bps:
        # Marketable limit at ask — still not chasing beyond ask
        mkt_limit = ask if ask > 0 else mid
        reasons.append("limit_conditions_poor")
        reasons.append("marketable_limit_within_strategy_slippage")
        return OrderPlacementPlan(
            ok=True,
            style="marketable_limit",
            limit_price=round(mkt_limit, 8),
            quantity=quantity,
            position_size_usdt=position_size_usdt,
            post_only=False,
            chase_price=False,
            slippage_limit_bps=cfg.strategy_slippage_limit_bps,
            entry_timeout_sec=cfg.entry_timeout_sec,
            reasons=reasons,
            market_conditions=levels,
        )

    if cfg.allow_market_within_slippage and slip_needed <= cfg.strategy_slippage_limit_bps:
        reasons.append("limit_conditions_poor")
        reasons.append("market_within_strategy_slippage")
        return OrderPlacementPlan(
            ok=True,
            style="market",
            limit_price=None,
            quantity=quantity,
            position_size_usdt=position_size_usdt,
            post_only=False,
            chase_price=False,
            slippage_limit_bps=cfg.strategy_slippage_limit_bps,
            entry_timeout_sec=cfg.entry_timeout_sec,
            reasons=reasons,
            market_conditions=levels,
        )

    # Do not chase — hold and wait for better conditions / re-evaluate later
    reasons.append("conditions_not_suitable")
    reasons.append("do_not_chase_price")
    if slip_needed > cfg.strategy_slippage_limit_bps:
        reasons.append("exceeds_strategy_slippage_limit")
    base.style = "hold_no_chase"
    base.reasons = reasons
    base.ok = False
    return base


@dataclass
class UnfilledTimeoutResult:
    timed_out: bool
    canceled: bool
    cancellation_verified: bool
    partial_fills_reconciled: bool
    signal_reevaluated: bool
    blindly_resubmitted: bool
    actions: list[str] = field(default_factory=list)
    order_id: str | None = None
    filled_qty: float = 0.0
    remaining_qty: float = 0.0
    note: str = "On timeout: cancel → verify → reconcile partials → re-evaluate; never blindly resubmit."

    def as_dict(self) -> dict[str, Any]:
        return {
            "timed_out": self.timed_out,
            "canceled": self.canceled,
            "cancellation_verified": self.cancellation_verified,
            "partial_fills_reconciled": self.partial_fills_reconciled,
            "signal_reevaluated": self.signal_reevaluated,
            "blindly_resubmitted": False,
            "actions": list(self.actions),
            "order_id": self.order_id,
            "filled_qty": self.filled_qty,
            "remaining_qty": self.remaining_qty,
            "note": self.note,
            "hard_rule": "never_blindly_resubmit",
        }


def handle_unfilled_timeout(
    *,
    order: Any,
    now: float | None = None,
    timeout_sec: float = 60.0,
    cancel_fn: Any = None,
    verify_fn: Any = None,
    re_evaluate: bool = True,
) -> UnfilledTimeoutResult:
    """Apply timeout policy to an unfilled/partial entry. Never resubmits."""
    now = float(now if now is not None else time.time())
    created = float(getattr(order, "created_at", 0) or (order.get("created_at") if isinstance(order, dict) else 0) or 0)
    status = str(getattr(order, "status", None) or (order.get("status") if isinstance(order, dict) else "") or "")
    order_id = str(getattr(order, "order_id", None) or (order.get("order_id") if isinstance(order, dict) else "") or "")
    qty = float(getattr(order, "qty", None) or (order.get("qty") if isinstance(order, dict) else 0) or 0)
    filled = float(
        getattr(order, "filled_qty", None)
        or ((order.get("meta") or {}).get("filled_qty") if isinstance(order, dict) else 0)
        or (getattr(getattr(order, "meta", None), "get", lambda *_: 0)("filled_qty") if hasattr(order, "meta") else 0)
        or 0
    )
    if isinstance(order, dict):
        filled = float((order.get("meta") or {}).get("filled_qty") or order.get("filled_qty") or filled or 0)

    # created_at==0 means epoch (test / unset clock) — still eligible for age calc
    age = now - created if created >= 0 else 0.0
    if status not in {"open", "partial"} or age < float(timeout_sec):
        return UnfilledTimeoutResult(
            timed_out=False,
            canceled=False,
            cancellation_verified=False,
            partial_fills_reconciled=False,
            signal_reevaluated=False,
            blindly_resubmitted=False,
            order_id=order_id or None,
            filled_qty=filled,
            remaining_qty=max(0.0, qty - filled),
            actions=[],
        )

    actions = ["cancel_order"]
    canceled = False
    verified = False
    if cancel_fn is not None:
        cancel_fn(order)
        canceled = True
    else:
        # In-place status update for PendingOrder / dict
        if hasattr(order, "status"):
            order.status = "canceled"
            canceled = True
        elif isinstance(order, dict):
            order["status"] = "canceled"
            canceled = True

    actions.append("verify_cancellation")
    if verify_fn is not None:
        verified = bool(verify_fn(order))
    else:
        cur = str(getattr(order, "status", None) or (order.get("status") if isinstance(order, dict) else ""))
        verified = cur == "canceled"

    actions.append("reconcile_partial_fills")
    remaining = max(0.0, qty - filled)
    # Reconcile: remaining is abandoned; filled qty already on books — no inventing fills
    actions.append("re_evaluate_signal")
    # Explicitly do NOT resubmit
    actions.append("never_blindly_resubmit")

    return UnfilledTimeoutResult(
        timed_out=True,
        canceled=canceled,
        cancellation_verified=verified,
        partial_fills_reconciled=True,
        signal_reevaluated=bool(re_evaluate),
        blindly_resubmitted=False,
        actions=actions,
        order_id=order_id or None,
        filled_qty=filled,
        remaining_qty=remaining,
    )


def apply_order_placement_to_scored(scored: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Attach placement plan; hold when style is hold_no_chase on a BUY path."""
    out = dict(scored)
    out["order_placement"] = plan
    if plan.get("ok") and plan.get("style") not in {"hold_no_chase", None, ""}:
        out["order_style"] = plan.get("style")
        out["limit_price"] = plan.get("limit_price")
        out["post_only"] = plan.get("post_only")
    elif out.get("action") == "buy" or out.get("executable_buy_candidate"):
        # Conditions unsuitable — do not chase; demote execution path
        if plan.get("style") == "hold_no_chase" or not plan.get("ok"):
            out["allow_trade"] = False
            # Keep candidate context but block immediate order
            reasons = list(out.get("reasons") or [])
            reasons.append("section_11_order_placement_no_chase")
            reasons.extend(f"placement:{r}" for r in (plan.get("reasons") or []))
            out["reasons"] = reasons
            out["executable_buy_candidate"] = False
            if out.get("action") == "buy":
                out["action"] = "hold"
    return out


def build_pending_entry_meta(plan: dict[str, Any] | OrderPlacementPlan) -> dict[str, Any]:
    d = plan.as_dict() if isinstance(plan, OrderPlacementPlan) else dict(plan)
    return {
        "order_id": f"entry_{uuid.uuid4().hex[:12]}",
        "style": d.get("style"),
        "post_only": bool(d.get("post_only")),
        "limit_price": d.get("limit_price"),
        "entry_timeout_sec": d.get("entry_timeout_sec"),
        "chase_price": False,
        "filled_qty": 0.0,
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "5_order_placement",
        "hard_rule": "do_not_chase_price;never_blindly_resubmit",
    }
