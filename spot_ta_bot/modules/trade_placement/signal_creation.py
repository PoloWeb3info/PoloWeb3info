"""PRD §11 Step 2 — Signal Creation.

Signal Engine creates a BUY *candidate* (not an order).
Example shape: Symbol · Direction · Strategy · Score · Timeframe · Status.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.strategy_management import STRATEGY_LABELS

# Friendly short names for §11 candidate display
STRATEGY_SHORT_NAMES: dict[str, str] = {
    "strategy_a_ema_rsi_pullback": "EMA + RSI Pullback",
    "strategy_b_regression_channel_reclaim": "Regression Pullback",
    "strategy_c_volume_breakout_retest": "Volume Breakout Retest",
    "strategy_d_bollinger_mean_reversion": "Bollinger Mean Reversion",
}

STATUS_LABELS: dict[str, str] = {
    "strong_candidate": "Strong",
    "qualified_candidate": "Qualified",
    "reject": "Reject",
}


@dataclass
class BuyCandidate:
    """§11 Step 2 BUY candidate — illustrative assembly, not an exchange order."""

    candidate_id: str
    symbol: str
    direction: str  # BUY
    strategy: str
    strategy_id: str
    signal_score: float
    score_scale: int
    timeframe: str
    signal_status: str  # Strong | Qualified | Reject
    classification: str
    signal_id: str = ""
    opportunity_id: str = ""
    places_order: bool = False
    illustrative_note: str = (
        "Score and status come from the Signal Engine (§9.1). "
        "Example values in the PRD are illustrative, not live market signals."
    )
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "2_signal_creation"
    created_at: float = field(default_factory=time.time)
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "direction": self.direction,
            "strategy": self.strategy,
            "strategy_id": self.strategy_id,
            "signal_score": self.signal_score,
            "score_display": f"{int(round(self.signal_score))}/{self.score_scale}",
            "score_scale": self.score_scale,
            "timeframe": self.timeframe,
            "signal_status": self.signal_status,
            "classification": self.classification,
            "signal_id": self.signal_id,
            "opportunity_id": self.opportunity_id,
            "places_order": False,
            "created_at": self.created_at,
            "meta": self.meta,
            "illustrative_note": self.illustrative_note,
            "note": "BUY candidate only — mandatory gates and risk still required before execution.",
            "hard_rule": "no_immediate_buy_on_single_indicator",
        }


def _display_symbol(symbol: str) -> str:
    s = (symbol or "").upper().replace("/", "")
    return s or "UNKNOWN"


def _strategy_label(strategy_id: str | None, scored: dict[str, Any]) -> tuple[str, str]:
    sid = str(strategy_id or scored.get("strategy_id") or "")
    winner = ((scored.get("strategy_evaluation") or {}).get("winner") or {})
    if not sid:
        sid = str(winner.get("strategy_id") or "")
    if sid:
        short = STRATEGY_SHORT_NAMES.get(sid) or STRATEGY_LABELS.get(sid, sid)
        return sid, short
    # Fallback naming when channel reclaim fired without §10 winner id
    return "", "Regression Pullback"


def create_buy_candidate(
    *,
    symbol: str,
    scored: dict[str, Any],
    market_detection: dict[str, Any] | None = None,
    timeframe: str | None = None,
) -> BuyCandidate | None:
    """Assemble a §11 Step 2 BUY candidate from Signal Engine output.

    Returns None when there is no buy-leaning candidate to surface
    (hold/sell or reject with no score path). Qualified/Strong buys are
    preferred; Reject may still be recorded for audit with status Reject.
    """
    market_detection = market_detection or scored.get("market_detection") or {}
    action = str(scored.get("action") or "hold").lower()
    classification = str(
        scored.get("classification")
        or (scored.get("scoring") or {}).get("classification")
        or "reject"
    )
    score = float(scored.get("score") or (scored.get("scoring") or {}).get("score") or 0)

    # Only create a BUY candidate when direction is buy OR engine scored a buy-path
    # that was demoted (still useful as audit) — PRD example is BUY + Qualified.
    want_buy = action == "buy" or bool(scored.get("executable_buy_candidate"))
    buy_leaning = want_buy or (
        classification in {"strong_candidate", "qualified_candidate"}
        and (
            market_detection.get("opportunity_detected")
            or scored.get("strategy_id")
            or ((scored.get("strategy_evaluation") or {}).get("winner"))
        )
    )
    if not buy_leaning and action != "buy":
        # Still emit a candidate shell when score path explicitly marked buy then demoted
        reasons = [str(r) for r in (scored.get("reasons") or [])]
        if not any("buy" in r.lower() or "mandatory" in r.lower() for r in reasons):
            return None

    sid, strategy_name = _strategy_label(None, scored)
    tf = timeframe or str(
        ((scored.get("strategy_evaluation") or {}).get("winner") or {}).get("timeframe")
        or scored.get("entry_timeframe")
        or "15m"
    )
    # Prefer configured entry TF from strategy catalog if present on scored
    if scored.get("strategy_timeframe"):
        tf = str(scored["strategy_timeframe"])

    status = STATUS_LABELS.get(classification, classification.replace("_", " ").title())
    direction = "BUY" if (action == "buy" or want_buy or buy_leaning) else action.upper()

    # If demoted to hold after gates, keep Direction=BUY as candidate intent for Step 2
    if action == "hold" and buy_leaning:
        direction = "BUY"

    return BuyCandidate(
        candidate_id=f"cand_{uuid.uuid4().hex}",
        symbol=_display_symbol(symbol),
        direction=direction,
        strategy=strategy_name,
        strategy_id=sid,
        signal_score=round(score, 2),
        score_scale=100,
        timeframe=tf,
        signal_status=status,
        classification=classification,
        signal_id=str(scored.get("signal_id") or ""),
        opportunity_id=str(market_detection.get("opportunity_id") or ""),
        meta={
            "action_after_gates": action,
            "allow_trade": bool(scored.get("allow_trade")),
            "executable_buy_candidate": bool(scored.get("executable_buy_candidate")),
            "classification_label": scored.get("classification_label"),
            "score_authorizes_trade": False,
            "example_shape": {
                "Symbol": _display_symbol(symbol),
                "Direction": "BUY",
                "Strategy": strategy_name or "Regression Pullback",
                "Signal Score": f"{int(round(score))}/100",
                "Timeframe": tf,
                "Signal Status": status,
            },
        },
    )


def _history_path() -> Path:
    raw = (
        os.getenv("BUY_CANDIDATE_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base / "buy_candidates.json"


def persist_buy_candidate(candidate: BuyCandidate | dict[str, Any], *, limit: int = 200) -> dict[str, Any]:
    path = _history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = candidate.as_dict() if isinstance(candidate, BuyCandidate) else dict(candidate)
    existing: dict[str, Any] = {"ok": True, "candidates": []}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            existing = {"ok": True, "candidates": []}
    rows = list(existing.get("candidates") or [])
    rows.append(entry)
    if limit and len(rows) > limit:
        rows = rows[-limit:]
    payload = {"ok": True, "candidates": rows, "updated_at": time.time()}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)
    return {"ok": True, "path": str(path), "count": len(rows), "candidate_id": entry.get("candidate_id")}


def load_buy_candidates(*, limit: int = 50) -> dict[str, Any]:
    path = _history_path()
    if not path.is_file():
        return {"ok": True, "candidates": [], "path": str(path)}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {"ok": True, "candidates": [], "path": str(path)}
    rows = list(raw.get("candidates") or [])
    if limit:
        rows = rows[-limit:]
    return {"ok": True, "candidates": rows, "path": str(path), "updated_at": raw.get("updated_at")}
