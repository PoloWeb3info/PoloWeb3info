"""PRD §11 Step 1 — Market Detection.

Scanner / MTF / analysis detect a *possible* trading opportunity.
This stage never places an order.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot

# Required checklist from PRD §11 Step 1 example (BTCUSDT-style confluence)
MARKET_DETECTION_CHECKS: tuple[str, ...] = (
    "positive_1h_trend",
    "positive_15m_trend",
    "m5_pullback",
    "regression_lower_channel_reclaim",
    "rsi_recovery",
    "volume_confirmation",
)

CHECK_LABELS: dict[str, str] = {
    "positive_1h_trend": "Positive 1h trend",
    "positive_15m_trend": "Positive 15m trend",
    "m5_pullback": "5m pullback",
    "regression_lower_channel_reclaim": "Regression lower channel reclaim",
    "rsi_recovery": "RSI recovery",
    "volume_confirmation": "Volume confirmation",
}


@dataclass
class DetectionCheck:
    id: str
    passed: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": CHECK_LABELS.get(self.id, self.id),
            "passed": self.passed,
            "detail": self.detail,
        }


@dataclass
class MarketDetection:
    """Possible trading opportunity — not an order."""

    symbol: str
    opportunity_id: str
    opportunity_detected: bool
    checks: list[DetectionCheck] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    source: str = "scanner_mtf_analysis"
    places_order: bool = False
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "1_market_detection"
    captured_at: float = field(default_factory=time.time)
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "symbol": self.symbol,
            "opportunity_id": self.opportunity_id,
            "opportunity_detected": self.opportunity_detected,
            "all_required_passed": self.opportunity_detected,
            "checks": [c.as_dict() for c in self.checks],
            "failed": list(self.failed),
            "passed_count": sum(1 for c in self.checks if c.passed),
            "total_checks": len(self.checks),
            "source": self.source,
            "places_order": False,
            "captured_at": self.captured_at,
            "meta": self.meta,
            "note": (
                "Market detection only. Bot must not place a BUY on a single "
                "indicator change (e.g. RSI cross 30)."
            ),
            "hard_rule": "no_immediate_buy_on_single_indicator",
        }


def _mtf_frame_bias(mtf: dict[str, Any], key: str) -> str | None:
    block = mtf.get(key)
    if isinstance(block, dict):
        if isinstance(block.get("bias"), dict):
            return block["bias"].get("bias")
        return block.get("bias")
    return None


def evaluate_market_detection(
    *,
    symbol: str,
    analysis: AnalysisSnapshot | None = None,
    market: MarketSnapshot | None = None,
    mtf: dict[str, Any] | None = None,
    scanner_hit: dict[str, Any] | None = None,
) -> MarketDetection:
    """Evaluate Step 1 opportunity checklist. Never places an order."""
    analysis = analysis or AnalysisSnapshot(symbol=symbol, ready=False)
    market = market or MarketSnapshot(symbol=symbol, ready=False)
    mtf = mtf or {}
    vals = ((analysis.indicators or {}).get("values") or {})
    reg = analysis.regression or {}
    channel = reg.get("channel_signals") or {}
    confluence = mtf.get("confluence") if isinstance(mtf.get("confluence"), dict) else {}
    conf_checks = {c.get("code"): c for c in (confluence.get("checks") or []) if isinstance(c, dict)}

    checks: list[DetectionCheck] = []

    # 1) Positive 1h trend
    h1 = _mtf_frame_bias(mtf, "direction")
    h1_ok = h1 == "bullish" or bool((conf_checks.get("h1_bullish") or {}).get("ok"))
    checks.append(DetectionCheck("positive_1h_trend", h1_ok, f"1h_bias={h1}"))

    # 2) Positive 15m trend
    m15 = _mtf_frame_bias(mtf, "confirmation")
    m15_ok = m15 == "bullish" or bool((conf_checks.get("m15_bullish") or {}).get("ok"))
    checks.append(DetectionCheck("positive_15m_trend", m15_ok, f"15m_bias={m15}"))

    # 3) 5m pullback
    entry = mtf.get("entry") if isinstance(mtf.get("entry"), dict) else {}
    pullback = bool(
        entry.get("pullback")
        or vals.get("ema_pullback_near_20")
        or (conf_checks.get("m5_pullback") or {}).get("ok")
    )
    checks.append(DetectionCheck("m5_pullback", pullback, f"pullback={pullback}"))

    # 4) Regression lower channel reclaim
    buy_codes = list(channel.get("buy_candidates") or channel.get("active_codes") or [])
    reclaim = (
        "lower_channel_reclaim" in buy_codes
        or bool(reg.get("near_lower") and str(reg.get("classification") or "") in {"bullish", "neutral_bullish", "sideways"})
        or bool((conf_checks.get("regression_lower_reclaim") or {}).get("ok"))
    )
    checks.append(
        DetectionCheck(
            "regression_lower_channel_reclaim",
            reclaim,
            f"near_lower={reg.get('near_lower')} codes={buy_codes}",
        )
    )

    # 5) RSI recovery (not merely RSI<=30)
    rsi = float(vals.get("rsi") or 0)
    rsi_recovery = bool(
        vals.get("rsi_rising")
        or (conf_checks.get("rsi_bullish_recovery") or {}).get("ok")
        or (30.0 < rsi <= 55.0 and float(vals.get("macd_hist") or 0) >= 0)
    )
    # Explicit: oversold alone is NOT enough
    oversold_only = rsi > 0 and rsi <= float(((analysis.indicators or {}).get("config") or {}).get("rsi_buy_below") or 30)
    if oversold_only and not rsi_recovery:
        rsi_recovery = False
    checks.append(
        DetectionCheck(
            "rsi_recovery",
            rsi_recovery,
            f"rsi={rsi} rising={bool(vals.get('rsi_rising'))} oversold_alone_insufficient={oversold_only and not rsi_recovery}",
        )
    )

    # 6) Volume confirmation
    vol_ratio = float(vals.get("volume_ratio") or (market.volume or {}).get("ratio") or 0)
    vol_ok = (
        vol_ratio >= 1.2
        or bool(vals.get("volume_breakout"))
        or bool((conf_checks.get("volume_confirmation") or {}).get("ok"))
    )
    checks.append(DetectionCheck("volume_confirmation", vol_ok, f"vol_ratio={vol_ratio}"))

    failed = [c.id for c in checks if not c.passed]
    # Opportunity requires ALL six checklist items (PRD example confluence)
    opportunity = len(failed) == 0 and not bool(confluence.get("veto"))

    oid = f"opp_{uuid.uuid4().hex}"
    meta = {
        "mtf_buy_candidate": bool(confluence.get("buy_candidate")),
        "mtf_veto": bool(confluence.get("veto")),
        "mtf_veto_reason": confluence.get("veto_reason"),
        "scanner_hit": bool(scanner_hit),
        "scanner_symbol": (scanner_hit or {}).get("symbol"),
        "scanner_score": (scanner_hit or {}).get("signal_score") or (scanner_hit or {}).get("score"),
    }
    return MarketDetection(
        symbol=symbol,
        opportunity_id=oid,
        opportunity_detected=opportunity,
        checks=checks,
        failed=failed,
        meta=meta,
    )


def _history_path() -> Path:
    raw = (
        os.getenv("MARKET_DETECTION_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base / "market_detections.json"


def persist_market_detection(detection: MarketDetection | dict[str, Any], *, limit: int = 200) -> dict[str, Any]:
    path = _history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = detection.as_dict() if isinstance(detection, MarketDetection) else dict(detection)
    existing: dict[str, Any] = {"ok": True, "detections": []}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            existing = {"ok": True, "detections": []}
    dets = list(existing.get("detections") or [])
    dets.append(entry)
    if limit and len(dets) > limit:
        dets = dets[-limit:]
    payload = {"ok": True, "detections": dets, "updated_at": time.time()}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)
    return {"ok": True, "path": str(path), "count": len(dets), "opportunity_id": entry.get("opportunity_id")}


def load_market_detections(*, limit: int = 50) -> dict[str, Any]:
    path = _history_path()
    if not path.is_file():
        return {"ok": True, "detections": [], "path": str(path)}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {"ok": True, "detections": [], "path": str(path)}
    dets = list(raw.get("detections") or [])
    if limit:
        dets = dets[-limit:]
    return {"ok": True, "detections": dets, "path": str(path), "updated_at": raw.get("updated_at")}
