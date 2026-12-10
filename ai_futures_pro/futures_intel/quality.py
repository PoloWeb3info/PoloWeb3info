"""Step 4.4 — Data Quality System for futures sources.

Per source: last updated, API availability, delay, missing detection,
reliability, fallback provider.

Hard rule: never invent/fill missing critical futures data. If critical
data is unavailable, cancel the trading signal.
"""

from __future__ import annotations

import time
from typing import Any


# Reliability 0–1 for known providers (static prior; degraded on errors)
SOURCE_CATALOG: dict[str, dict[str, Any]] = {
    "premium_index": {
        "provider": "binance_fapi",
        "reliability": 0.95,
        "fallback": "binance_funding_rate_hist",
        "critical": True,
        "fields": ["funding_rate", "mark_price", "index_price"],
        "max_delay_sec": 30,
    },
    "open_interest": {
        "provider": "binance_fapi",
        "reliability": 0.93,
        "fallback": "binance_open_interest_hist",
        "critical": True,
        "fields": ["open_interest"],
        "max_delay_sec": 60,
    },
    "open_interest_hist": {
        "provider": "binance_futures_data",
        "reliability": 0.9,
        "fallback": None,
        "critical": False,
        "fields": ["oi_change"],
        "max_delay_sec": 120,
    },
    "funding_rate_hist": {
        "provider": "binance_fapi",
        "reliability": 0.9,
        "fallback": None,
        "critical": False,
        "fields": ["funding_rate"],
        "max_delay_sec": 300,
    },
    "global_ls": {
        "provider": "binance_futures_data",
        "reliability": 0.85,
        "fallback": "top_ls_account",
        "critical": False,
        "fields": ["long_short_ratio"],
        "max_delay_sec": 180,
    },
    "top_ls_account": {
        "provider": "binance_futures_data",
        "reliability": 0.85,
        "fallback": "top_ls_position",
        "critical": False,
        "fields": ["long_short_ratio"],
        "max_delay_sec": 180,
    },
    "top_ls_position": {
        "provider": "binance_futures_data",
        "reliability": 0.85,
        "fallback": "global_ls",
        "critical": False,
        "fields": ["long_short_ratio"],
        "max_delay_sec": 180,
    },
    "taker_ls": {
        "provider": "binance_futures_data",
        "reliability": 0.88,
        "fallback": "agg_trades",
        "critical": False,
        "fields": ["taker_buy_sell"],
        "max_delay_sec": 180,
    },
    "depth": {
        "provider": "binance_fapi",
        "reliability": 0.92,
        "fallback": None,
        "critical": False,
        "fields": ["order_book"],
        "max_delay_sec": 15,
    },
    "agg_trades": {
        "provider": "binance_fapi",
        "reliability": 0.9,
        "fallback": None,
        "critical": False,
        "fields": ["cvd"],
        "max_delay_sec": 30,
    },
    "spot_price": {
        "provider": "binance_spot",
        "reliability": 0.94,
        "fallback": "premium_index.index_price",
        "critical": False,
        "fields": ["basis"],
        "max_delay_sec": 15,
    },
    "klines_price": {
        "provider": "binance_fapi",
        "reliability": 0.96,
        "fallback": None,
        "critical": True,
        "fields": ["price"],
        "max_delay_sec": 60,
    },
    "coinglass": {
        "provider": "coinglass",
        "reliability": 0.7,
        "fallback": "binance_structure_proxy",
        "critical": False,
        "fields": ["liquidations", "liquidation_heatmap"],
        "max_delay_sec": 300,
        "note": "Often estimated/modelled — never treated as real liq book",
    },
    "force_order_ws": {
        "provider": "binance_ws",
        "reliability": 0.8,
        "fallback": "coinglass",
        "critical": False,
        "fields": ["liquidations"],
        "max_delay_sec": 60,
    },
}

CRITICAL_SOURCES = [k for k, v in SOURCE_CATALOG.items() if v.get("critical")]


def _now_ms() -> int:
    return int(time.time() * 1000)


def record_source_fetch(
    *,
    name: str,
    ok: bool,
    fetched_at_ms: int | None = None,
    error: str | None = None,
    payload_ts_ms: int | None = None,
    used_fallback: str | None = None,
    missing_fields: list[str] | None = None,
) -> dict[str, Any]:
    """Build per-source quality row."""
    meta = SOURCE_CATALOG.get(name, {})
    now = fetched_at_ms or _now_ms()
    delay_sec = None
    if payload_ts_ms is not None and payload_ts_ms > 0:
        delay_sec = max(0.0, (now - payload_ts_ms) / 1000.0)
    max_delay = float(meta.get("max_delay_sec") or 120)
    delayed = bool(delay_sec is not None and delay_sec > max_delay)
    reliability = float(meta.get("reliability") or 0.5)
    if not ok:
        reliability = round(reliability * 0.35, 3)
    elif delayed:
        reliability = round(reliability * 0.75, 3)
    if used_fallback:
        reliability = round(min(reliability, float(meta.get("reliability") or 0.5) * 0.85), 3)

    missing = list(missing_fields or ([] if ok else list(meta.get("fields") or [name])))
    return {
        "source": name,
        "provider": meta.get("provider") or "unknown",
        "last_updated_ms": now if ok else None,
        "last_updated_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now / 1000)) if ok else None,
        "api_availability": "up" if ok else "down",
        "data_delay_sec": round(delay_sec, 3) if delay_sec is not None else None,
        "delayed": delayed,
        "missing_data": missing,
        "missing": bool(missing) or not ok,
        "source_reliability": reliability,
        "fallback_provider": used_fallback or meta.get("fallback"),
        "used_fallback": bool(used_fallback),
        "critical": bool(meta.get("critical")),
        "error": error,
    }


def evaluate_data_quality(
    source_rows: dict[str, dict[str, Any]],
    *,
    collected_fields: list[str] | None = None,
    errors: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Aggregate quality + cancel policy for missing critical futures data."""
    sources = dict(source_rows)
    # Ensure catalog sources appear even if not fetched
    for name, meta in SOURCE_CATALOG.items():
        if name not in sources:
            sources[name] = record_source_fetch(
                name=name,
                ok=False,
                error="not_fetched",
                missing_fields=list(meta.get("fields") or [name]),
            )

    missing_critical = [
        s["source"]
        for s in sources.values()
        if s.get("critical") and (s.get("api_availability") != "up" or s.get("missing"))
    ]
    degraded = [
        s["source"]
        for s in sources.values()
        if s.get("api_availability") != "up" or s.get("delayed") or s.get("missing")
    ]

    cancel = bool(missing_critical)
    return {
        "step": "4.4",
        "engine": "data_quality_v1",
        "sources": sources,
        "source_list": sorted(sources.keys()),
        "critical_sources": list(CRITICAL_SOURCES),
        "missing_critical": missing_critical,
        "degraded_sources": degraded,
        "collected_fields": list(collected_fields or []),
        "errors": dict(errors or {}),
        "cancel_signal": cancel,
        "fill_missing_with_estimates": False,
        "rule": "missing_critical_futures_data_cancels_signal",
        "note": (
            "কোনো গুরুত্বপূর্ণ Futures Data পাওয়া না গেলে Bot সেটি অনুমান করে পূরণ করবে না। "
            "প্রয়োজনে Signal বাতিল করবে।"
        ),
    }


def apply_fallback_presence(
    primary: str,
    primary_ok: bool,
    fallback_name: str | None,
    fallback_ok: bool,
) -> str | None:
    """Return fallback id when primary failed and fallback succeeded — data still real, not invented."""
    if primary_ok:
        return None
    if fallback_name and fallback_ok:
        return fallback_name
    return None
