"""Step 8.6 — Free / Zero Paid Subscription Architecture.

Bot runs on a 100% free technology stack. No paid API, premium indicator,
CoinGlass paid plan, TradingView subscription, Google Cloud paid service,
or AI subscription is required.

Exchange Trading Fee and Funding Fee may apply per market rules —
those are not subscriptions.

Hard rules:
- Never invent / fake missing free-market data.
- If critical free data is missing → skip the trade.
- Free public APIs first; cache/optimize under rate limits.
- Own liquidation intelligence ≠ CoinGlass paid heatmap parity.
"""

from __future__ import annotations

import importlib.util
from typing import Any


FREE_STACK: dict[str, str] = {
    "Binance Futures API": "Free API",
    "Binance WebSocket": "Free",
    "TradingView Indicators": "Own implementation (not TradingView subscription)",
    "CoinGlass": "Free data / alternative only — never paid plan",
    "Python": "Free",
    "FastAPI": "Free",
    "PostgreSQL": "Free (optional self-hosted)",
    "SQLite": "Free (default on droplet)",
    "Redis": "Free (optional self-hosted)",
    "React / Vue / Admin UI": "Own development (static FastAPI UI)",
    "Machine Learning": "Open source / local weights",
    "Admin Dashboard": "Own development",
}

BINANCE_FREE_ANALYSIS: tuple[str, ...] = (
    "OHLCV Candles",
    "Volume Analysis",
    "Order Book",
    "Recent Trades",
    "Open Interest",
    "Funding Rate",
    "Long/Short Statistics (where free endpoint exists)",
    "Liquidation Events (where available)",
    "Mark Price",
    "Premium Index",
)

FREE_AI_ENGINE: dict[str, str] = {
    "technical_analysis": "Python-based (own indicators)",
    "pandas_numpy": "Allowed open-source (optional offline training)",
    "ta_lib": "Optional OSS / own indicator calculation",
    "scikit_learn": "Optional OSS offline training",
    "xgboost": "Optional OSS offline training",
    "runtime_classifier": "Pure-Python JSON weights (no paid AI API)",
    "backtesting": "Historical / synth walk-forward (own engine)",
    "probability": "Statistical calibration store (local)",
}

# These are market costs, not SaaS subscriptions
ALLOWED_MARKET_COSTS: tuple[str, ...] = (
    "exchange_trading_fee",
    "funding_fee",
)

FORBIDDEN_PAID: dict[str, str] = {
    "openai": "Paid AI API",
    "anthropic": "Paid AI API",
    "google.generativeai": "Paid AI API",
    "gemini": "Paid AI API",
    "cohere": "Paid AI API",
    "tradingview": "Paid charting / indicator subscription",
    "tvdatafeed": "TradingView data dependency",
    "pinecone": "Paid vector DB",
    "langchain_openai": "Paid AI wrapper",
    "boto3": "AWS paid cloud SDK (disallowed as required dep)",
    "google.cloud": "Google Cloud paid SDK",
}

# CoinGlass free/public endpoints may be used; paid plans must never be required
COINGLASS_POLICY: dict[str, Any] = {
    "paid_plan_required": False,
    "paid_liquidation_heatmap": False,
    "status": "optional_free_or_unused",
    "own_liquidation_intelligence": True,
    "parity_claim": False,
    "note": (
        "Own liquidation intelligence from Binance free data. "
        "Not claimed equivalent to CoinGlass paid liquidation heatmap."
    ),
}

FREE_ONLY_POLICY: dict[str, str] = {
    "1": "No paid API subscription.",
    "2": "No paid AI model / API.",
    "3": "No paid indicator.",
    "4": "No paid charting subscription.",
    "5": "No paid cloud service as a hard dependency.",
    "6": "Free public API is first choice.",
    "7": "Analysis and dashboard run on own server.",
    "8": "API limits → request optimization and caching.",
    "9": "Never analyze with fake data when free data is missing.",
    "10": "Implement only what free services allow.",
}

# Critical free Binance fields — missing any → skip trade (no fabrication)
CRITICAL_FREE_FIELDS: tuple[str, ...] = (
    "price",
    "mark_price",
    "open_interest",
    "funding_rate",
)

# Runtime packages that are OK if present (OSS); none are required paid
ALLOWED_OPTIONAL_OSS: tuple[str, ...] = (
    "numpy",
    "pandas",
    "sklearn",
    "xgboost",
    "talib",
    "redis",
    "psycopg",
)


class FreeOnlyArchitecture:
    """Runtime policy center for zero paid subscription architecture."""

    name = "free_only_architecture_v1"
    step = "8.6"

    def __init__(self) -> None:
        self._last_gate: dict[str, Any] | None = None

    def snapshot(self) -> dict[str, Any]:
        audit = self.audit_imports()
        return {
            "ok": True,
            "step": self.step,
            "engine": self.name,
            "zero_paid_subscription": True,
            "paid_api_required": False,
            "paid_ai_required": False,
            "paid_indicator_required": False,
            "paid_charting_required": False,
            "paid_cloud_required": False,
            "free_stack": dict(FREE_STACK),
            "binance_free_analysis": list(BINANCE_FREE_ANALYSIS),
            "free_ai_engine": dict(FREE_AI_ENGINE),
            "allowed_market_costs": list(ALLOWED_MARKET_COSTS),
            "forbidden_paid": dict(FORBIDDEN_PAID),
            "coinglass": dict(COINGLASS_POLICY),
            "policy": dict(FREE_ONLY_POLICY),
            "critical_free_fields": list(CRITICAL_FREE_FIELDS),
            "limitation": (
                "Free API rate limits, data availability, and uptime mean "
                "institutional-grade data is not always available. "
                "Missing free data → bot skips the trade."
            ),
            "import_audit": audit,
            "last_gate": self._last_gate,
            "architecture_flow": [
                "Zero Subscription Bot",
                "Binance Free Market Data (REST + WebSocket)",
                "Python Analysis Engine (candle + indicator + price action)",
                "Local AI / ML (scoring + probability + coin ranking)",
                "Trading & Risk Engine (multi-entry + SL + TP)",
                "Self-hosted Admin Dashboard",
            ],
            "profitability_promised": False,
            "rule": "skip_trade_on_missing_free_data_never_fake",
        }

    def audit_imports(self) -> dict[str, Any]:
        """Detect forbidden paid SDK modules if somehow installed."""
        found: list[dict[str, str]] = []
        for mod, reason in FORBIDDEN_PAID.items():
            root = mod.split(".")[0]
            if importlib.util.find_spec(root) is not None:
                # boto3 / google may exist on some hosts — flag, do not hard-crash process
                found.append({"module": mod, "reason": reason})
        optional_present = [
            name
            for name in ALLOWED_OPTIONAL_OSS
            if importlib.util.find_spec(name) is not None
        ]
        # Only treat AI/charting SaaS as hard violations; cloud SDKs are advisory
        hard = [
            f
            for f in found
            if not f["module"].startswith(("boto3", "google.cloud", "google.generativeai"))
        ]
        return {
            "forbidden_detected": found,
            "hard_violations": hard,
            "compliant": len(hard) == 0,
            "optional_oss_present": optional_present,
            "note": (
                "Hard violations = AI/charting paid SDKs. "
                "Cloud SDKs listed as advisory only if present on host."
            ),
        }

    def trade_gate(
        self,
        *,
        report: dict[str, Any] | None = None,
        futures_intel: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Skip new trades when critical free data is missing or fabricated."""
        reasons: list[str] = []
        rep = report or {}
        fi = futures_intel or rep.get("futures_intel") or {}
        if not isinstance(fi, dict):
            fi = {}

        # Policy: never fill missing with estimates
        if fi.get("fill_missing_with_estimates") is True:
            reasons.append("fabricated_missing_data_forbidden")

        if fi.get("cancel_signal") or rep.get("signal_cancelled"):
            reasons.append("missing_critical_futures_data")

        dq = fi.get("data_quality") or rep.get("data_quality") or {}
        if isinstance(dq, dict) and dq.get("cancel_signal"):
            reasons.append("data_quality_cancel_signal")

        # Explicit missing critical free fields from collected intel
        missing: list[str] = []
        collected = set(fi.get("collected") or [])
        status = str(fi.get("status") or "")
        if status in {"cancel", "error"}:
            reasons.append(f"futures_intel_status_{status}")

        # Field presence checks only when futures intel was actually evaluated
        intel_evaluated = bool(fi.get("status") or fi.get("collected") or fi.get("data_quality"))
        funding = fi.get("funding") if isinstance(fi.get("funding"), dict) else {}
        oi = fi.get("oi") if isinstance(fi.get("oi"), dict) else {}
        if intel_evaluated:
            price = rep.get("last_close")
            mark = fi.get("mark_price") or funding.get("mark_price")
            if price is None and mark is None and "price" not in collected:
                missing.append("price")
            if funding.get("funding_rate") is None and "funding_rate" not in collected:
                missing.append("funding_rate")
            if (
                oi.get("open_interest") is None
                and oi.get("sumOpenInterest") is None
                and "open_interest" not in collected
            ):
                missing.append("open_interest")

        # CoinGlass paid heatmap must never be required to trade
        cg = fi.get("coinglass") if isinstance(fi.get("coinglass"), dict) else {}
        if cg.get("require_paid_plan") or cg.get("paid_plan_required"):
            reasons.append("coinglass_paid_plan_forbidden")

        if missing:
            reasons.append("critical_free_fields_missing:" + ",".join(sorted(set(missing))))

        audit = self.audit_imports()
        if not audit.get("compliant"):
            reasons.append("forbidden_paid_sdk_present")

        allowed = len(reasons) == 0
        gate = {
            "allowed": allowed,
            "ok": allowed,
            "step": self.step,
            "engine": self.name,
            "reasons": reasons,
            "missing_fields": missing,
            "zero_paid_subscription": True,
            "fake_data_used": False,
            "skip_on_missing": True,
            "rule": "skip_trade_on_missing_free_data_never_fake",
        }
        if not allowed:
            gate["error"] = "free_architecture_gate_blocked"
        self._last_gate = gate
        return gate
