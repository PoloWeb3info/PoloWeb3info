"""Environment settings — paper defaults; live requires Phase 8 yes."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name) or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    admin_username: str
    admin_password: str
    admin_password_hash: str
    session_secret: str
    session_ttl_sec: int
    login_max_attempts: int
    login_window_sec: int
    login_lockout_sec: int
    dashboard_host: str
    dashboard_port: int
    trading_enabled: bool
    paper_mode: bool
    max_daily_loss_pct: float
    risk_per_trade_pct: float
    position_leverage: float
    initial_capital_usdt: float
    futures_rest: str
    coinglass_api_key: str
    binance_api_key: str
    binance_api_secret: str
    secrets_master_key: str
    require_https: bool
    https_allow_private: bool
    admin_ip_whitelist: str
    trust_proxy_headers: bool
    controlled_live_test_allowed: bool
    user_live_yes: bool
    live_orders_enabled: bool
    auto_trade: bool
    scan_universe_size: int
    watchlist_size: int
    min_confirmations: int
    min_quote_volume_usdt: float
    primary_timeframe: str
    scan_interval_sec: int
    futures_intel_interval_sec: int
    position_mark_interval_sec: int
    database_url: str
    redis_url: str
    data_dir: Path
    db_namespace: str
    app_root: Path

    @property
    def live_armed(self) -> bool:
        return (
            self.trading_enabled
            and not self.paper_mode
            and bool(self.binance_api_key)
            and bool(self.binance_api_secret)
        )


def load_settings() -> Settings:
    root = Path(os.getenv("AI_FUTURES_PRO_ROOT") or Path.cwd())
    namespace = (os.getenv("AI_FUTURES_PRO_DB_NAMESPACE") or "ai_futures_pro").strip()
    # Isolated data plane — never share paths with legacy /opt/futures-ai-bot
    data = Path(
        os.getenv("AI_FUTURES_PRO_DATA") or (root / "data" / namespace)
    )
    data.mkdir(parents=True, exist_ok=True)
    marker = data / ".namespace"
    if not marker.exists():
        marker.write_text(f"{namespace}\n", encoding="utf-8")
    return Settings(
        admin_username=(os.getenv("BOT_ADMIN_USERNAME") or "admin").strip(),
        # Bootstrap plaintext only — prefer BOT_ADMIN_PASSWORD_HASH / admin_auth.json
        admin_password=(os.getenv("BOT_ADMIN_PASSWORD") or "changeme").strip(),
        admin_password_hash=(os.getenv("BOT_ADMIN_PASSWORD_HASH") or "").strip(),
        session_secret=(os.getenv("BOT_SESSION_SECRET") or "dev-session-secret").strip(),
        # Step 8.1 — session expiration (default 3 days, sliding)
        session_ttl_sec=max(300, _int("BOT_SESSION_TTL_SEC", 259200)),
        login_max_attempts=max(3, min(20, _int("BOT_LOGIN_MAX_ATTEMPTS", 5))),
        login_window_sec=max(60, _int("BOT_LOGIN_WINDOW_SEC", 900)),
        login_lockout_sec=max(60, _int("BOT_LOGIN_LOCKOUT_SEC", 900)),
        dashboard_host=(os.getenv("DASHBOARD_HOST") or "0.0.0.0").strip(),
        dashboard_port=_int("DASHBOARD_PORT", 8080),
        trading_enabled=_bool("BOT_TRADING_ENABLED", False),
        paper_mode=_bool("BOT_PAPER_MODE", True),
        max_daily_loss_pct=_float("BOT_MAX_DAILY_LOSS_PCT", 2.0),
        # Step 6.1 — paper default 0.5% risk per trade
        risk_per_trade_pct=max(0.05, min(2.0, _float("BOT_RISK_PER_TRADE_PCT", 0.5))),
        # Step 8.5 — conservative $300 profile default leverage 3x
        position_leverage=max(1.0, min(20.0, _float("BOT_POSITION_LEVERAGE", 3.0))),
        initial_capital_usdt=_float("BOT_INITIAL_CAPITAL_USDT", 300.0),
        futures_rest=(os.getenv("BINANCE_FUTURES_REST") or "https://fapi.binance.com").rstrip(
            "/"
        ),
        coinglass_api_key=(os.getenv("COINGLASS_API_KEY") or "").strip(),
        binance_api_key=(os.getenv("BINANCE_API_KEY") or "").strip(),
        binance_api_secret=(os.getenv("BINANCE_API_SECRET") or "").strip(),
        # Step 8.2 — secrets master (Fernet); falls back to session secret
        secrets_master_key=(
            os.getenv("BOT_SECRETS_KEY") or os.getenv("BOT_SESSION_SECRET") or "dev-session-secret"
        ).strip(),
        # HTTPS mandatory in policy; enforce when BOT_REQUIRE_HTTPS=true
        # (paper droplet may stay HTTP on private IP with allow_private)
        require_https=_bool("BOT_REQUIRE_HTTPS", False),
        https_allow_private=_bool("BOT_HTTPS_ALLOW_PRIVATE", True),
        admin_ip_whitelist=(os.getenv("BOT_ADMIN_IP_WHITELIST") or "").strip(),
        trust_proxy_headers=_bool("BOT_TRUST_PROXY_HEADERS", True),
        # Step 8.4 — controlled live test still requires user yes + live_armed
        controlled_live_test_allowed=_bool("BOT_CONTROLLED_LIVE_TEST_ALLOWED", False),
        # Explicit user yes for live (chat / env). Required with keys to arm.
        user_live_yes=_bool("BOT_USER_LIVE_YES", False),
        # When true + live_armed, ExecutionEngine may send Binance orders
        live_orders_enabled=_bool("BOT_LIVE_ORDERS", False),
        # Auto place when scan finds should_trade candidates (live or paper)
        auto_trade=_bool("BOT_AUTO_TRADE", False),
        # Ranking pool — keep headroom above watchlist for crypto filters
        scan_universe_size=max(20, min(300, _int("SCAN_UNIVERSE_SIZE", 150))),
        # Top-N by 24h quote volume (user requested top 100)
        watchlist_size=max(5, min(100, _int("WATCHLIST_SIZE", 100))),
        min_confirmations=max(2, _int("MIN_CONFIRMATIONS", 3)),
        min_quote_volume_usdt=_float("MIN_QUOTE_VOLUME_USDT", 1_000_000.0),
        primary_timeframe=(os.getenv("PRIMARY_TIMEFRAME") or "15m").strip(),
        # Resource-aware defaults for ~2GB droplet — not every tick
        scan_interval_sec=max(30, _int("SCAN_INTERVAL_SEC", 90)),
        futures_intel_interval_sec=max(30, _int("FUTURES_INTEL_INTERVAL_SEC", 120)),
        position_mark_interval_sec=max(5, _int("POSITION_MARK_INTERVAL_SEC", 15)),
        database_url=(os.getenv("DATABASE_URL") or "").strip(),
        redis_url=(os.getenv("REDIS_URL") or "").strip(),
        data_dir=data,
        db_namespace=namespace,
        app_root=root,
    )
