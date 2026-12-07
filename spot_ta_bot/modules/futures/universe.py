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
