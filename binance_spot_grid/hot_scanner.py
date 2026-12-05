"""Hot Binance spot pair scanner (5m / 10m / 15m volume surge).

Finds USDT pairs where recent volume is rising vs the prior window, ranks them,
and suggests an auto-switch target. Long-only bots should prefer volume↑ + price↑.

Public data via data-api.binance.vision (works where api.binance.com is geo-blocked).
"""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

from .market_data import _http_get_json, ccxt_to_binance

logger = logging.getLogger(__name__)

_TICKER_24H = (
    "https://data-api.binance.vision/api/v3/ticker/24hr",
    "https://api.binance.com/api/v3/ticker/24hr",
)
_KLINES = (
    "https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}",
    "https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}",
)

_LEVERAGE_RE = re.compile(
    r"(UP|DOWN|BULL|BEAR|3L|3S|2L|2S)$", re.IGNORECASE
)
_STABLE_BASES = {
    "USDT",
    "USDC",
    "FDUSD",
    "TUSD",
    "BUSD",
    "DAI",
    "USDE",
    "USD1",
    "EUR",
    "AEUR",
}


@dataclass
class HotScannerConfig:
    enabled: bool = False
    quote_asset: str = "USDT"
    min_quote_volume_24h: float = 400_000.0
    min_trades_24h: int = 2_000
    candidate_pool: int = 40
    kline_workers: int = 8
    min_vol_ratio_5m: float = 1.25
    min_hot_score: float = 1.15
    min_prev_quote_vol_5m: float = 2_000.0  # avoid 0→spike fake ratios on new listings
    min_now_quote_vol_5m: float = 5_000.0
    max_vol_ratio: float = 8.0  # cap extreme ratios for ranking stability
    max_tick_bps: float = 10.0  # BANK=100bps/tick → instant stop-loss death
    min_last_price: float = 0.05  # skip ultra-penny noise names
    prefer_price_up: bool = True
    max_spread_bps: float = 35.0
    scan_interval_sec: float = 60.0
    flat_scan_interval_sec: float = 25.0  # rescan faster when ready to switch
    switch_cooloff_sec: float = 120.0
    min_hold_before_switch_sec: float = 180.0
    block_cold_rebuy: bool = True  # don't rebuy current if it's not in hot top
    rotate_cold_position: bool = False  # IOC rotate was pure fee churn
    denylist: tuple[str, ...] = ()
    allowlist: tuple[str, ...] = ()  # if set, only these bases


@dataclass
class HotPair:
    symbol: str  # CCXT style BASE/USDT
    binance: str
    score: float
    vol_ratio_5m: float
    vol_ratio_10m: float
    vol_ratio_15m: float
    change_5m_bps: float
    quote_volume_24h: float
    price_change_pct_24h: float
    last_price: float


@dataclass
class HotScannerState:
    last_scan_ts: float = 0.0
    last_switch_ts: float = 0.0
    current_symbol: str = ""
    top: list[HotPair] = field(default_factory=list)
    last_reason: str = ""
    last_error: str = ""
    scans: int = 0


def _fetch_json_hosts(urls: tuple[str, ...], *, timeout: float = 20.0) -> Any:
    last_err: Exception | None = None
    for url in urls:
        try:
            return _http_get_json(url, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 — try next host
            last_err = exc
    raise RuntimeError(f"hot scanner fetch failed: {last_err}")


def fetch_all_usdt_tickers(*, timeout: float = 25.0) -> list[dict[str, Any]]:
    data = _fetch_json_hosts(_TICKER_24H, timeout=timeout)
    if not isinstance(data, list):
        raise RuntimeError("ticker/24hr did not return a list")
    return data


def _is_tradable_usdt(symbol: str, cfg: HotScannerConfig) -> bool:
    sym = symbol.upper()
    if not sym.endswith(cfg.quote_asset):
        return False
    base = sym[: -len(cfg.quote_asset)]
    if not base or base in _STABLE_BASES:
        return False
    if _LEVERAGE_RE.search(base):
        return False
    if cfg.denylist and base in {d.upper() for d in cfg.denylist}:
        return False
    if cfg.allowlist and base not in {a.upper() for a in cfg.allowlist}:
        return False
    return True


def _ccxt_symbol(binance_symbol: str, quote: str = "USDT") -> str:
    b = binance_symbol.upper()
    if b.endswith(quote):
        return f"{b[:-len(quote)]}/{quote}"
    return b


def _kline_quote_vols(rows: list[Any]) -> list[float]:
    """Kline index 7 = quote asset volume."""
    out: list[float] = []
    for row in rows or []:
        try:
            out.append(float(row[7]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _kline_closes(rows: list[Any]) -> list[float]:
    out: list[float] = []
    for row in rows or []:
        try:
            out.append(float(row[4]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def fetch_klines(
    binance_symbol: str,
    *,
    interval: str,
    limit: int,
    timeout: float = 8.0,
) -> list[Any]:
    last_err: Exception | None = None
    for tmpl in _KLINES:
        url = tmpl.format(symbol=binance_symbol, interval=interval, limit=limit)
        try:
            data = _http_get_json(url, timeout=timeout)
            if isinstance(data, list):
                return data
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(f"klines {binance_symbol} {interval}: {last_err}")


def _ratio(cur: float, prev: float, *, cap: float = 8.0) -> float:
    if prev <= 1e-9:
        return 0.0
    return min(cap, cur / prev)


def score_pair_from_klines(
    *,
    symbol_ccxt: str,
    binance: str,
    k5: list[Any],
    k15: list[Any],
    quote_volume_24h: float,
    price_change_pct_24h: float,
    last_price: float,
    cfg: HotScannerConfig,
) -> HotPair | None:
    vols5 = _kline_quote_vols(k5)
    closes5 = _kline_closes(k5)
    vols15 = _kline_quote_vols(k15)
    if len(vols5) < 4 or len(vols15) < 2 or len(closes5) < 2:
        return None

    # Exclude forming candle partially? Use completed: drop last if wanted.
    # Keep last as "current" surge (more reactive for hot discovery).
    v5_now, v5_prev = vols5[-1], vols5[-2]
    v10_now = vols5[-1] + vols5[-2]
    v10_prev = vols5[-3] + vols5[-4]
    v15_now, v15_prev = vols15[-1], vols15[-2]

    # Absolute floors — ratio-only picks ghost/new listings (e.g. KAT r5=300×)
    if v5_prev < cfg.min_prev_quote_vol_5m or v5_now < cfg.min_now_quote_vol_5m:
        return None
    if v15_prev < cfg.min_prev_quote_vol_5m * 0.8:
        return None

    cap = float(cfg.max_vol_ratio)
    r5 = _ratio(v5_now, v5_prev, cap=cap)
    r10 = _ratio(v10_now, v10_prev, cap=cap)
    r15 = _ratio(v15_now, v15_prev, cap=cap)

    chg_bps = 0.0
    if closes5[-2] > 0:
        chg_bps = (closes5[-1] - closes5[-2]) / closes5[-2] * 10_000

    if cfg.prefer_price_up and chg_bps < -15:
        # Volume dump / panic — skip for long-only
        return None
    if cfg.prefer_price_up and price_change_pct_24h <= -15 and chg_bps < 5:
        # Already bleeding on the day — don't chase dump volume
        return None
    if r5 < cfg.min_vol_ratio_5m and r15 < cfg.min_vol_ratio_5m:
        return None

    # Hot score: volume surge primary, mild boost for green 5m
    chg_n = max(-1.0, min(1.0, chg_bps / 40.0))
    score = 0.40 * r5 + 0.25 * r10 + 0.25 * r15 + 0.10 * (1.0 + chg_n)
    if score < cfg.min_hot_score:
        return None

    return HotPair(
        symbol=symbol_ccxt,
        binance=binance,
        score=float(score),
        vol_ratio_5m=float(r5),
        vol_ratio_10m=float(r10),
        vol_ratio_15m=float(r15),
        change_5m_bps=float(chg_bps),
        quote_volume_24h=float(quote_volume_24h),
        price_change_pct_24h=float(price_change_pct_24h),
        last_price=float(last_price),
    )


def _prefilter_tickers(
    tickers: list[dict[str, Any]], cfg: HotScannerConfig
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for t in tickers:
        sym = str(t.get("symbol") or "")
        if not _is_tradable_usdt(sym, cfg):
            continue
        try:
            qv = float(t.get("quoteVolume") or 0)
            cnt = int(float(t.get("count") or 0))
            last = float(t.get("lastPrice") or 0)
            chg = float(t.get("priceChangePercent") or 0)
        except (TypeError, ValueError):
            continue
        if qv < cfg.min_quote_volume_24h or cnt < cfg.min_trades_24h or last <= 0:
            continue
        if last < cfg.min_last_price:
            continue
        rows.append(
            {
                "symbol": sym,
                "quoteVolume": qv,
                "count": cnt,
                "lastPrice": last,
                "priceChangePercent": chg,
            }
        )
    # Prefer liquid names that are already moving today
    rows.sort(
        key=lambda r: (
            abs(float(r["priceChangePercent"])),
            float(r["quoteVolume"]),
        ),
        reverse=True,
    )
    return rows[: max(5, int(cfg.candidate_pool))]


def scan_hot_pairs(cfg: HotScannerConfig) -> list[HotPair]:
    """Scan Binance USDT spot for 5/10/15m volume hot pairs."""
    tickers = fetch_all_usdt_tickers()
    candidates = _prefilter_tickers(tickers, cfg)
    if not candidates:
        return []

    hot: list[HotPair] = []

    def _one(row: dict[str, Any]) -> HotPair | None:
        binance = str(row["symbol"])
        try:
            k5 = fetch_klines(binance, interval="5m", limit=6)
            k15 = fetch_klines(binance, interval="15m", limit=4)
            return score_pair_from_klines(
                symbol_ccxt=_ccxt_symbol(binance, cfg.quote_asset),
                binance=binance,
                k5=k5,
                k15=k15,
                quote_volume_24h=float(row["quoteVolume"]),
                price_change_pct_24h=float(row["priceChangePercent"]),
                last_price=float(row["lastPrice"]),
                cfg=cfg,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("hot score skip %s: %s", binance, exc)
            return None

    with ThreadPoolExecutor(max_workers=max(2, int(cfg.kline_workers))) as pool:
        futs = [pool.submit(_one, row) for row in candidates]
        for fut in as_completed(futs):
            try:
                pair = fut.result()
            except Exception:  # noqa: BLE001
                continue
            if pair:
                hot.append(pair)

    hot.sort(key=lambda p: p.score, reverse=True)
    return hot


def maybe_pick_switch(
    state: HotScannerState,
    cfg: HotScannerConfig,
    *,
    current_symbol: str,
    flat: bool,
    now: float | None = None,
    force_scan: bool = False,
) -> tuple[str | None, str]:
    """Return (new_symbol_or_None, reason). Only switches when flat + cooloffs OK."""
    if not cfg.enabled:
        return None, "hot_disabled"
    ts = time.time() if now is None else now
    state.current_symbol = current_symbol

    interval = cfg.flat_scan_interval_sec if flat else cfg.scan_interval_sec
    need_scan = force_scan or (ts - state.last_scan_ts >= interval) or not state.top
    if not need_scan:
        top = state.top
    else:
        try:
            state.top = scan_hot_pairs(cfg)
            state.last_scan_ts = ts
            state.scans += 1
            state.last_error = ""
            top = state.top
        except Exception as exc:  # noqa: BLE001
            state.last_error = str(exc)
            state.last_reason = f"scan_error:{exc}"
            logger.warning("hot scan failed: %s", exc)
            return None, state.last_reason

    if not top:
        state.last_reason = "no_hot_pairs"
        return None, state.last_reason

    best = top[0]
    if best.symbol == current_symbol:
        state.last_reason = f"stay_{best.symbol}_score_{best.score:.2f}"
        return None, state.last_reason

    if not flat:
        state.last_reason = f"wait_flat_for_{best.symbol}"
        return None, state.last_reason

    if ts - state.last_switch_ts < cfg.switch_cooloff_sec:
        state.last_reason = "switch_cooloff"
        return None, state.last_reason

    if (
        state.last_switch_ts > 0
        and ts - state.last_switch_ts < cfg.min_hold_before_switch_sec
    ):
        state.last_reason = "min_hold_symbol"
        return None, state.last_reason

    state.last_reason = (
        f"switch_{current_symbol}_to_{best.symbol}_score_{best.score:.2f}"
        f"_r5_{best.vol_ratio_5m:.2f}"
    )
    return best.symbol, state.last_reason


def current_is_hot(state: HotScannerState, symbol: str, *, top_n: int = 5) -> bool:
    tops = {p.symbol for p in (state.top or [])[: max(1, top_n)]}
    return symbol in tops


def hot_status(state: HotScannerState, cfg: HotScannerConfig) -> dict[str, Any]:
    return {
        "enabled": cfg.enabled,
        "scans": state.scans,
        "last_scan_ts": state.last_scan_ts,
        "last_switch_ts": state.last_switch_ts,
        "current_symbol": state.current_symbol,
        "last_reason": state.last_reason,
        "last_error": state.last_error or None,
        "top": [
            {
                "symbol": p.symbol,
                "score": round(p.score, 3),
                "vol_ratio_5m": round(p.vol_ratio_5m, 3),
                "vol_ratio_10m": round(p.vol_ratio_10m, 3),
                "vol_ratio_15m": round(p.vol_ratio_15m, 3),
                "change_5m_bps": round(p.change_5m_bps, 1),
                "quote_volume_24h": round(p.quote_volume_24h, 0),
                "price_change_pct_24h": round(p.price_change_pct_24h, 2),
                "last_price": p.last_price,
            }
            for p in state.top[:8]
        ],
        "note": (
            "Auto hot-pair: Binance USDT spot volume surge 5m/10m/15m. "
            "Switches only when flat; denylists leverage/stables; long-only."
        ),
    }
