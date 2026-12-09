"""Live USDT-M execution adapter — arming-gated; default OFF.

Does not deploy. Will not send orders unless FuturesSettings is fully live-armed
and kill switch is clear. After market entry, places algo CONDITIONAL SL/TP and
verifies via openAlgoOrders; flattens if SL missing.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.execution.reconcile import reconcile_symbol
from futures_ai_bot.market_data.binance_futures_public import normalize_fapi_symbol
from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
from futures_ai_bot.risk import AccountRiskState, evaluate_entry_risk
from futures_ai_bot.security.arming import assert_orders_allowed


def _tp_from_fill_and_sl(
    *, side: str, fill: float, sl: float, rr: float
) -> float | None:
    """TP so that |TP−fill| = rr × |fill−SL|. Returns None if SL geometry invalid."""
    if fill <= 0 or sl <= 0 or rr <= 0:
        return None
    side_u = side.upper()
    if side_u == "BUY":
        risk = fill - sl
        if risk <= 0:
            return None
        return fill + rr * risk
    if side_u == "SELL":
        risk = sl - fill
        if risk <= 0:
            return None
        return fill - rr * risk
    return None


@dataclass
class LiveBroker:
    settings: FuturesSettings = field(default_factory=load_settings)
    client: BinanceFuturesSignedClient = field(default_factory=BinanceFuturesSignedClient)
    state: AccountRiskState = field(default_factory=AccountRiskState)
    kill_switch_path: str | Path | None = None

    def open_entry(
        self,
        *,
        symbol: str,
        side: str,
        mark_price: float,
        quantity: float | None = None,
        structure_type: str = "unknown",
        score: float = 0.0,
        now_ts: float | None = None,
        require_tp: bool | None = None,
        sl_price: float | None = None,
        tp_price: float | None = None,
    ) -> dict[str, Any]:
        now = float(time.time() if now_ts is None else now_ts)
        if require_tp is None:
            # Smart SL/TP always attaches a TP; else honor fixed-% flag
            if sl_price is not None and tp_price is not None:
                require_tp = True
            else:
                require_tp = bool(getattr(self.settings, "use_fixed_take_profit", False))
        # Hard arming gate — default config fails here (paper / not live-armed).
        try:
            assert_orders_allowed(self.settings, live=True, kill_switch_path=self.kill_switch_path)
        except PermissionError as exc:
            return {"ok": False, "reason": "live_not_armed", "rejects": [str(exc)], "deploy": False}

        if not self.client.can_send():
            return {"ok": False, "reason": "missing_credentials", "rejects": ["missing_binance_api_credentials"]}

        risk = evaluate_entry_risk(
            settings=self.settings,
            state=self.state,
            mark_price=mark_price,
            now_ts=now,
            kill_switch_path=self.kill_switch_path,
            live=True,
        )
        if not risk.ok:
            return {"ok": False, "reason": risk.reason, "rejects": list(risk.rejects), "risk": risk.as_dict()}

        sizing = risk.sizing
        qty = float(quantity if quantity is not None else sizing.get("quantity") or 0.0)
        if qty <= 0:
            return {"ok": False, "reason": "invalid_quantity", "rejects": ["invalid_quantity"]}

        sym = normalize_fapi_symbol(symbol)
        side_u = side.upper()
        close_side = "SELL" if side_u == "BUY" else "BUY"
        leverage = int(sizing["leverage"])

        # Best-effort margin/leverage setup (marginType may no-op if already set)
        try:
            self.client.set_leverage(sym, leverage)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": "leverage_setup_failed", "rejects": [str(exc)[:200]]}
        try:
            self.client.set_margin_type(sym, self.settings.margin_type)
        except Exception:
            # Binance returns error if already CROSSED — ignore in adapter; contract tests cover happy path
            pass

        # Qty is expected pre-rounded by caller (dashboard hub). Only normalize string form.
        qty = float(f"{float(qty):.10f}".rstrip("0").rstrip(".") or "0")
        if qty <= 0:
            return {"ok": False, "reason": "invalid_quantity", "rejects": ["invalid_quantity"]}

        tick_size = 0.1
        try:
            from futures_ai_bot.market_data.binance_futures_public import BinanceFuturesPublicClient
            from futures_ai_bot.market_data.filters import symbol_filters

            info = BinanceFuturesPublicClient().exchange_info()
            tick_size = float(symbol_filters(info, sym)["tick_size"])
        except Exception:
            tick_size = 0.1

        cid = f"fab-{uuid.uuid4().hex[:16]}"
        try:
            entry = self.client.place_market_order(
                symbol=sym, side=side_u, quantity=qty, client_order_id=cid
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": "entry_failed", "rejects": [str(exc)[:300]]}

        # Prefer actual fill avg for exit geometry (avoids TP<$SL when mark slips)
        fill_px = mark_price
        try:
            avg = float(entry.get("avgPrice") or 0) if isinstance(entry, dict) else 0.0
            if avg <= 0 and isinstance(entry, dict):
                avg = float(entry.get("price") or 0)
            if avg > 0:
                fill_px = avg
        except Exception:
            fill_px = mark_price

        rr = float(getattr(self.settings, "rr_tp", 1.5) or 1.5)
        if sl_price is not None:
            # Keep structure SL; rebuild TP from fill so reward = rr × risk
            sl_trigger = float(sl_price)
            tp_trigger = _tp_from_fill_and_sl(
                side=side_u, fill=float(fill_px), sl=float(sl_trigger), rr=rr
            )
            if tp_trigger is None and tp_price is not None:
                tp_trigger = float(tp_price)
        elif tp_price is not None and sl_price is None:
            sl_pct = float(self.settings.stop_loss_pct)
            if side_u == "BUY":
                sl_trigger = fill_px * (1.0 - sl_pct / 100.0)
            else:
                sl_trigger = fill_px * (1.0 + sl_pct / 100.0)
            tp_trigger = float(tp_price)
        else:
            sl_pct = float(self.settings.stop_loss_pct)
            tp_pct = float(self.settings.take_profit_pct)
            if side_u == "BUY":
                sl_trigger = fill_px * (1.0 - sl_pct / 100.0)
                tp_trigger = fill_px * (1.0 + tp_pct / 100.0)
            else:
                sl_trigger = fill_px * (1.0 + sl_pct / 100.0)
                tp_trigger = fill_px * (1.0 - tp_pct / 100.0)

        # Round triggerPrice to PRICE_FILTER tick (avoids Binance -1111)
        from futures_ai_bot.market_data.filters import round_to_step

        try:
            sl_trigger = round_to_step(float(sl_trigger), tick_size, mode="round")
            tp_trigger = round_to_step(float(tp_trigger), tick_size, mode="round")
        except Exception:
            sl_trigger = float(f"{float(sl_trigger):.2f}")
            tp_trigger = float(f"{float(tp_trigger):.2f}")

        # Guard: rounded SL/TP must stay on the correct side of fill
        def _nudge(px: float, *, above: bool) -> float:
            try:
                step = float(tick_size) if tick_size else 0.0
                if step > 0:
                    return round_to_step(px + (step if above else -step), step, mode="round")
            except Exception:
                pass
            return px * (1.001 if above else 0.999)

        if side_u == "BUY" and sl_trigger >= fill_px:
            sl_trigger = _nudge(fill_px, above=False)
        if side_u == "SELL" and sl_trigger <= fill_px:
            sl_trigger = _nudge(fill_px, above=True)
        if require_tp:
            if side_u == "BUY" and tp_trigger <= fill_px:
                tp_trigger = _nudge(fill_px, above=True)
            if side_u == "SELL" and tp_trigger >= fill_px:
                tp_trigger = _nudge(fill_px, above=False)
            # Only rebuild TP from RR when structure/smart SL was supplied.
            # Fixed TAKE_PROFIT_PCT must NOT be overwritten by RR_TP (VVV bug:
            # RR_TP=1 collapsed 1.2% TP down to ~1R / ~0.7%).
            if sl_price is not None:
                rebuilt = _tp_from_fill_and_sl(
                    side=side_u, fill=float(fill_px), sl=float(sl_trigger), rr=rr
                )
                if rebuilt is not None:
                    try:
                        tp_trigger = round_to_step(float(rebuilt), tick_size, mode="round")
                    except Exception:
                        tp_trigger = float(rebuilt)

        sl_resp: Any = None
        tp_resp: Any = None
        try:
            # closePosition=true avoids qty precision mismatch on algo SL/TP
            sl_resp = self.client.place_algo_conditional(
                symbol=sym,
                side=close_side,
                order_type="STOP_MARKET",
                trigger_price=float(sl_trigger),
                quantity=None,
                close_position=True,
                client_algo_id=f"{cid}-sl",
            )
            if require_tp:
                tp_resp = self.client.place_algo_conditional(
                    symbol=sym,
                    side=close_side,
                    order_type="TAKE_PROFIT_MARKET",
                    trigger_price=float(tp_trigger),
                    quantity=None,
                    close_position=True,
                    client_algo_id=f"{cid}-tp",
                )
        except Exception as exc:  # noqa: BLE001
            flatten = self._emergency_flatten(sym, side_u, qty)
            return {
                "ok": False,
                "reason": "protection_failed_flattened",
                "rejects": [str(exc)[:300]],
                "entry": entry,
                "flatten": flatten,
            }

        algos = self.client.open_algo_orders(sym)
        has_sl = any(
            str(a.get("type") or a.get("orderType") or "").upper() in {"STOP_MARKET", "STOP"}
            for a in algos
        )
        if not has_sl:
            flatten = self._emergency_flatten(sym, side_u, qty)
            return {
                "ok": False,
                "reason": "sl_not_visible_on_openAlgoOrders",
                "rejects": ["missing_algo_stop_loss"],
                "entry": entry,
                "sl": sl_resp,
                "tp": tp_resp,
                "open_algo_orders": algos,
                "flatten": flatten,
            }

        report = reconcile_symbol(self.client, sym, expect_open=True, require_algo_sl=True)
        return {
            "ok": True,
            "reason": "live_opened_protected",
            "symbol": sym,
            "side": side_u,
            "quantity": qty,
            "structure_type": structure_type,
            "score": score,
            "entry": entry,
            "fill_price": fill_px,
            "sl_trigger": sl_trigger,
            "tp_trigger": tp_trigger,
            "r_multiple": rr,
            "sl": sl_resp,
            "tp": tp_resp,
            "open_algo_orders": algos,
            "reconcile": report.as_dict(),
            "deploy": False,
            "note": "Live adapter only — droplet deploy is a separate explicit unlock.",
        }

    def _emergency_flatten(self, symbol: str, entry_side: str, quantity: float) -> Any:
        close_side = "SELL" if entry_side.upper() == "BUY" else "BUY"
        try:
            return self.client.place_market_order(
                symbol=symbol,
                side=close_side,
                quantity=quantity,
                client_order_id=f"fab-flat-{uuid.uuid4().hex[:12]}",
                reduce_only=True,
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:300]}
