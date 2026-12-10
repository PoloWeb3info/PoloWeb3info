"""Entry Decision Engine — new entry authority (not threshold tweaks).

Developer rules:
- Trend-following market entry is closed (no chase on trend alone).
- Pullback + Confirmation required for continuation entries.
- Reversal setups only via a separately validated strategy.
- Ranging markets only via a separately validated strategy.
- Historical Backtest → Paper Trading first.
- Live Trading only when the new strategy proves better than baseline.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.strategy.validation import (
    BASELINE_OLD_LOGIC,
    STRATEGY_FAMILIES,
    can_authorize_live,
    can_authorize_paper,
    compare_to_baseline,
)


ENGINE_NAME = "entry_decision_engine_v1"

# Setup families the engine understands
SETUP_PULLBACK = "pullback_continuation"
SETUP_REVERSAL = "reversal"
SETUP_RANGING = "ranging"
SETUP_TREND_CHASE = "trend_chase"
SETUP_HIGH_VOL = "high_volatility"
SETUP_NONE = "none"


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _gates(candle: dict[str, Any] | None, advanced: dict[str, Any] | None) -> dict[str, bool]:
    c = candle or {}
    a = advanced or {}
    cg = c.get("gates") if isinstance(c.get("gates"), dict) else {}
    ag = a.get("gates") if isinstance(a.get("gates"), dict) else {}
    pullback = bool(cg.get("pullback_zone") or ag.get("pullback"))
    confirm = bool(
        cg.get("candle_confirm")
        or (c.get("ok") and c.get("confirm"))
        or ag.get("candle_closes")
    )
    pressure = bool(cg.get("pressure_fade") if "pressure_fade" in cg else True)
    sweep = bool(ag.get("liquidity_sweep"))
    return {
        "pullback": pullback,
        "confirmation": confirm,
        "pressure_fade": pressure,
        "liquidity_sweep": sweep,
        "pullback_and_confirm": pullback and confirm,
    }


def classify_setup_family(
    report: dict[str, Any] | None,
    decision: str,
    *,
    candle: dict[str, Any] | None = None,
    advanced: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Map the report into a setup family for the Entry Decision Engine."""
    rep = report or {}
    decision_u = (decision or "").upper()
    adv = advanced or rep.get("advanced_entry") or {}
    steps = adv.get("steps") if isinstance(adv.get("steps"), dict) else {}
    regime_row = steps.get("1_market_regime") or {}
    regime = str(
        regime_row.get("regime")
        or (adv.get("regime") if isinstance(adv.get("regime"), str) else "")
        or ""
    ).lower()
    if not regime:
        # Fallback light detect
        from ai_futures_pro.decision.advanced_entry import detect_market_regime

        regime = str(detect_market_regime(rep).get("regime") or "ranging").lower()

    candle = candle or rep.get("candle_entry") or {}
    g = _gates(candle, adv)
    entry_reason = str(
        (candle.get("reason") if isinstance(candle, dict) else None)
        or rep.get("entry_reason")
        or ""
    ).lower()
    chase_tokens = (
        "chase",
        "marubozu",
        "extended",
        "hh_supply",
        "ll_demand",
        "momentum",
        "no_pullback",
        "trend_only",
    )
    chase_hint = any(t in entry_reason for t in chase_tokens)

    family = SETUP_NONE
    why: list[str] = []

    if decision_u not in {"LONG", "SHORT"}:
        family = SETUP_NONE
        why.append("decision_wait")
    elif regime == "high_volatility":
        family = SETUP_HIGH_VOL
        why.append("regime_high_volatility")
    elif regime == "ranging":
        family = SETUP_RANGING
        why.append("regime_ranging")
    elif regime == "reversal":
        family = SETUP_REVERSAL
        why.append("regime_reversal")
    elif g["pullback_and_confirm"]:
        family = SETUP_PULLBACK
        why.append("pullback_and_confirmation")
    elif chase_hint or (not g["pullback"]):
        family = SETUP_TREND_CHASE
        why.append("trend_without_pullback" if not g["pullback"] else "chase_tokens")
    else:
        # Trend regime but missing confirmation → treat as incomplete chase
        family = SETUP_TREND_CHASE
        why.append("trend_missing_confirmation")

    return {
        "family": family,
        "regime": regime,
        "gates": g,
        "why": why,
        "decision": decision_u,
    }


def _strategy_row(
    strategy_id: str,
    strategy_validation: dict[str, Any] | None,
) -> dict[str, Any]:
    sv = strategy_validation or {}
    row = sv.get(strategy_id) if isinstance(sv, dict) else None
    return dict(row) if isinstance(row, dict) else {}


def _pick_authorizing_strategy(
    family: str,
    strategy_match: dict[str, Any] | None,
) -> str | None:
    """Choose which strategy id should authorize this family."""
    sm = strategy_match or {}
    matched = list(sm.get("matched_enabled") or sm.get("matched") or [])
    preferred = {
        SETUP_PULLBACK: ("trend_pullback", "pullback_continuation", "liquidity_sweep"),
        SETUP_REVERSAL: ("liquidity_reversal", "reversal_validated", "counter_trend"),
        SETUP_RANGING: ("range_trading", "mean_reversion", "range_fade"),
        SETUP_HIGH_VOL: ("volatility_breakout_validated",),
    }.get(family, ())
    for pid in preferred:
        if pid in matched or not matched:
            # Prefer preferred id even if not in matched — engine assigns family
            if pid in matched:
                return pid
    for pid in preferred:
        return pid  # assign preferred even when match list empty
    return matched[0] if matched else None


def run_entry_decision_engine(
    report: dict[str, Any] | None = None,
    *,
    decision: str | None = None,
    candle: dict[str, Any] | None = None,
    advanced: dict[str, Any] | None = None,
    strategy_match: dict[str, Any] | None = None,
    strategy_validation: dict[str, Any] | None = None,
    paper_mode: bool = True,
    live_mode: bool = False,
    baseline: dict[str, Any] | None = None,
    controlled_live_pilot: bool = False,
) -> dict[str, Any]:
    """Authoritative entry gate — replaces naked indicator/threshold tweaks."""
    rep = dict(report or {})
    decision_u = (decision or rep.get("decision") or "WAIT").upper()
    if decision_u not in {"LONG", "SHORT", "WAIT"}:
        decision_u = "WAIT"

    candle = candle or rep.get("candle_entry")
    advanced = advanced or rep.get("advanced_entry")
    strategy_match = strategy_match or rep.get("strategy_match")
    classified = classify_setup_family(
        rep, decision_u, candle=candle, advanced=advanced
    )
    family = classified["family"]
    gates = classified["gates"]
    baseline = baseline or BASELINE_OLD_LOGIC
    # Controlled live pilot: pullback+confirm may place without full proof pack.
    # Range/reversal still require separate validation. Full proof remains the
    # path to permanent live_eligible / production hardening.
    pilot_pullback_ok = bool(controlled_live_pilot) and family == SETUP_PULLBACK and bool(
        gates.get("pullback_and_confirm")
    )

    blocks: list[dict[str, Any]] = []
    authorizing: str | None = None
    validation_view: dict[str, Any] = {}

    def block(code: str, detail: str) -> None:
        blocks.append({"code": code, "detail": detail})

    # --- Hard family rules ---
    if family == SETUP_NONE or decision_u == "WAIT":
        block("decision_wait", "No LONG/SHORT decision for entry engine")
    elif family == SETUP_TREND_CHASE:
        block(
            "trend_following_entry_disabled",
            "Trend-following market entry closed — need pullback + confirmation",
        )
    elif family == SETUP_PULLBACK:
        if not gates.get("pullback_and_confirm"):
            block(
                "pullback_confirmation_required",
                "Pullback + Confirmation required — no entry without both",
            )
        else:
            authorizing = _pick_authorizing_strategy(family, strategy_match)
            authorizing = authorizing or "trend_pullback"
    elif family == SETUP_REVERSAL:
        authorizing = _pick_authorizing_strategy(family, strategy_match) or "counter_trend"
        row = _strategy_row(authorizing, strategy_validation)
        validation_view = {
            "strategy_id": authorizing,
            "family": STRATEGY_FAMILIES.get(authorizing, "reversal"),
            "stage": row.get("validation_stage") or row.get("stage") or "pending_backtest",
            "requires_separate_validation": True,
        }
        if not (
            can_authorize_paper(row)
            if paper_mode and not live_mode
            else can_authorize_live(row)
        ):
            # Reversal must be separately validated — paper needs at least backtested
            stage = str(validation_view["stage"])
            if stage in {"pending_backtest", "", "none"}:
                block(
                    "reversal_strategy_not_validated",
                    "Reversal setup requires a separately validated strategy (backtest first)",
                )
            elif live_mode and not can_authorize_live(row):
                block(
                    "reversal_not_live_eligible",
                    "Reversal strategy not proven better than baseline for live",
                )
        if not gates.get("liquidity_sweep"):
            block(
                "reversal_needs_sweep_confirm",
                "Reversal entry still needs liquidity sweep reclaim confirmation",
            )
        if not gates.get("confirmation"):
            block("reversal_needs_candle_confirm", "Reversal needs candle confirmation")
    elif family == SETUP_RANGING:
        authorizing = _pick_authorizing_strategy(family, strategy_match) or "mean_reversion"
        row = _strategy_row(authorizing, strategy_validation)
        validation_view = {
            "strategy_id": authorizing,
            "family": STRATEGY_FAMILIES.get(authorizing, "ranging"),
            "stage": row.get("validation_stage") or row.get("stage") or "pending_backtest",
            "requires_separate_validation": True,
        }
        stage = str(validation_view["stage"])
        if stage in {"pending_backtest", "", "none"} or not can_authorize_paper(row):
            block(
                "ranging_strategy_not_validated",
                "Ranging market — no trade without a separately validated range strategy",
            )
        elif live_mode and not can_authorize_live(row):
            block(
                "ranging_not_live_eligible",
                "Range strategy not proven vs baseline for live",
            )
    elif family == SETUP_HIGH_VOL:
        block(
            "high_volatility_wait",
            "High volatility — wait unless a validated volatility strategy authorizes (none by default)",
        )

    # --- Promotion path for live ---
    comparison = None
    if authorizing and not validation_view:
        row = _strategy_row(authorizing, strategy_validation)
        validation_view = {
            "strategy_id": authorizing,
            "family": STRATEGY_FAMILIES.get(authorizing, "pullback"),
            "stage": row.get("validation_stage") or row.get("stage") or "pending_backtest",
            "requires_separate_validation": STRATEGY_FAMILIES.get(authorizing)
            in {"reversal", "ranging"},
        }
        paper_metrics = row.get("paper_performance") or row.get("performance") or {}
        comparison = compare_to_baseline(paper_metrics, baseline)
        validation_view["beats_baseline"] = comparison.get("beats_baseline")
        validation_view["comparison"] = comparison

        if live_mode:
            if not can_authorize_live(row):
                if pilot_pullback_ok:
                    validation_view["controlled_live_pilot_authorized"] = True
                    validation_view["pilot_rule"] = (
                        "pullback_plus_confirm_may_place_in_controlled_live_pilot"
                    )
                else:
                    block(
                        "strategy_not_proven_vs_baseline",
                        "Live Trading blocked until strategy completes Historical Backtest, "
                        "Out-of-sample, Walk-forward, and Paper Trading — and beats baseline "
                        "on Net Profit after fees/funding, Profit Factor, Expectancy, Max DD, "
                        "and minimum trade sample",
                    )
        elif paper_mode:
            # Paper allowed for pullback_continuation even while pending_backtest
            # (paper is the validation path) — but not for unvalidated reversal/range
            # (already handled above).
            pass

    # Legacy strategy ids that must never authorize alone
    sm = strategy_match or {}
    legacy_only = set(sm.get("matched_enabled") or []) <= {
        "trend_following",
        "momentum",
        "breakout",
    } and family == SETUP_TREND_CHASE
    if legacy_only:
        block(
            "legacy_trend_strategy_not_entry_authority",
            "Old trend/momentum/breakout match alone is not Entry Decision authority",
        )

    ok = len(blocks) == 0 and decision_u in {"LONG", "SHORT"}
    primary = blocks[0]["code"] if blocks else None

    return {
        "ok": ok,
        "engine": ENGINE_NAME,
        "decision": decision_u if ok else "WAIT",
        "setup_family": family,
        "classification": classified,
        "authorizing_strategy": authorizing,
        "validation": validation_view or None,
        "baseline": {
            "id": baseline.get("id") or "old_logic_baseline",
            "note": baseline.get("note"),
        },
        "blocks": blocks,
        "primary": primary,
        "paper_mode": bool(paper_mode),
        "live_mode": bool(live_mode),
        "controlled_live_pilot": bool(controlled_live_pilot),
        "controlled_live_pilot_authorized": bool(
            (validation_view or {}).get("controlled_live_pilot_authorized")
        ),
        "promotion_path": [
            "historical_backtest",
            "paper_trading",
            "prove_better_than_baseline",
            "live_trading",
        ],
        "rules": [
            "no_trend_following_market_entry",
            "pullback_plus_confirmation_required",
            "reversal_separate_validated_strategy",
            "ranging_separate_validated_strategy",
            "backtest_and_paper_before_live",
            "live_only_if_proven_better_than_old",
        ],
        "note": (
            "Entry Decision Engine — new engine, not indicator-threshold tweaks; "
            "not a profitability promise"
        ),
        "fills_invented": False,
        "profitability_promised": False,
    }
