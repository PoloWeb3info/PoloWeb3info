"""Top-100 liquid Binance USDT-M perpetual universe."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.market_data.binance_futures_public import BinanceFuturesPublicClient
from spot_ta_bot.modules.futures.config import FuturesConfig, load_futures_config


_STABLE_OR_JUNK = {
    "USDCUSDT",
    "BUSDUSDT",
    "TUSDUSDT",
    "FDUSDUSDT",
    "DAIUSDT",
    "EURUSDT",
    "GBPUSDT",
}


def _normalize_fapi_symbol(symbol: str) -> str:
    return str(symbol or "").replace("/", "").replace("-", "").upper()


def is_tradable_usdtm_perp(
    symbol: str,
    *,
    cfg: FuturesConfig | None = None,
    client: BinanceFuturesPublicClient | None = None,
) -> bool:
    """True when symbol is a TRADING USDT-M perpetual (not a Top-100 rank check)."""
    cfg = cfg or load_futures_config()
    client = client or BinanceFuturesPublicClient()
    sym = _normalize_fapi_symbol(symbol)
    if not sym.endswith("USDT") or sym in _STABLE_OR_JUNK or "_" in sym:
        return False
    info = client.exchange_info()
    for s in info.get("symbols") or []:
        if not isinstance(s, dict):
            continue
        if str(s.get("symbol") or "") != sym:
            continue
        ctype = str(s.get("contractType") or "PERPETUAL").upper()
        if ctype != "PERPETUAL":
            return False
        if str(s.get("quoteAsset") or "") != cfg.quote_asset:
            return False
        return str(s.get("status") or "TRADING") == "TRADING"
    return False


def check_symbol_in_top100(
    symbol: str,
    *,
    cfg: FuturesConfig | None = None,
    client: BinanceFuturesPublicClient | None = None,
) -> dict[str, Any]:
    """Gate entry against Top-N USDT-M universe with clear failure reasons.

    On ranking API failure, fall back to tradable-perp check so a live buy is not
    silently swallowed as ``not_in_top100_universe``.
    """
    cfg = cfg or load_futures_config()
    client = client or BinanceFuturesPublicClient()
    sym = _normalize_fapi_symbol(symbol)
    try:
        rows = fetch_top100_usdtm_symbols(cfg=cfg, client=client)
    except Exception as exc:  # noqa: BLE001
        try:
            tradable = is_tradable_usdtm_perp(sym, cfg=cfg, client=client)
        except Exception as exc2:  # noqa: BLE001
            return {
                "ok": False,
                "reason": "universe_fetch_failed",
                "symbol": sym,
                "error": f"{exc};{exc2}"[:300],
            }
        if tradable:
            return {
                "ok": True,
                "reason": "universe_rank_unavailable_perp_ok",
                "symbol": sym,
                "universe_size": 0,
                "soft": True,
            }
        return {
            "ok": False,
            "reason": "universe_fetch_failed",
            "symbol": sym,
            "error": str(exc)[:300],
        }

    allowed = {str(r.get("symbol") or "") for r in rows}
    if sym in allowed:
        return {
            "ok": True,
            "reason": "in_top100_universe",
            "symbol": sym,
            "universe_size": len(allowed),
        }

    # Soft-allow: if the symbol is a valid TRADING USDT-M perpetual but just
    # missed the computed Top-N slice (due to min_quote_volume floor or
    # rounding), don't silently swallow live buys.
    try:
        if is_tradable_usdtm_perp(sym, cfg=cfg, client=client):
            return {
                "ok": True,
                "reason": "outside_top100_but_tradable_perp",
                "symbol": sym,
                "universe_size": len(allowed),
                "soft": True,
            }
    except Exception as exc:  # noqa: BLE001
        # Preserve original Top-N failure reason when the soft check fails.
        return {
            "ok": False,
            "reason": "not_in_top100_universe",
            "symbol": sym,
            "universe_size": len(allowed),
            "soft_check_error": str(exc)[:200],
        }

    return {
        "ok": False,
        "reason": "not_in_top100_universe",
        "symbol": sym,
        "universe_size": len(allowed),
    }


def fetch_top100_usdtm_symbols(
    *,
    cfg: FuturesConfig | None = None,
    client: BinanceFuturesPublicClient | None = None,
) -> list[dict[str, Any]]:
    """Return Top-N USDT-M perps by 24h quote volume (≥ min floor)."""
    cfg = cfg or load_futures_config()
    client = client or BinanceFuturesPublicClient()
    info = client.exchange_info()
    tradable: set[str] = set()
    for s in info.get("symbols") or []:
        if not isinstance(s, dict):
            continue
        ctype = str(s.get("contractType") or "PERPETUAL").upper()
        if ctype != "PERPETUAL":
            continue
        if str(s.get("quoteAsset") or "") != cfg.quote_asset:
            continue
        if str(s.get("status") or "TRADING") != "TRADING":
            continue
        sym = str(s.get("symbol") or "")
        if not sym.endswith("USDT") or sym in _STABLE_OR_JUNK:
            continue
        # Skip dated delivery symbols
        if "_" in sym:
            continue
        tradable.add(sym)

    rows: list[dict[str, Any]] = []
    for t in client.ticker_24hr():
        sym = str(t.get("symbol") or "")
        if sym not in tradable:
            continue
        try:
            qv = float(t.get("quoteVolume") or 0)
            chg = float(t.get("priceChangePercent") or 0)
            last = float(t.get("lastPrice") or 0)
        except (TypeError, ValueError):
            continue
        if qv < float(cfg.min_quote_volume_24h):
            continue
        rows.append(
            {
                "symbol": sym,
                "symbol_display": f"{sym[:-4]}/USDT" if sym.endswith("USDT") else sym,
                "quote_volume_24h": qv,
                "change_24h_pct": chg,
                "last_price": last,
                "market_type": "futures",
            }
        )
    rows.sort(key=lambda r: -float(r["quote_volume_24h"]))
    return rows[: max(1, int(cfg.universe_size))]
