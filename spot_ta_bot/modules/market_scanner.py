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


@dataclass
class ScannerFilters:
    min_quote_volume_24h: float = 0.0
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
    interval: str = "5m"
    kline_limit: int = 120
    updated_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "watchlist": list(self.watchlist),
            "filters": self.filters.as_dict(),
            "interval": self.interval,
            "kline_limit": self.kline_limit,
            "updated_at": self.updated_at,
            "default_watchlist": list(DEFAULT_WATCHLIST),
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


def load_config() -> ScannerConfig:
    cfg_path, _ = _paths()
    if not cfg_path.is_file():
        return ScannerConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        fraw = raw.get("filters") or {}
        filters = ScannerFilters(
            min_quote_volume_24h=float(fraw.get("min_quote_volume_24h") or 0),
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
        return ScannerConfig(
            watchlist=wl or list(DEFAULT_WATCHLIST),
            filters=filters,
            interval=str(raw.get("interval") or "5m"),
            kline_limit=int(raw.get("kline_limit") or 120),
            updated_at=raw.get("updated_at"),
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return ScannerConfig()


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
    if not ctrl.paper_trading_enabled:
        return "paper_disabled"
    return "active"


def scan_markets(client: BinancePublicClient | None = None) -> dict[str, Any]:
    """Scan watchlist using live exchangeInfo — never assume tradable."""
    cfg = load_config()
    client = client or BinancePublicClient()
    exchange = client.fetch_exchange_info(cfg.watchlist)
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for sym in cfg.watchlist:
        info = exchange.get(sym) or {}
        try:
            ticker = client.fetch_ticker(sym)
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
            # simple signal score 0-100 from confirmations-ish heuristics
            score = 50.0
            if rsi is not None:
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
            score = max(0.0, min(100.0, score))
            # volatility from recent closes
            closes = [c["close"] for c in candles[-20:]] if candles else []
            if len(closes) >= 2:
                rets = [(closes[i] / closes[i - 1] - 1.0) * 100.0 for i in range(1, len(closes))]
                mean = sum(rets) / len(rets)
                volat = (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5
            else:
                volat = 0.0
            bid = float(ticker.get("bid") or book.get("best_bid") or 0)
            ask = float(ticker.get("ask") or book.get("best_ask") or 0)
            mid = float(book.get("mid") or 0) or ((bid + ask) / 2 if bid and ask else float(ticker.get("last") or 0))
            spread_pct = ((ask - bid) / mid * 100.0) if mid > 0 and bid and ask else float(book.get("spread_bps") or 0) / 100.0
            depth = float(book.get("depth_quote") or 0)
            quote_vol = float(ticker.get("quote_volume") or 0)
            # base volume from last candle sum approx via ticker — use candle volumes
            base_vol = sum(float(c.get("volume") or 0) for c in candles[-288:]) if candles else 0.0
            # if 24h from ticker only has quote, keep trading_volume as base from klines window
            market_status = info.get("status") or "UNKNOWN"
            tradable = bool(info.get("tradable")) if info else False
            if not info:
                # symbol missing from exchangeInfo => not tradable
                tradable = False
                market_status = "NOT_FOUND"
            row = {
                "symbol": display_symbol(sym),
                "symbol_raw": sym,
                "current_price": float(ticker.get("last") or mid or 0),
                "change_24h_pct": float(ticker.get("price_change_pct") or 0),
                "quote_volume_24h": quote_vol,
                "trading_volume_24h": base_vol,
                "bid_price": bid,
                "ask_price": ask,
                "spread_pct": round(spread_pct, 6),
                "spread_bps": float(book.get("spread_bps") or spread_pct * 100),
                "market_trend": reg_trend,
                "rsi": None if rsi is None else round(float(rsi), 4),
                "ema_trend": ema_trend,
                "regression_trend": reg_trend,
                "signal_score": round(score, 2),
                "strategy_status": _strategy_status(),
                "atr": None if atr is None else round(float(atr), 8),
                "volatility_pct": round(volat, 6),
                "order_book_depth_quote": round(depth, 4),
                "liquidity_quote": round(depth, 4),  # top-of-book depth as liquidity proxy
                "market_status": market_status,
                "tradable": tradable,
                "exchange_filters": info.get("filters") or {},
                "passed_filters": True,
                "filter_fail_reasons": [],
            }
            ok, reasons = _passes_filters(row, cfg.filters)
            row["passed_filters"] = ok
            row["filter_fail_reasons"] = reasons
            rows.append(row)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{sym}:{exc}")
            rows.append(
                {
                    "symbol": display_symbol(sym),
                    "symbol_raw": sym,
                    "error": str(exc)[:200],
                    "tradable": bool(info.get("tradable")) if info else False,
                    "market_status": info.get("status") or "ERROR",
                    "passed_filters": False,
                    "filter_fail_reasons": ["scan_error"],
                    "strategy_status": _strategy_status(),
                }
            )

    payload = {
        "ok": len(errors) < len(cfg.watchlist),
        "section": "3.4_market_scanner",
        "scanned_at": time.time(),
        "watchlist": list(cfg.watchlist),
        "filters": cfg.filters.as_dict(),
        "rows": rows,
        "tradable_count": sum(1 for r in rows if r.get("tradable")),
        "passed_filter_count": sum(1 for r in rows if r.get("passed_filters")),
        "errors": errors,
        "api_monitor": client.monitor.as_dict(),
        "note": "tradability sourced from live Binance exchangeInfo — never assumed",
    }
    save_results(payload)
    return payload
