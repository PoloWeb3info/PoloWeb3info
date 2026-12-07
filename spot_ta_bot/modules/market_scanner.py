"""Automatic Market Scanner (Admin §3.4)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression
from spot_ta_bot.modules.strategy_controls import load_controls

DEFAULT_WATCHLIST = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]

# Skip stablecoin/fiat-wrapped USDT pairs — not useful trade targets for this bot.
EXCLUDED_UNIVERSE_BASES = {
    "USDC",
    "FDUSD",
    "TUSD",
    "USDP",
    "DAI",
    "USD1",
    "RLUSD",
    "USDE",
    "EUR",
    "EURI",
    "AEUR",
    "GBP",
    "TRY",
    "BRL",
    "U",
    "USD",
    "RWUSD",
    "BFUSD",
    "XUSD",
}


@dataclass
class ScannerFilters:
    # Default ≥ $1M USDT 24h quote volume — no illiquid coin routing.
    min_quote_volume_24h: float = 1_000_000.0
    min_price_change_pct: float | None = None  # absolute filter optional
    max_price_change_pct: float | None = None
    min_trading_volume: float = 0.0
    max_spread_pct: float = 1.0  # percent
    min_volatility_pct: float = 0.0
    max_volatility_pct: float | None = None
    min_atr: float = 0.0
    min_order_book_depth_quote: float = 0.0
    min_liquidity_quote: float = 0.0
    require_tradable: bool = True
    require_market_status_trading: bool = True

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScannerConfig:
    watchlist: list[str] = field(default_factory=lambda: list(DEFAULT_WATCHLIST))
    filters: ScannerFilters = field(default_factory=ScannerFilters)
    interval: str = "15m"
    kline_limit: int = 120
    # Multi-pair universe: 0 = all Binance spot USDT pairs (excl. stables / leveraged).
    # Volume Breakout Top 100 path defaults to 100 (quote-volume ranked).
    universe_sync_enabled: bool = True
    max_universe_pairs: int = 100
    min_universe_quote_volume: float = 1_000_000.0  # Top-N cut only among ≥$1M quote vol
    pin_default_watchlist: bool = True
    multi_pair_enabled: bool = True
    # Pre-pipeline route floor (full trade still needs score ≥80 / strong 85+ on VBR path).
    min_scanner_score_for_route: float = 80.0
    # Full-universe lightweight scan; deep kline/indicator only for top N.
    deep_scan_top_n: int = 40
    # Soft entry flag vs scan visibility (real pumps often 12–25% before retest).
    max_entry_change_24h_pct: float = 12.0
    max_scan_change_24h_pct: float = 28.0
    # Ranking mode: classic | volume_breakout_top100
    ranking_mode: str = "volume_breakout_top100"
    updated_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "watchlist": list(self.watchlist),
            "filters": self.filters.as_dict(),
            "interval": self.interval,
            "kline_limit": self.kline_limit,
            "universe_sync_enabled": self.universe_sync_enabled,
            "max_universe_pairs": self.max_universe_pairs,
            "min_universe_quote_volume": self.min_universe_quote_volume,
            "pin_default_watchlist": self.pin_default_watchlist,
            "multi_pair_enabled": self.multi_pair_enabled,
            "min_scanner_score_for_route": self.min_scanner_score_for_route,
            "deep_scan_top_n": self.deep_scan_top_n,
            "max_entry_change_24h_pct": self.max_entry_change_24h_pct,
            "max_scan_change_24h_pct": self.max_scan_change_24h_pct,
            "ranking_mode": self.ranking_mode,
            "updated_at": self.updated_at,
            "default_watchlist": list(DEFAULT_WATCHLIST),
            "note": "max_universe_pairs=0 means all USDT pairs; default 100 = Top 100 by quote volume",
        }


def _paths() -> tuple[Path, Path]:
    raw = os.getenv("MARKET_SCANNER_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    base = Path(raw).resolve().parent
    return base / "market_scanner_config.json", base / "market_scanner_results.json"


def normalize_symbol(symbol: str) -> str:
    return symbol.replace("/", "").replace("-", "").replace(" ", "").upper()


def display_symbol(symbol: str) -> str:
    s = normalize_symbol(symbol)
    if s.endswith("USDT") and len(s) > 4:
        return f"{s[:-4]}/USDT"
    return s


def _env_min_quote_volume(default: float = 1_000_000.0) -> float:
    raw = os.getenv("VBR_MIN_QUOTE_VOLUME_24H") or os.getenv("MIN_QUOTE_VOLUME_24H")
    if raw is None or raw == "":
        return float(default)
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return float(default)


def load_config() -> ScannerConfig:
    cfg_path, _ = _paths()
    floor = _env_min_quote_volume(1_000_000.0)
    if not cfg_path.is_file():
        cfg = ScannerConfig()
        cfg.filters.min_quote_volume_24h = floor
        cfg.min_universe_quote_volume = floor
        return cfg
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        fraw = raw.get("filters") or {}
        # Prefer env / $1M floor over stale 0 in persisted JSON.
        stored_qv = fraw.get("min_quote_volume_24h")
        min_qv = float(stored_qv) if stored_qv not in (None, "") else floor
        if os.getenv("VBR_MIN_QUOTE_VOLUME_24H") or os.getenv("MIN_QUOTE_VOLUME_24H"):
            min_qv = floor
        elif min_qv <= 0:
            min_qv = floor
        filters = ScannerFilters(
            min_quote_volume_24h=min_qv,
            min_price_change_pct=fraw.get("min_price_change_pct"),
            max_price_change_pct=fraw.get("max_price_change_pct"),
            min_trading_volume=float(fraw.get("min_trading_volume") or 0),
            max_spread_pct=float(fraw.get("max_spread_pct") if fraw.get("max_spread_pct") is not None else 1.0),
            min_volatility_pct=float(fraw.get("min_volatility_pct") or 0),
            max_volatility_pct=fraw.get("max_volatility_pct"),
            min_atr=float(fraw.get("min_atr") or 0),
            min_order_book_depth_quote=float(fraw.get("min_order_book_depth_quote") or 0),
            min_liquidity_quote=float(fraw.get("min_liquidity_quote") or 0),
            require_tradable=bool(fraw.get("require_tradable", True)),
            require_market_status_trading=bool(fraw.get("require_market_status_trading", True)),
        )
        wl = [normalize_symbol(s) for s in (raw.get("watchlist") or DEFAULT_WATCHLIST)]
        stored_uni = raw.get("min_universe_quote_volume")
        uni_qv = float(stored_uni) if stored_uni not in (None, "") else floor
        if os.getenv("VBR_MIN_QUOTE_VOLUME_24H") or os.getenv("MIN_QUOTE_VOLUME_24H"):
            uni_qv = floor
        elif uni_qv <= 0:
            uni_qv = floor
        cfg = ScannerConfig(
            watchlist=wl or list(DEFAULT_WATCHLIST),
            filters=filters,
            interval=str(raw.get("interval") or os.getenv("KLINE_INTERVAL") or "15m"),
            kline_limit=int(raw.get("kline_limit") or 120),
            universe_sync_enabled=bool(raw.get("universe_sync_enabled", True)),
            max_universe_pairs=int(
                raw.get("max_universe_pairs") if raw.get("max_universe_pairs") is not None else 100
            ),
            min_universe_quote_volume=uni_qv,
            pin_default_watchlist=bool(raw.get("pin_default_watchlist", True)),
            multi_pair_enabled=bool(raw.get("multi_pair_enabled", True)),
            min_scanner_score_for_route=float(
                raw.get("min_scanner_score_for_route")
                if raw.get("min_scanner_score_for_route") is not None
                else 80.0
            ),
            deep_scan_top_n=int(raw.get("deep_scan_top_n") or 40),
            max_entry_change_24h_pct=float(
                raw.get("max_entry_change_24h_pct")
                if raw.get("max_entry_change_24h_pct") is not None
                else 12.0
            ),
            max_scan_change_24h_pct=float(
                raw.get("max_scan_change_24h_pct")
                if raw.get("max_scan_change_24h_pct") is not None
                else 28.0
            ),
            ranking_mode=str(raw.get("ranking_mode") or "volume_breakout_top100"),
            updated_at=raw.get("updated_at"),
        )
        # VBR path: never route below 80 even if old JSON had 65.
        if cfg.ranking_mode == "volume_breakout_top100":
            cfg.min_scanner_score_for_route = max(80.0, float(cfg.min_scanner_score_for_route or 0))
        return cfg
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        cfg = ScannerConfig()
        cfg.filters.min_quote_volume_24h = floor
        cfg.min_universe_quote_volume = floor
        return cfg


def update_universe_settings(updates: dict[str, Any]) -> ScannerConfig:
    cfg = load_config()
    if "universe_sync_enabled" in updates and updates["universe_sync_enabled"] is not None:
        cfg.universe_sync_enabled = bool(updates["universe_sync_enabled"])
    if "max_universe_pairs" in updates and updates["max_universe_pairs"] is not None:
        # 0 = unlimited (all pairs); otherwise soft cap for optional trimming
        cfg.max_universe_pairs = max(0, min(5000, int(updates["max_universe_pairs"])))
    if "min_universe_quote_volume" in updates and updates["min_universe_quote_volume"] is not None:
        cfg.min_universe_quote_volume = max(0.0, float(updates["min_universe_quote_volume"]))
    if "pin_default_watchlist" in updates and updates["pin_default_watchlist"] is not None:
        cfg.pin_default_watchlist = bool(updates["pin_default_watchlist"])
    if "multi_pair_enabled" in updates and updates["multi_pair_enabled"] is not None:
        cfg.multi_pair_enabled = bool(updates["multi_pair_enabled"])
    if "min_scanner_score_for_route" in updates and updates["min_scanner_score_for_route"] is not None:
        cfg.min_scanner_score_for_route = max(0.0, min(100.0, float(updates["min_scanner_score_for_route"])))
    if "deep_scan_top_n" in updates and updates["deep_scan_top_n"] is not None:
        cfg.deep_scan_top_n = max(5, min(100, int(updates["deep_scan_top_n"])))
    if "max_entry_change_24h_pct" in updates and updates["max_entry_change_24h_pct"] is not None:
        cfg.max_entry_change_24h_pct = max(3.0, min(50.0, float(updates["max_entry_change_24h_pct"])))
    if "max_scan_change_24h_pct" in updates and updates["max_scan_change_24h_pct"] is not None:
        cfg.max_scan_change_24h_pct = max(8.0, min(80.0, float(updates["max_scan_change_24h_pct"])))
    if "ranking_mode" in updates and updates["ranking_mode"] is not None:
        mode = str(updates["ranking_mode"]).strip().lower()
        cfg.ranking_mode = mode if mode in {"classic", "volume_breakout_top100"} else "volume_breakout_top100"
    # VBR path: never persist a route floor below 80.
    if cfg.ranking_mode == "volume_breakout_top100":
        cfg.min_scanner_score_for_route = max(80.0, float(cfg.min_scanner_score_for_route or 0))
    save_config(cfg)
    return cfg


def _exclude_universe_symbol(sym: str) -> bool:
    s = normalize_symbol(sym)
    if not s.endswith("USDT"):
        return True
    base = s[:-4]
    if base in EXCLUDED_UNIVERSE_BASES:
        return True
    # Leveraged / inverse tokens
    if base.endswith(("UP", "DOWN", "BULL", "BEAR")) and len(base) > 3:
        return True
    return False


def _ticker_route_score(*, change_pct: float, quote_volume: float, max_quote_volume: float) -> float:
    """Lightweight 0–100 score from 24h ticker (rank ALL pairs).

    Prefer early–mid pumps with liquidity; only crush absolute blow-offs (≥22%).
    Mild +1…+8 grinders are OK but not preferred over +8…+18 volume leaders.
    """
    chg = float(change_pct)
    if chg >= 28.0:
        chg_term = -18.0
    elif chg >= 22.0:
        chg_term = -8.0
    elif chg >= 12.0:
        chg_term = 6.0  # real pump zone — keep visible for deep scan
    elif chg >= 3.0:
        chg_term = min(10.0, chg)
    elif chg >= 0.0:
        chg_term = chg * 0.8
    elif chg > -3.0:
        chg_term = chg * 0.4
    else:
        chg_term = max(-15.0, chg * 0.6)
    vol_bonus = 0.0
    if max_quote_volume > 0:
        vol_bonus = 16.0 * (float(quote_volume) / float(max_quote_volume)) ** 0.5
    score = 50.0 + chg_term + vol_bonus
    return max(0.0, min(100.0, score))


def sync_liquid_universe(client: BinancePublicClient | None = None) -> dict[str, Any]:
    """Sync watchlist to Top-N USDT pairs by 24h quote volume (Spot or Futures)."""
    cfg = load_config()
    if not cfg.universe_sync_enabled:
        return {
            "ok": True,
            "skipped": True,
            "reason": "universe_sync_disabled",
            "watchlist": list(cfg.watchlist),
        }
    # Futures mode: Top-100 USDT-M perps only — never fall through to spot Top-100
    # (spot fallback caused buy signals on pairs later rejected as not_in_top100).
    try:
        from spot_ta_bot.modules.futures.config import market_type_is_futures
        from spot_ta_bot.modules.futures.universe import fetch_top100_usdtm_symbols

        if market_type_is_futures():
            try:
                rows = fetch_top100_usdtm_symbols()
                if rows:
                    cfg.watchlist = [str(r["symbol"]) for r in rows]
                    save_config(cfg)
                    return {
                        "ok": True,
                        "skipped": False,
                        "unlimited": False,
                        "mode": "futures_top100_usdtm",
                        "watchlist": list(cfg.watchlist),
                        "universe_size": len(cfg.watchlist),
                        "min_universe_quote_volume": cfg.min_universe_quote_volume,
                        "max_universe_pairs": cfg.max_universe_pairs,
                        "market_type": "futures",
                    }
                return {
                    "ok": False,
                    "skipped": True,
                    "reason": "futures_universe_empty",
                    "mode": "futures_top100_usdtm",
                    "watchlist": list(cfg.watchlist),
                    "universe_size": len(cfg.watchlist),
                    "market_type": "futures",
                    "note": "kept_previous_watchlist;refusing_spot_fallback",
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "skipped": True,
                    "reason": "futures_universe_fetch_failed",
                    "error": str(exc)[:300],
                    "mode": "futures_top100_usdtm",
                    "watchlist": list(cfg.watchlist),
                    "universe_size": len(cfg.watchlist),
                    "market_type": "futures",
                    "note": "kept_previous_watchlist;refusing_spot_fallback",
                }
    except Exception:  # noqa: BLE001
        pass

    from spot_ta_bot.market_data.adapter import build_market_client

    client = client or build_market_client()
    tickers = client.fetch_all_usdt_tickers_24h()
    # Prefer Top 100 path helper when ranking_mode is volume_breakout_top100.
    if str(cfg.ranking_mode or "") == "volume_breakout_top100" and int(cfg.max_universe_pairs) > 0:
        from spot_ta_bot.modules.volume_breakout_top100.universe import select_top100_usdt_universe

        selected = select_top100_usdt_universe(
            tickers,
            limit=int(cfg.max_universe_pairs),
            pin_defaults=bool(cfg.pin_default_watchlist),
            min_quote_volume=float(cfg.min_universe_quote_volume),
        )
        cfg.watchlist = list(selected.get("watchlist") or DEFAULT_WATCHLIST)
        save_config(cfg)
        return {
            "ok": True,
            "skipped": False,
            "unlimited": False,
            "mode": "top100_quote_volume",
            "watchlist": list(cfg.watchlist),
            "universe_size": len(cfg.watchlist),
            "min_universe_quote_volume": cfg.min_universe_quote_volume,
            "max_universe_pairs": cfg.max_universe_pairs,
            "deep_scan_top_n": cfg.deep_scan_top_n,
            "ranking_mode": cfg.ranking_mode,
            "source_tickers": len(tickers),
            "top_rows": list(selected.get("rows") or [])[:20],
        }

    # Classic path: still rank by quote volume before optional cap.
    ranked: list[tuple[float, str]] = []
    for t in tickers:
        qv = float(t.get("quote_volume") or 0)
        if qv < float(cfg.min_universe_quote_volume):
            continue
        sym = normalize_symbol(str(t.get("symbol") or ""))
        if _exclude_universe_symbol(sym):
            continue
        ranked.append((qv, sym))
    ranked.sort(key=lambda x: -x[0])
    liquid = [sym for _, sym in ranked]
    if int(cfg.max_universe_pairs) > 0:
        liquid = liquid[: int(cfg.max_universe_pairs)]
    if cfg.pin_default_watchlist:
        pinned = [normalize_symbol(s) for s in DEFAULT_WATCHLIST]
        merged: list[str] = []
        for s in pinned + liquid:
            if s not in merged:
                merged.append(s)
        if int(cfg.max_universe_pairs) > 0:
            keep_pins = pinned
            rest = [s for s in merged if s not in keep_pins]
            merged = keep_pins + rest[: max(0, int(cfg.max_universe_pairs) - len(keep_pins))]
        cfg.watchlist = merged
    else:
        cfg.watchlist = liquid or list(DEFAULT_WATCHLIST)
    save_config(cfg)
    return {
        "ok": True,
        "skipped": False,
        "unlimited": int(cfg.max_universe_pairs) <= 0,
        "mode": "classic_quote_volume_ranked",
        "watchlist": list(cfg.watchlist),
        "universe_size": len(cfg.watchlist),
        "min_universe_quote_volume": cfg.min_universe_quote_volume,
        "max_universe_pairs": cfg.max_universe_pairs,
        "deep_scan_top_n": cfg.deep_scan_top_n,
        "ranking_mode": cfg.ranking_mode,
        "source_tickers": len(tickers),
    }


def save_config(cfg: ScannerConfig) -> None:
    cfg_path, _ = _paths()
    cfg.updated_at = time.time()
    cfg.watchlist = [normalize_symbol(s) for s in cfg.watchlist]
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg.as_dict(), indent=2), encoding="utf-8")


def load_results() -> dict[str, Any]:
    _, res_path = _paths()
    if not res_path.is_file():
        return {"ok": True, "rows": [], "scanned_at": None}
    try:
        return json.loads(res_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {"ok": False, "rows": [], "scanned_at": None, "error": "results_unreadable"}


def save_results(payload: dict[str, Any]) -> None:
    _, res_path = _paths()
    res_path.parent.mkdir(parents=True, exist_ok=True)
    res_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def add_symbol(symbol: str) -> ScannerConfig:
    cfg = load_config()
    sym = normalize_symbol(symbol)
    if not sym.endswith("USDT"):
        raise ValueError("only_usdt_spot_pairs_supported")
    if sym not in cfg.watchlist:
        cfg.watchlist.append(sym)
    save_config(cfg)
    return cfg


def remove_symbol(symbol: str) -> ScannerConfig:
    cfg = load_config()
    sym = normalize_symbol(symbol)
    cfg.watchlist = [s for s in cfg.watchlist if s != sym]
    if not cfg.watchlist:
        cfg.watchlist = list(DEFAULT_WATCHLIST)
    save_config(cfg)
    return cfg


def update_filters(updates: dict[str, Any]) -> ScannerConfig:
    cfg = load_config()
    f = cfg.filters
    for key, val in updates.items():
        if hasattr(f, key):
            setattr(f, key, val)
    save_config(cfg)
    return cfg


def _passes_filters(row: dict[str, Any], filters: ScannerFilters) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if filters.require_tradable and not row.get("tradable"):
        reasons.append("not_tradable")
    if filters.require_market_status_trading and row.get("market_status") != "TRADING":
        reasons.append("market_not_trading")
    qv = float(row.get("quote_volume_24h") or 0)
    if qv < filters.min_quote_volume_24h:
        reasons.append("quote_volume")
    vol = float(row.get("trading_volume_24h") or 0)
    if vol < filters.min_trading_volume:
        reasons.append("trading_volume")
    chg = float(row.get("change_24h_pct") or 0)
    if filters.min_price_change_pct is not None and abs(chg) < float(filters.min_price_change_pct):
        reasons.append("price_change_min")
    if filters.max_price_change_pct is not None and abs(chg) > float(filters.max_price_change_pct):
        reasons.append("price_change_max")
    spread = float(row.get("spread_pct") or 0)
    if spread > filters.max_spread_pct:
        reasons.append("max_spread")
    volat = float(row.get("volatility_pct") or 0)
    if volat < filters.min_volatility_pct:
        reasons.append("volatility_min")
    if filters.max_volatility_pct is not None and volat > float(filters.max_volatility_pct):
        reasons.append("volatility_max")
    atr = float(row.get("atr") or 0)
    if atr < filters.min_atr:
        reasons.append("atr")
    depth = float(row.get("order_book_depth_quote") or 0)
    if depth < filters.min_order_book_depth_quote:
        reasons.append("order_book_depth")
    liq = float(row.get("liquidity_quote") or 0)
    if liq < filters.min_liquidity_quote:
        reasons.append("min_liquidity")
    return (len(reasons) == 0), reasons


def _strategy_status() -> str:
    ctrl = load_controls()
    if ctrl.kill_switch_active:
        return "kill_switch"
    if not ctrl.scanner_enabled:
        return "scanner_stopped"
    if ctrl.trading_paused:
        return "paused"
    if not ctrl.master_enabled:
        return "strategies_disabled"
    if not ctrl.signal_strategy_enabled:
        return "signals_disabled"
    if not ctrl.paper_trading_enabled and not ctrl.live_strategy_enabled:
        return "paper_and_live_disabled"
    return "active"


def _deep_enrich_row(
    *,
    client: BinancePublicClient,
    sym: str,
    row: dict[str, Any],
    cfg: ScannerConfig,
) -> dict[str, Any]:
    """Add order book + indicator/regression fields for a shortlist candidate."""
    book = client.fetch_order_book(sym, limit=20)
    candles = client.fetch_klines(sym, interval=cfg.interval, limit=cfg.kline_limit)
    ind = compute_indicators(candles, IndicatorConfig())
    reg = compute_regression(candles, RegressionConfig())
    vals = ind.get("values") or {}
    rsi = vals.get("rsi")
    ema_fast = vals.get("ema_fast")
    ema_slow = vals.get("ema_slow")
    atr = vals.get("atr")
    ema_trend = "neutral"
    if ema_fast is not None and ema_slow is not None:
        ema_trend = "bullish" if ema_fast > ema_slow else "bearish"
    reg_trend = reg.get("trend") or "unknown"
    vol_ratio = float(vals.get("volume_ratio") or 0)
    volume_breakout = bool(vals.get("volume_breakout"))
    score = 50.0
    # VBR: prefer momentum continuation RSI — oversold boost was anti-breakout.
    vbr_mode = str(getattr(cfg, "ranking_mode", "") or "") == "volume_breakout_top100"
    if rsi is not None:
        if vbr_mode:
            if 45 <= float(rsi) <= 68:
                score += 12
            elif float(rsi) < 35:
                score -= 6  # dump/oversold ≠ volume breakout entry
            elif float(rsi) > 78:
                score -= 10
        else:
            if rsi < 35:
                score += 15
            elif rsi > 65:
                score -= 15
    if ema_trend == "bullish":
        score += 10
    elif ema_trend == "bearish":
        score -= 10
    if reg_trend in {"up", "bullish"}:
        score += 10
    elif reg_trend in {"down", "bearish"}:
        score -= 10
    if volume_breakout or vol_ratio >= 1.5:
        score += min(18.0, 6.0 + vol_ratio * 4.0)
    elif vol_ratio >= 1.2:
        score += 4.0
    # Blend with lightweight ticker score; only crush absolute blow-offs.
    lite = float(row.get("signal_score") or 50)
    score = max(0.0, min(100.0, 0.65 * score + 0.35 * lite))
    try:
        chg24 = float(row.get("change_24h_pct") or 0)
    except (TypeError, ValueError):
        chg24 = 0.0
    if chg24 >= 28.0:
        score -= 20.0
    elif chg24 >= 22.0:
        score -= 8.0
    elif chg24 >= 12.0 and vol_ratio >= 1.5:
        score += 4.0  # structured early pump with volume
    elif chg24 >= 12.0:
        score -= 4.0
    score = max(0.0, min(100.0, score))
    closes = [c["close"] for c in candles[-20:]] if candles else []
    if len(closes) >= 2:
        rets = [(closes[i] / closes[i - 1] - 1.0) * 100.0 for i in range(1, len(closes))]
        mean = sum(rets) / len(rets)
        volat = (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5
    else:
        volat = 0.0
    bid = float(row.get("bid_price") or book.get("best_bid") or 0)
    ask = float(row.get("ask_price") or book.get("best_ask") or 0)
    mid = float(book.get("mid") or 0) or ((bid + ask) / 2 if bid and ask else float(row.get("current_price") or 0))
    spread_pct = ((ask - bid) / mid * 100.0) if mid > 0 and bid and ask else float(book.get("spread_bps") or 0) / 100.0
    depth = float(book.get("depth_quote") or 0)
    base_vol = sum(float(c.get("volume") or 0) for c in candles[-288:]) if candles else float(row.get("trading_volume_24h") or 0)
    row.update(
        {
            "bid_price": bid,
            "ask_price": ask,
            "spread_pct": round(spread_pct, 6),
            "spread_bps": float(book.get("spread_bps") or spread_pct * 100),
            "market_trend": reg_trend,
            "rsi": None if rsi is None else round(float(rsi), 4),
            "ema_trend": ema_trend,
            "regression_trend": reg_trend,
            "signal_score": round(score, 2),
            "atr": None if atr is None else round(float(atr), 8),
            "volatility_pct": round(volat, 6),
            "order_book_depth_quote": round(depth, 4),
            "liquidity_quote": round(depth, 4),
            "trading_volume_24h": base_vol,
            "volume_ratio": round(vol_ratio, 4) if vol_ratio else 0.0,
            "volume_breakout": volume_breakout,
            "indicators": {
                "values": {
                    "volume_ratio": vol_ratio,
                    "volume_breakout": volume_breakout,
                    "rsi": rsi,
                    "atr": atr,
                    "ema_trend": ema_trend,
                    "change_24h_pct": chg24,
                }
            },
            "scan_tier": "deep",
        }
    )
    return row


def scan_markets(
    client: BinancePublicClient | None = None,
    *,
    sync_universe: bool = False,
) -> dict[str, Any]:
    """Scan ALL watchlist pairs lightly (24h ticker), deep-scan top N for routing."""
    client = client or BinancePublicClient()
    universe_sync: dict[str, Any] = {"ok": True, "skipped": True}
    if sync_universe:
        try:
            universe_sync = sync_liquid_universe(client)
        except Exception as exc:  # noqa: BLE001
            universe_sync = {"ok": False, "skipped": False, "error": str(exc)[:240]}
    cfg = load_config()
    # One shot for the whole universe — required when scanning hundreds of pairs.
    all_tickers = client.fetch_all_usdt_tickers_24h()
    ticker_map = {normalize_symbol(str(t.get("symbol") or "")): t for t in all_tickers}
    max_qv = max((float(t.get("quote_volume") or 0) for t in all_tickers), default=1.0) or 1.0
    # Full exchangeInfo when universe is large (avoids huge symbols= query strings).
    if len(cfg.watchlist) > 40:
        exchange = client.fetch_exchange_info(None)
    else:
        exchange = client.fetch_exchange_info(cfg.watchlist)

    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    strategy_status = _strategy_status()
    for sym in cfg.watchlist:
        info = exchange.get(sym) or {}
        t = ticker_map.get(sym) or {}
        market_status = info.get("status") or ("TRADING" if t else "UNKNOWN")
        tradable = bool(info.get("tradable")) if info else bool(t)
        if info and not info.get("tradable"):
            tradable = False
        if not info and not t:
            tradable = False
            market_status = "NOT_FOUND"
        change = float(t.get("price_change_pct") or 0)
        qv = float(t.get("quote_volume") or 0)
        bid = float(t.get("bid") or 0)
        ask = float(t.get("ask") or 0)
        last = float(t.get("last") or 0)
        mid = ((bid + ask) / 2) if bid and ask else last
        spread_pct = ((ask - bid) / mid * 100.0) if mid > 0 and bid and ask else 0.0
        score = _ticker_route_score(change_pct=change, quote_volume=qv, max_quote_volume=max_qv)
        row = {
            "symbol": display_symbol(sym),
            "symbol_raw": sym,
            "current_price": last or mid,
            "change_24h_pct": change,
            "quote_volume_24h": qv,
            "trading_volume_24h": 0.0,
            "bid_price": bid,
            "ask_price": ask,
            "spread_pct": round(spread_pct, 6),
            "spread_bps": spread_pct * 100,
            "market_trend": "up" if change > 1 else ("down" if change < -1 else "sideways"),
            "rsi": None,
            "ema_trend": "bullish" if change > 0 else ("bearish" if change < 0 else "neutral"),
            "regression_trend": "unknown",
            "signal_score": round(score, 2),
            "strategy_status": strategy_status,
            "atr": None,
            "volatility_pct": abs(change),
            "order_book_depth_quote": 0.0,
            "liquidity_quote": qv,
            "market_status": market_status,
            "tradable": tradable,
            "exchange_filters": (info.get("filters") or {}) if info else {},
            "passed_filters": True,
            "filter_fail_reasons": [],
            "scan_tier": "lightweight",
        }
        # Lightweight filter pass: skip depth/ATR requirements that need deep data.
        lite_filters = ScannerFilters(
            min_quote_volume_24h=cfg.filters.min_quote_volume_24h,
            min_price_change_pct=cfg.filters.min_price_change_pct,
            max_price_change_pct=cfg.filters.max_price_change_pct,
            min_trading_volume=0.0,
            max_spread_pct=max(float(cfg.filters.max_spread_pct), 5.0),
            min_volatility_pct=0.0,
            max_volatility_pct=cfg.filters.max_volatility_pct,
            min_atr=0.0,
            min_order_book_depth_quote=0.0,
            min_liquidity_quote=0.0,
            require_tradable=cfg.filters.require_tradable,
            require_market_status_trading=cfg.filters.require_market_status_trading,
        )
        ok, reasons = _passes_filters(row, lite_filters)
        row["passed_filters"] = ok
        row["filter_fail_reasons"] = reasons
        rows.append(row)

    # Deep-scan top candidates (plus any pinned majors) for better route quality.
    deep_n = max(10, int(cfg.deep_scan_top_n or 40))
    scan_cap = float(getattr(cfg, "max_scan_change_24h_pct", 28.0) or 28.0)
    vbr_mode = str(cfg.ranking_mode or "") == "volume_breakout_top100"

    def _deep_priority(r: dict[str, Any]) -> tuple:
        chg = float(r.get("change_24h_pct") or 0)
        # Prefer early–mid pumps inside scan cap; liquidity second.
        pump_rank = 0 if 3.0 <= chg <= scan_cap else (1 if chg < 3.0 else 2)
        return (
            pump_rank,
            -float(r.get("signal_score") or 0),
            -float(r.get("quote_volume_24h") or 0),
        )

    eligible = [
        r
        for r in rows
        if r.get("passed_filters")
        and r.get("tradable")
        and float(r.get("change_24h_pct") or 0) <= scan_cap
    ]
    ranked = sorted(eligible, key=_deep_priority if vbr_mode else (
        lambda r: (-float(r.get("signal_score") or 0), -float(r.get("quote_volume_24h") or 0))
    ))
    deep_targets = []
    for sym in DEFAULT_WATCHLIST:
        if sym in {r["symbol_raw"] for r in rows}:
            deep_targets.append(sym)
    for r in ranked:
        if r["symbol_raw"] not in deep_targets:
            deep_targets.append(r["symbol_raw"])
        if len(deep_targets) >= deep_n:
            break
    by_raw = {r["symbol_raw"]: r for r in rows}
    deep_ok = 0
    for sym in deep_targets:
        row = by_raw.get(sym)
        if not row:
            continue
        try:
            _deep_enrich_row(client=client, sym=sym, row=row, cfg=cfg)
            ok, reasons = _passes_filters(row, cfg.filters)
            row["passed_filters"] = ok
            row["filter_fail_reasons"] = reasons
            deep_ok += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{sym}:{exc}")
            row["filter_fail_reasons"] = list(row.get("filter_fail_reasons") or []) + ["deep_scan_error"]
            row["deep_error"] = str(exc)[:200]

    # Second-pass: deep-scan extra volume leaders among non-deep rows (catch late ignitions).
    if vbr_mode:
        extra_n = min(12, max(0, deep_n // 3))
        already = {s for s in deep_targets}
        # Approximate surge via quote volume + 24h change (volume_ratio only after deep).
        surge_ranked = sorted(
            [
                r
                for r in eligible
                if r["symbol_raw"] not in already and str(r.get("scan_tier")) != "deep"
            ],
            key=lambda r: (
                -float(r.get("quote_volume_24h") or 0) * (1.0 + max(0.0, float(r.get("change_24h_pct") or 0) / 20.0)),
            ),
        )
        for r in surge_ranked[:extra_n]:
            sym = r["symbol_raw"]
            try:
                _deep_enrich_row(client=client, sym=sym, row=r, cfg=cfg)
                ok, reasons = _passes_filters(r, cfg.filters)
                r["passed_filters"] = ok
                r["filter_fail_reasons"] = reasons
                deep_ok += 1
                deep_targets.append(sym)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{sym}:{exc}")

    # Prefer volume surge / deep scores for ordering in UI / router.
    rows.sort(
        key=lambda r: (
            0 if r.get("scan_tier") == "deep" else 1,
            -float(r.get("volume_ratio") or 0),
            -float(r.get("signal_score") or 0),
            -float(r.get("quote_volume_24h") or 0),
        )
    )

    vbr_rank: list[dict[str, Any]] = []
    try:
        from spot_ta_bot.modules.volume_breakout_top100.ranking import rank_top100_candidates

        vbr_rank = rank_top100_candidates(rows, require_deep=False)[:40]
        for row in rows:
            readiness = next(
                (r.get("vbr_readiness_score") for r in vbr_rank if r.get("symbol_raw") == row.get("symbol_raw")),
                None,
            )
            if readiness is not None:
                row["vbr_readiness_score"] = readiness
                row["strong_signal"] = float(readiness) >= 85.0
    except Exception:  # noqa: BLE001
        vbr_rank = []

    payload = {
        "ok": True,
        "section": "3.4_market_scanner",
        "scanned_at": time.time(),
        "watchlist": list(cfg.watchlist),
        "filters": cfg.filters.as_dict(),
        "config": cfg.as_dict(),
        "universe_sync": universe_sync,
        "multi_pair_enabled": cfg.multi_pair_enabled,
        "scan_mode": "top100_lightweight_plus_deep_top"
        if int(cfg.max_universe_pairs or 0) > 0
        else "full_universe_lightweight_plus_deep_top",
        "ranking_mode": cfg.ranking_mode,
        "universe_size": len(cfg.watchlist),
        "lightweight_scanned": len(rows),
        "deep_scanned": deep_ok,
        "deep_scan_top_n": deep_n,
        "rows": rows,
        "vbr_ranked": vbr_rank,
        "tradable_count": sum(1 for r in rows if r.get("tradable")),
        "passed_filter_count": sum(1 for r in rows if r.get("passed_filters")),
        "errors": errors,
        "api_monitor": client.monitor.as_dict(),
        "note": (
            "Top-N USDT pairs (default 100) via 24h quote-volume rank; "
            "deep-scan top candidates; Volume Breakout readiness ranking attached"
        ),
    }
    save_results(payload)
    return payload
