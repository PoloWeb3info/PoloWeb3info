"""Strategy Engine (Backend Engine B.7).

Hard rule: Strategy NEVER sends orders to Binance (or any exchange).
It only decides whether to emit an OrderIntent. Placement is exclusively
Risk Management Engine → Order Management Engine.
"""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.strategy_controls import StrategyControls, load_controls


class StrategyEngine:
    name = "Strategy Engine"
    engine_id = "strategy_engine"

    # Explicitly no execution / exchange clients on this engine.
    FORBIDDEN_ATTRS = ("execution", "place", "client", "orders", "exchange")

    def controls(self) -> StrategyControls:
        return load_controls()

    def decide(self, scored_signal: dict[str, Any]) -> dict[str, Any]:
        """Return execute intent flag only — never places an order."""
        ctrl = self.controls()
        base = {
            "engine": self.engine_id,
            "ok": True,
            "controls": ctrl.as_dict(),
            "emits": "order_intent_only",
        }
        if ctrl.kill_switch_active:
            return {**base, "execute": False, "reason": "kill_switch_active"}
        if ctrl.trading_paused:
            return {**base, "execute": False, "reason": "trading_paused"}
        if not ctrl.master_enabled:
            return {**base, "execute": False, "reason": "master_disabled"}
        if not ctrl.signal_strategy_enabled:
            return {**base, "execute": False, "reason": "signal_strategy_disabled"}
        if not ctrl.auto_execute_enabled:
            return {**base, "execute": False, "reason": "auto_execute_disabled"}
        # Paper OR authorized live strategy must be on (live path uses live_strategy_enabled).
        if not ctrl.paper_trading_enabled and not ctrl.live_strategy_enabled:
            return {**base, "execute": False, "reason": "paper_and_live_disabled"}
        if not scored_signal.get("allow_trade"):
            return {**base, "execute": False, "reason": "signal_not_actionable"}
        # §9.1 — score never independently authorizes a trade
        if scored_signal.get("score_authorizes_trade") is True:
            return {
                **base,
                "execute": False,
                "reason": "score_must_not_authorize_trade",
                "note": "engineering_rule_score_not_authorization",
            }
        classification = scored_signal.get("classification") or (scored_signal.get("scoring") or {}).get(
            "classification"
        )
        if classification == "reject":
            return {
                **base,
                "execute": False,
                "reason": "score_classification_reject",
                "classification": classification,
                "score": scored_signal.get("score"),
            }
        # §11 — BUY needs market opportunity and/or §10 strategy winner (never single-indicator)
        if scored_signal.get("action") == "buy":
            md = scored_signal.get("market_detection") or {}
            has_opp = bool(md.get("opportunity_detected"))
            has_strat = bool(
                scored_signal.get("strategy_id")
                or ((scored_signal.get("strategy_evaluation") or {}).get("winner") or {}).get("strategy_id")
            )
            if not has_opp and not has_strat:
                return {
                    **base,
                    "execute": False,
                    "reason": "section_11_market_detection_required",
                    "market_detection": md,
                    "note": "complete_signal_to_execution_workflow_required",
                }
        # §9.2 — executable BUY requires all mandatory conditions
        if scored_signal.get("action") == "buy" and not scored_signal.get("executable_buy_candidate"):
            return {
                **base,
                "execute": False,
                "reason": "mandatory_conditions_not_met",
                "failed": (scored_signal.get("mandatory_conditions") or {}).get("failed"),
                "signal_id": scored_signal.get("signal_id"),
            }
        # §11 Step 3 — Risk Engine must pass all checks before BUY intent
        if scored_signal.get("action") == "buy":
            rv = scored_signal.get("risk_validation") or {}
            if rv.get("rejected") or not rv.get("passed"):
                return {
                    **base,
                    "execute": False,
                    "reason": "section_11_risk_validation_failed",
                    "failed": rv.get("failed"),
                    "risk_validation": rv,
                    "note": "reject_if_any_risk_condition_fails",
                }
        # Futures: qty/plan come from open_futures_position — skip spot §11.4/5 demotions.
        from spot_ta_bot.modules.futures.config import market_type_is_futures

        _futures_mode = market_type_is_futures()
        # §11 Step 4 — Position sizing must produce a valid qty (not SL% alone)
        if scored_signal.get("action") == "buy" and not _futures_mode:
            ps = scored_signal.get("position_sizing") or {}
            if not ps.get("ok"):
                return {
                    **base,
                    "execute": False,
                    "reason": "section_11_position_sizing_failed",
                    "failed": ps.get("reasons"),
                    "position_sizing": ps,
                    "note": "not_stop_loss_pct_alone",
                }
        # §11 Step 5 — Order placement plan must be ok (no chase / hold_no_chase blocks)
        if scored_signal.get("action") == "buy" and not _futures_mode:
            op = scored_signal.get("order_placement") or {}
            if not op.get("ok") or op.get("style") == "hold_no_chase":
                return {
                    **base,
                    "execute": False,
                    "reason": "section_11_order_placement_blocked",
                    "failed": op.get("reasons"),
                    "order_placement": op,
                    "note": "do_not_chase_price;never_blindly_resubmit",
                }
        # Qualified/Strong still require allow_trade from the full engine+controls path above
        return {
            **base,
            "execute": True,
            "reason": "strategy_go",
            "action": scored_signal.get("action"),
            "classification": classification,
            "score": scored_signal.get("score"),
            "score_authorizes_trade": False,
            "signal_id": scored_signal.get("signal_id"),
            "executable_buy_candidate": scored_signal.get("executable_buy_candidate"),
            "risk_validated": True,
            "position_sized": True,
            "order_style": (scored_signal.get("order_placement") or {}).get("style"),
            "quantity": (scored_signal.get("position_sizing") or {}).get("quantity"),
            "position_size_usdt": (scored_signal.get("position_sizing") or {}).get("position_size_usdt")
            or scored_signal.get("position_size_usdt"),
            "note": "strategy_never_sends_orders_to_binance;score_is_not_authorization;mandatory_gates_required;risk_validated;position_sized;order_planned",
        }
