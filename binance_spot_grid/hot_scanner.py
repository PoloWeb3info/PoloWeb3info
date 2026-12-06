"""Hot Binance spot pair scanner (volume surge + early price move).

User criteria:
  - Volume ≥50% higher vs prior 30m–1h window
  - Last 5–15m gain ≥ ~2% (first-move / pump)
  - Fine-tick liquid USDT pairs only (caller enforces tick)

Public data via data-api.binance.vision (works where api.binance.com is geo-blocked).
"""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

from .market_data import _http_get_json

logger = logging.getLogger(__name__)

_TICKER_24H = (
    "https://data-api.binance.vision/api/v3/ticker/24hr",
    "https://api.binance.com/api/v3/ticker/24hr",
)
_EXCHANGE_INFO = (
    "https://data-api.binance.vision/api/v3/exchangeInfo",
    "https://api.binance.com/api/v3/exchangeInfo",
)
_KLINES = (
    "https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}",
    "https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}",
)
_BOOK_TICKER = (
    "https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol={symbol}",
    "https://api.binance.com/api/v3/ticker/bookTicker?symbol={symbol}",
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
    # Broad liquid USDT floors so early pumps aren't missed
    min_quote_volume_24h: float = 100_000.0
    min_trades_24h: int = 200
    candidate_pool: int = 250  # deep-scan large liquid USDT set
    kline_workers: int = 12
    min_vol_ratio_5m: float = 1.30
    # User upgrade: vol ≥1.5× on 30m or 1h (required)
    min_vol_ratio_30m: float = 1.50
    min_vol_ratio_1h: float = 1.50
    # Live: 15m gain ≥1% (100bps); raise via HOT_MIN_GAIN_BPS when quieter
    min_gain_bps: float = 100.0
    min_hot_score: float = 1.10
    min_prev_quote_vol_5m: float = 1_000.0
    min_now_quote_vol_5m: float = 2_000.0
    max_vol_ratio: float = 12.0
    max_tick_bps: float = 40.0  # skip coarse-tick junk
    min_last_price: float = 0.02
    prefer_price_up: bool = True
    require_green: bool = True
    # Skip wide L1 spread. 25 bps = 0.25%.
    max_spread_bps: float = 25.0
    strict_vol_gain: bool = True  # require 30m/1h vol≥1.5× AND 15m gain≥floor
    scan_interval_sec: float = 45.0
    flat_scan_interval_sec: float = 30.0
    switch_cooloff_sec: float = 120.0
    min_hold_before_switch_sec: float = 120.0
    block_cold_rebuy: bool = True
    rotate_cold_position: bool = False
    max_active_pairs: int = 2  # focus: 2 concurrent grids
    denylist: tuple[str, ...] = ()
    allowlist: tuple[str, ...] = ()


@dataclass
class HotPair:
    symbol: str  # CCXT style BASE/USDT
    binance: str
    score: float
    vol_ratio_5m: float
    vol_ratio_10m: float
    vol_ratio_15m: float
    vol_ratio_30m: float
    vol_ratio_1h: float
    change_5m_bps: float
    change_15m_bps: float
    quote_volume_24h: float
    price_change_pct_24h: float
    last_price: float
    spread_bps: float = 0.0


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


def fetch_trading_usdt_symbols(*, timeout: float = 25.0) -> set[str]:
    """Binance symbols currently TRADING on spot (excludes BREAK/halted)."""
    data = _fetch_json_hosts(_EXCHANGE_INFO, timeout=timeout)
    out: set[str] = set()
    for sym in (data or {}).get("symbols") or []:
        try:
            if str(sym.get("status") or "") != "TRADING":
                continue
            if str(sym.get("quoteAsset") or "") != "USDT":
                continue
            if not bool(sym.get("isSpotTradingAllowed", True)):
                continue
            out.add(str(sym.get("symbol") or "").upper())
        except Exception:  # noqa: BLE001
            continue
    return out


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
    spread_bps: float = 0.0,
) -> HotPair | None:
    vols5 = _kline_quote_vols(k5)
    closes5 = _kline_closes(k5)
    vols15 = _kline_quote_vols(k15)
    closes15 = _kline_closes(k15)
    # Need ~24×5m for prior+current 1h, and ≥2×15m
    if len(vols5) < 14 or len(vols15) < 2 or len(closes5) < 4:
        return None

    v5_now, v5_prev = vols5[-1], vols5[-2]
    v10_now = vols5[-1] + vols5[-2]
    v10_prev = vols5[-3] + vols5[-4]
    v15_now, v15_prev = vols15[-1], vols15[-2]

    # 30m = 6×5m, 1h = 12×5m vs prior window
    v30_now = sum(vols5[-6:])
    v30_prev = sum(vols5[-12:-6])
    v1h_now = sum(vols5[-12:])
    v1h_prev = sum(vols5[-24:-12]) if len(vols5) >= 24 else sum(vols5[-18:-12]) * 2

    if v5_prev < cfg.min_prev_quote_vol_5m or v5_now < cfg.min_now_quote_vol_5m:
        return None
    if v15_prev < cfg.min_prev_quote_vol_5m * 0.8:
        return None

    cap = float(cfg.max_vol_ratio)
    r5 = _ratio(v5_now, v5_prev, cap=cap)
    r10 = _ratio(v10_now, v10_prev, cap=cap)
    r15 = _ratio(v15_now, v15_prev, cap=cap)
    r30 = _ratio(v30_now, v30_prev, cap=cap)
    r1h = _ratio(v1h_now, v1h_prev, cap=cap)

    chg_5 = 0.0
    if closes5[-2] > 0:
        chg_5 = (closes5[-1] - closes5[-2]) / closes5[-2] * 10_000
    # ~15m change from 5m closes (3 bars) and/or 15m candle
    chg_15 = 0.0
    if len(closes5) >= 4 and closes5[-4] > 0:
        chg_15 = (closes5[-1] - closes5[-4]) / closes5[-4] * 10_000
    if len(closes15) >= 2 and closes15[-2] > 0:
        c15b = (closes15[-1] - closes15[-2]) / closes15[-2] * 10_000
        chg_15 = max(chg_15, c15b)

    # Safety: only trade green / early pumps — never chase dumps
    if getattr(cfg, "require_green", True):
        if max(chg_5, chg_15) <= 0:
            return None
        if price_change_pct_24h <= -25 and chg_15 < cfg.min_gain_bps:
            return None
    if cfg.prefer_price_up and chg_5 < -15 and chg_15 < 0:
        return None
    if cfg.prefer_price_up and price_change_pct_24h <= -20 and chg_15 < cfg.min_gain_bps * 0.5:
        return None

    if getattr(cfg, "strict_vol_gain", True):
        # Upgrade rule: vol ≥1.5× (30m or 1h) AND 15m gain ≥ floor (1% default)
        vol_ok = r30 >= cfg.min_vol_ratio_30m or r1h >= cfg.min_vol_ratio_1h
        gain_ok = chg_15 >= cfg.min_gain_bps
        if not (vol_ok and gain_ok):
            return None
    else:
        vol_ok = (
            r5 >= cfg.min_vol_ratio_5m
            or r15 >= cfg.min_vol_ratio_5m
            or r30 >= cfg.min_vol_ratio_30m
            or r1h >= cfg.min_vol_ratio_1h
        )
        if not vol_ok:
            return None
        gain_hard = chg_5 >= cfg.min_gain_bps or chg_15 >= cfg.min_gain_bps
        gain_soft = (
            chg_5 >= cfg.min_gain_bps * 0.5 or chg_15 >= cfg.min_gain_bps * 0.5
        ) and (r30 >= cfg.min_vol_ratio_30m or r1h >= cfg.min_vol_ratio_1h)
        if not (gain_hard or gain_soft):
            return None

    # Score: weight volume expansion + early gain (other-bot style)
    gain_n = max(0.0, min(3.0, max(chg_5, chg_15) / 100.0))
    vol_n = max(r5, r15, r30, r1h)
    score = (
        0.15 * r5
        + 0.10 * r10
        + 0.12 * r15
        + 0.22 * r30
        + 0.18 * r1h
        + 0.15 * (1.0 + gain_n)
        + 0.08 * min(3.0, vol_n)
    )
    if price_change_pct_24h > 0:
        score += min(0.25, price_change_pct_24h / 40.0)
    if score < cfg.min_hot_score:
        return None

    return HotPair(
        symbol=symbol_ccxt,
        binance=binance,
        score=float(score),
        vol_ratio_5m=float(r5),
        vol_ratio_10m=float(r10),
        vol_ratio_15m=float(r15),
        vol_ratio_30m=float(r30),
        vol_ratio_1h=float(r1h),
        change_5m_bps=float(chg_5),
        change_15m_bps=float(chg_15),
        quote_volume_24h=float(quote_volume_24h),
        price_change_pct_24h=float(price_change_pct_24h),
        last_price=float(last_price),
        spread_bps=float(spread_bps or 0.0),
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
    # Broad liquid universe first (volume), mild boost for green 24h — early
    # 15m pumps can appear on red-24h names; strict score still requires gain.
    rows.sort(
        key=lambda r: (
            float(r["quoteVolume"]),
            float(r["priceChangePercent"]),
        ),
        reverse=True,
    )
    return rows[: max(5, int(cfg.candidate_pool))]


def fetch_spread_bps(binance_symbol: str, *, timeout: float = 6.0) -> float | None:
    """L1 spread in bps; None if book missing."""
    last_err: Exception | None = None
    for tmpl in _BOOK_TICKER:
        url = tmpl.format(symbol=binance_symbol)
        try:
            data = _http_get_json(url, timeout=timeout)
            bid = float(data.get("bidPrice") or 0)
            ask = float(data.get("askPrice") or 0)
            if bid <= 0 or ask <= bid:
                return None
            mid = 0.5 * (bid + ask)
            return (ask - bid) / mid * 10_000
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    logger.debug("bookTicker %s failed: %s", binance_symbol, last_err)
    return None


def _scan_candidates(
    candidates: list[dict[str, Any]], cfg: HotScannerConfig
) -> list[HotPair]:
    hot: list[HotPair] = []
    spread_skips = {"n": 0}

    def _one(row: dict[str, Any]) -> HotPair | None:
        binance = str(row["symbol"])
        try:
            last = float(row["lastPrice"])
            # Skip coarse tick vs price (BANK-like)
            # Heuristic: prices <0.1 often 4dp → ~10–100bps; reject if last tiny with huge step
            if last < cfg.min_last_price:
                return None
            spread = fetch_spread_bps(binance)
            if spread is None:
                logger.debug("skip %s missing_book", binance)
                return None
            if spread > float(cfg.max_spread_bps):
                spread_skips["n"] += 1
                logger.debug(
                    "skip %s wide_spread=%.2fbps > max=%.2f",
                    binance,
                    spread,
                    float(cfg.max_spread_bps),
                )
                return None
            k5 = fetch_klines(binance, interval="5m", limit=26)
            k15 = fetch_klines(binance, interval="15m", limit=6)
            return score_pair_from_klines(
                symbol_ccxt=_ccxt_symbol(binance, cfg.quote_asset),
                binance=binance,
                k5=k5,
                k15=k15,
                quote_volume_24h=float(row["quoteVolume"]),
                price_change_pct_24h=float(row["priceChangePercent"]),
                last_price=last,
                cfg=cfg,
                spread_bps=float(spread),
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
    if spread_skips["n"]:
        logger.info(
            "hot spread filter skipped=%d (max=%.2fbps / %.4f%%)",
            spread_skips["n"],
            float(cfg.max_spread_bps),
            float(cfg.max_spread_bps) / 100.0,
        )
    hot.sort(key=lambda p: p.score, reverse=True)
    return hot


def scan_hot_pairs(cfg: HotScannerConfig) -> list[HotPair]:
    """Strict auto-find: vol≥1.5× (30m/1h) + 15m gain≥floor, spread cap."""
    tickers = fetch_all_usdt_tickers()
    trading = fetch_trading_usdt_symbols()
    # Count full USDT TRADING universe before liquidity cut
    usdt_trading = sum(
        1
        for t in tickers
        if _is_tradable_usdt(str(t.get("symbol") or ""), cfg)
        and str(t.get("symbol") or "").upper() in trading
    )
    candidates = [
        r for r in _prefilter_tickers(tickers, cfg) if str(r["symbol"]).upper() in trading
    ]
    # Do NOT drop red-24h names here — 15m pump detection needs them.
    # Optional soft prefer: put green first inside the already volume-sorted pool.
    candidates.sort(
        key=lambda r: (
            float(r["priceChangePercent"]) > 0,
            float(r["quoteVolume"]),
        ),
        reverse=True,
    )
    if not candidates:
        logger.info(
            "hot scan empty universe usdt_trading=%d tickers=%d",
            usdt_trading,
            len(tickers),
        )
        return []

    found = _scan_candidates(candidates, cfg)
    logger.info(
        "hot scan strict screened_usdt=%d deep_pool=%d found=%d need=%d "
        "max_spread=%.2fbps(%.2f%%) top=%s",
        usdt_trading,
        len(candidates),
        len(found),
        int(cfg.max_active_pairs),
        float(cfg.max_spread_bps),
        float(cfg.max_spread_bps) / 100.0,
        ",".join(
            f"{p.symbol}(s{p.spread_bps:.1f}/g{p.change_15m_bps:.0f})"
            for p in found[:6]
        )
        or "-",
    )
    return found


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
        state.last_reason = f"stay_{current_symbol}_score_{best.score:.2f}"
        return None, state.last_reason

    if not flat:
        state.last_reason = f"hold_inventory_want_{best.symbol}"
        return None, state.last_reason

    if ts - state.last_switch_ts < cfg.switch_cooloff_sec:
        state.last_reason = "switch_cooloff"
        return None, state.last_reason

    # min hold on current symbol (multi-pair mode uses slots, not this)
    if state.last_switch_ts > 0 and ts - state.last_switch_ts < cfg.min_hold_before_switch_sec:
        state.last_reason = "min_hold_symbol"
        return None, state.last_reason

    reason = (
        f"switch_{current_symbol}_to_{best.symbol}_score_{best.score:.2f}"
        f"_r30_{best.vol_ratio_30m:.2f}_g15_{best.change_15m_bps:.0f}"
    )
    state.last_reason = reason
    return best.symbol, reason


def current_is_hot(state: HotScannerState, symbol: str, *, top_n: int = 5) -> bool:
    tops = {p.symbol for p in (state.top or [])[: max(1, top_n)]}
    return symbol in tops


def pick_multi_hot(
    state: HotScannerState,
    cfg: HotScannerConfig,
    *,
    force_scan: bool = False,
    now: float | None = None,
) -> list[HotPair]:
    """Refresh scan and return top-N hot pairs for concurrent grids."""
    if not cfg.enabled:
        return []
    ts = time.time() if now is None else now
    need = force_scan or (ts - state.last_scan_ts >= cfg.flat_scan_interval_sec) or not state.top
    if need:
        try:
            state.top = scan_hot_pairs(cfg)
            state.last_scan_ts = ts
            state.scans += 1
            state.last_error = ""
        except Exception as exc:  # noqa: BLE001
            state.last_error = str(exc)
            state.last_reason = f"scan_error:{exc}"
            logger.warning("hot scan failed: %s", exc)
            return list(state.top or [])[: max(1, int(cfg.max_active_pairs))]
    n = max(1, int(cfg.max_active_pairs))
    state.last_reason = f"multi_top_{n}_" + ",".join(p.symbol for p in (state.top or [])[:n])
    return list(state.top or [])[:n]


def hot_status(state: HotScannerState, cfg: HotScannerConfig) -> dict[str, Any]:
    return {
        "enabled": bool(cfg.enabled),
        "current_symbol": state.current_symbol,
        "last_reason": state.last_reason,
        "last_error": state.last_error or None,
        "last_scan_ts": state.last_scan_ts,
        "last_switch_ts": state.last_switch_ts,
        "scans": state.scans,
        "max_active_pairs": int(cfg.max_active_pairs),
        "min_gain_bps": float(cfg.min_gain_bps),
        "min_vol_ratio_30m": float(cfg.min_vol_ratio_30m),
        "max_spread_bps": float(cfg.max_spread_bps),
        "max_spread_pct": round(float(cfg.max_spread_bps) / 100.0, 4),
        "candidate_pool": int(cfg.candidate_pool),
        "min_quote_volume_24h": float(cfg.min_quote_volume_24h),
        "top": [
            {
                "symbol": p.symbol,
                "score": round(p.score, 3),
                "vol_ratio_5m": round(p.vol_ratio_5m, 3),
                "vol_ratio_10m": round(p.vol_ratio_10m, 3),
                "vol_ratio_15m": round(p.vol_ratio_15m, 3),
                "vol_ratio_30m": round(p.vol_ratio_30m, 3),
                "vol_ratio_1h": round(p.vol_ratio_1h, 3),
                "change_5m_bps": round(p.change_5m_bps, 1),
                "change_15m_bps": round(p.change_15m_bps, 1),
                "quote_volume_24h": round(p.quote_volume_24h, 0),
                "price_change_pct_24h": round(p.price_change_pct_24h, 2),
                "last_price": p.last_price,
                "spread_bps": round(float(getattr(p, "spread_bps", 0.0) or 0.0), 2),
            }
            for p in (state.top or [])[:8]
        ],
        "note": (
            "All USDT spot screened via 24h ticker; top liquid pool deep-scanned. "
            "Strict: vol≥1.5× (30m/1h) AND 15m gain≥floor; skip spread>max / coarse tick. "
            "Max 2 concurrent ~$25 grids."
        ),
    }
