-- PRD §18 — Database Structure (PostgreSQL)
-- Rules:
--   * All financial amounts use NUMERIC (decimal precision)
--   * All timestamps are TIMESTAMPTZ (UTC internally)
--   * Indicator rows store source candle timestamp + calculation version
--   * Exchange execution records (trade_orders / trade_fills) are append-only;
--     never overwrite actual fill qty/price/fee/commission once recorded.
-- Official Spot product — no futures tables.

-- ---------------------------------------------------------------------------
-- 1. users
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id              BIGSERIAL PRIMARY KEY,
    username        TEXT NOT NULL UNIQUE,
    display_name    TEXT,
    email           TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    password_hash   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- ---------------------------------------------------------------------------
-- 2. admin_roles
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_roles (
    id              BIGSERIAL PRIMARY KEY,
    role_key        TEXT NOT NULL UNIQUE,
    title           TEXT NOT NULL,
    description     TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- ---------------------------------------------------------------------------
-- 3. admin_permissions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_permissions (
    id              BIGSERIAL PRIMARY KEY,
    role_id         BIGINT NOT NULL REFERENCES admin_roles(id) ON DELETE CASCADE,
    permission_key  TEXT NOT NULL,
    allowed         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    UNIQUE (role_id, permission_key)
);

CREATE TABLE IF NOT EXISTS user_admin_roles (
    user_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id         BIGINT NOT NULL REFERENCES admin_roles(id) ON DELETE CASCADE,
    assigned_at     TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    PRIMARY KEY (user_id, role_id)
);

-- ---------------------------------------------------------------------------
-- 4. bot_settings
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bot_settings (
    id              BIGSERIAL PRIMARY KEY,
    setting_key     TEXT NOT NULL UNIQUE,
    setting_value   JSONB NOT NULL DEFAULT '{}'::jsonb,
    value_type      TEXT NOT NULL DEFAULT 'json',
    description     TEXT,
    updated_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- ---------------------------------------------------------------------------
-- 5. exchange_connections
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS exchange_connections (
    id              BIGSERIAL PRIMARY KEY,
    exchange        TEXT NOT NULL DEFAULT 'binance',
    market_type     TEXT NOT NULL DEFAULT 'spot',
    api_name        TEXT,
    api_key_hint    TEXT,
    connection_status TEXT NOT NULL DEFAULT 'disconnected',
    permission_status TEXT,
    ip_restriction_status TEXT,
    live_trading_allowed BOOLEAN NOT NULL DEFAULT FALSE,
    withdraw_forbidden BOOLEAN NOT NULL DEFAULT TRUE,
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb,
    connected_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    CHECK (market_type = 'spot'),
    CHECK (withdraw_forbidden = TRUE)
);

-- ---------------------------------------------------------------------------
-- 6. market_symbols
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS market_symbols (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL UNIQUE,
    base_asset      TEXT NOT NULL,
    quote_asset     TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'TRADING',
    is_spot_trading_allowed BOOLEAN NOT NULL DEFAULT TRUE,
    tick_size       NUMERIC(36, 18),
    step_size       NUMERIC(36, 18),
    min_qty         NUMERIC(36, 18),
    min_notional    NUMERIC(36, 18),
    filters         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_market_symbols_quote ON market_symbols (quote_asset, status);

-- ---------------------------------------------------------------------------
-- 7. market_candles
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS market_candles (
    id              BIGSERIAL PRIMARY KEY,
    symbol_id       BIGINT REFERENCES market_symbols(id) ON DELETE SET NULL,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    open_time       TIMESTAMPTZ NOT NULL,          -- source candle timestamp (UTC)
    open_time_ms    BIGINT NOT NULL,
    open            NUMERIC(36, 18) NOT NULL,
    high            NUMERIC(36, 18) NOT NULL,
    low             NUMERIC(36, 18) NOT NULL,
    close           NUMERIC(36, 18) NOT NULL,
    volume          NUMERIC(36, 18) NOT NULL,
    quote_volume    NUMERIC(36, 18),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    UNIQUE (symbol, interval, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_market_candles_sym_iv_time
    ON market_candles (symbol, interval, open_time_ms DESC);

-- ---------------------------------------------------------------------------
-- 8. indicator_values
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS indicator_values (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    indicator_name  TEXT NOT NULL,
    -- Reproducibility: source candle + calculation version
    source_candle_time TIMESTAMPTZ NOT NULL,
    source_candle_time_ms BIGINT NOT NULL,
    indicator_calc_version TEXT NOT NULL,
    value           NUMERIC(36, 18),
    values_json     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    UNIQUE (symbol, interval, indicator_name, source_candle_time_ms, indicator_calc_version)
);

CREATE INDEX IF NOT EXISTS idx_indicator_values_lookup
    ON indicator_values (symbol, interval, indicator_name, source_candle_time_ms DESC);

-- ---------------------------------------------------------------------------
-- 9. regression_analysis
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS regression_analysis (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    source_candle_time TIMESTAMPTZ NOT NULL,
    source_candle_time_ms BIGINT NOT NULL,
    indicator_calc_version TEXT NOT NULL,
    window_size     INTEGER,
    slope           NUMERIC(36, 18),
    intercept       NUMERIC(36, 18),
    r_squared       NUMERIC(36, 18),
    upper_band      NUMERIC(36, 18),
    lower_band      NUMERIC(36, 18),
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_regression_analysis_sym
    ON regression_analysis (symbol, interval, source_candle_time_ms DESC);

-- ---------------------------------------------------------------------------
-- 10. regression_drawings
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS regression_drawings (
    id              BIGSERIAL PRIMARY KEY,
    analysis_id     BIGINT REFERENCES regression_analysis(id) ON DELETE SET NULL,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    drawing_type    TEXT NOT NULL,
    points          JSONB NOT NULL DEFAULT '[]'::jsonb,
    style           JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_candle_time TIMESTAMPTZ,
    source_candle_time_ms BIGINT,
    indicator_calc_version TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- ---------------------------------------------------------------------------
-- 11. market_structure
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS market_structure (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    source_candle_time TIMESTAMPTZ NOT NULL,
    source_candle_time_ms BIGINT NOT NULL,
    indicator_calc_version TEXT NOT NULL,
    structure_type  TEXT,
    bias            TEXT,
    swing_high      NUMERIC(36, 18),
    swing_low       NUMERIC(36, 18),
    support         NUMERIC(36, 18),
    resistance      NUMERIC(36, 18),
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_market_structure_sym
    ON market_structure (symbol, interval, source_candle_time_ms DESC);

-- ---------------------------------------------------------------------------
-- 12. trading_strategies
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS trading_strategies (
    id              BIGSERIAL PRIMARY KEY,
    strategy_key    TEXT NOT NULL UNIQUE,
    title           TEXT NOT NULL,
    description     TEXT,
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    version         TEXT NOT NULL DEFAULT '1',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- ---------------------------------------------------------------------------
-- 13. strategy_parameters
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS strategy_parameters (
    id              BIGSERIAL PRIMARY KEY,
    strategy_id     BIGINT NOT NULL REFERENCES trading_strategies(id) ON DELETE CASCADE,
    param_key       TEXT NOT NULL,
    param_value     JSONB NOT NULL DEFAULT '{}'::jsonb,
    value_numeric   NUMERIC(36, 18),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    UNIQUE (strategy_id, param_key)
);

-- ---------------------------------------------------------------------------
-- 14. trading_signals
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS trading_signals (
    id              BIGSERIAL PRIMARY KEY,
    signal_uid      TEXT UNIQUE,
    strategy_id     BIGINT REFERENCES trading_strategies(id) ON DELETE SET NULL,
    symbol          TEXT NOT NULL,
    interval        TEXT,
    action          TEXT NOT NULL,
    score           NUMERIC(18, 8),
    confidence      NUMERIC(18, 8),
    allow_trade     BOOLEAN NOT NULL DEFAULT FALSE,
    status          TEXT NOT NULL DEFAULT 'open',
    source_candle_time TIMESTAMPTZ,
    source_candle_time_ms BIGINT,
    indicator_calc_version TEXT,
    confirmations   JSONB NOT NULL DEFAULT '[]'::jsonb,
    reasons         JSONB NOT NULL DEFAULT '[]'::jsonb,
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_trading_signals_sym_ts
    ON trading_signals (symbol, created_at DESC);

-- ---------------------------------------------------------------------------
-- 15. signal_snapshots
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS signal_snapshots (
    id              BIGSERIAL PRIMARY KEY,
    signal_id       BIGINT REFERENCES trading_signals(id) ON DELETE SET NULL,
    snapshot_kind   TEXT NOT NULL DEFAULT 'pre_execution',
    immutable       BOOLEAN NOT NULL DEFAULT FALSE,
    source_candle_time TIMESTAMPTZ,
    source_candle_time_ms BIGINT,
    indicator_calc_version TEXT,
    snapshot        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_signal_snapshots_signal
    ON signal_snapshots (signal_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- 16. trade_orders  (append-only for exchange execution facts)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS trade_orders (
    id              BIGSERIAL PRIMARY KEY,
    client_order_id TEXT,
    exchange_order_id TEXT,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    order_type      TEXT NOT NULL DEFAULT 'LIMIT',
    time_in_force   TEXT,
    qty             NUMERIC(36, 18) NOT NULL,
    price           NUMERIC(36, 18),
    stop_price      NUMERIC(36, 18),
    status          TEXT NOT NULL DEFAULT 'NEW',
    mode            TEXT NOT NULL DEFAULT 'simulation',  -- simulation|paper|live
    is_exchange_execution BOOLEAN NOT NULL DEFAULT FALSE,
    signal_id       BIGINT REFERENCES trading_signals(id) ON DELETE SET NULL,
    strategy_id     BIGINT REFERENCES trading_strategies(id) ON DELETE SET NULL,
    fee_usdt        NUMERIC(36, 18) NOT NULL DEFAULT 0,
    reason          TEXT,
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- Immutable once marked as exchange execution (enforced in app + trigger)
    immutable       BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_trade_orders_sym_ts ON trade_orders (symbol, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_trade_orders_exchange_id
    ON trade_orders (exchange_order_id) WHERE exchange_order_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 17. trade_fills  (never overwrite actual exchange execution records)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS trade_fills (
    id              BIGSERIAL PRIMARY KEY,
    order_id        BIGINT REFERENCES trade_orders(id) ON DELETE SET NULL,
    exchange_trade_id TEXT,
    exchange_order_id TEXT,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    qty             NUMERIC(36, 18) NOT NULL,
    price           NUMERIC(36, 18) NOT NULL,
    quote_qty       NUMERIC(36, 18),
    fee_usdt        NUMERIC(36, 18) NOT NULL DEFAULT 0,
    commission      NUMERIC(36, 18) NOT NULL DEFAULT 0,
    commission_asset TEXT,
    pnl_usdt        NUMERIC(36, 18) NOT NULL DEFAULT 0,
    mode            TEXT NOT NULL DEFAULT 'simulation',
    is_exchange_execution BOOLEAN NOT NULL DEFAULT FALSE,
    immutable       BOOLEAN NOT NULL DEFAULT FALSE,
    fill_time       TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_trade_fills_sym_ts ON trade_fills (symbol, fill_time DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_trade_fills_exchange_trade
    ON trade_fills (exchange_trade_id) WHERE exchange_trade_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 18. trade_positions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS trade_positions (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL,
    qty             NUMERIC(36, 18) NOT NULL DEFAULT 0,
    entry_price     NUMERIC(36, 18),
    average_entry_price NUMERIC(36, 18),
    mark_price      NUMERIC(36, 18),
    stop_loss       NUMERIC(36, 18),
    take_profit     NUMERIC(36, 18),
    realized_pnl_usdt NUMERIC(36, 18) NOT NULL DEFAULT 0,
    unrealized_pnl_usdt NUMERIC(36, 18) NOT NULL DEFAULT 0,
    total_commission_usdt NUMERIC(36, 18) NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'open',
    mode            TEXT NOT NULL DEFAULT 'simulation',
    strategy_id     BIGINT REFERENCES trading_strategies(id) ON DELETE SET NULL,
    signal_id       BIGINT REFERENCES trading_signals(id) ON DELETE SET NULL,
    opened_at       TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    closed_at       TIMESTAMPTZ,
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_trade_positions_status ON trade_positions (status, symbol);

-- ---------------------------------------------------------------------------
-- 19. risk_events
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS risk_events (
    id              BIGSERIAL PRIMARY KEY,
    event_type      TEXT NOT NULL,
    severity        TEXT NOT NULL DEFAULT 'info',
    symbol          TEXT,
    signal_id       BIGINT REFERENCES trading_signals(id) ON DELETE SET NULL,
    order_id        BIGINT REFERENCES trade_orders(id) ON DELETE SET NULL,
    message         TEXT,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_risk_events_ts ON risk_events (created_at DESC);

-- ---------------------------------------------------------------------------
-- 20. daily_performance
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS daily_performance (
    id              BIGSERIAL PRIMARY KEY,
    performance_date DATE NOT NULL,
    mode            TEXT NOT NULL DEFAULT 'simulation',
    starting_equity_usdt NUMERIC(36, 18) NOT NULL DEFAULT 0,
    ending_equity_usdt   NUMERIC(36, 18) NOT NULL DEFAULT 0,
    realized_pnl_usdt    NUMERIC(36, 18) NOT NULL DEFAULT 0,
    unrealized_pnl_usdt  NUMERIC(36, 18) NOT NULL DEFAULT 0,
    fees_usdt            NUMERIC(36, 18) NOT NULL DEFAULT 0,
    gross_pnl_usdt       NUMERIC(36, 18) NOT NULL DEFAULT 0,
    net_pnl_usdt         NUMERIC(36, 18) NOT NULL DEFAULT 0,
    trades_count    INTEGER NOT NULL DEFAULT 0,
    wins            INTEGER NOT NULL DEFAULT 0,
    losses          INTEGER NOT NULL DEFAULT 0,
    max_drawdown_pct NUMERIC(18, 8),
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    UNIQUE (performance_date, mode)
);

-- ---------------------------------------------------------------------------
-- 21. backtest_runs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS backtest_runs (
    id              BIGSERIAL PRIMARY KEY,
    run_uid         TEXT UNIQUE,
    strategy_id     BIGINT REFERENCES trading_strategies(id) ON DELETE SET NULL,
    symbol          TEXT,
    interval        TEXT,
    start_time      TIMESTAMPTZ,
    end_time        TIMESTAMPTZ,
    indicator_calc_version TEXT,
    parameters      JSONB NOT NULL DEFAULT '{}'::jsonb,
    metrics         JSONB NOT NULL DEFAULT '{}'::jsonb,
    net_pnl_usdt    NUMERIC(36, 18),
    max_drawdown_pct NUMERIC(18, 8),
    trades_count    INTEGER,
    status          TEXT NOT NULL DEFAULT 'completed',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- ---------------------------------------------------------------------------
-- 22. paper_trade_accounts
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS paper_trade_accounts (
    id              BIGSERIAL PRIMARY KEY,
    account_key     TEXT NOT NULL UNIQUE,
    title           TEXT,
    starting_capital_usdt NUMERIC(36, 18) NOT NULL DEFAULT 100,
    equity_usdt     NUMERIC(36, 18) NOT NULL DEFAULT 100,
    available_balance_usdt NUMERIC(36, 18) NOT NULL DEFAULT 100,
    locked_balance_usdt NUMERIC(36, 18) NOT NULL DEFAULT 0,
    currency        TEXT NOT NULL DEFAULT 'USDT',
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- ---------------------------------------------------------------------------
-- 23. system_health_logs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS system_health_logs (
    id              BIGSERIAL PRIMARY KEY,
    component       TEXT NOT NULL,
    ok              BOOLEAN NOT NULL,
    latency_ms      NUMERIC(18, 4),
    detail          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_system_health_ts ON system_health_logs (created_at DESC);

-- ---------------------------------------------------------------------------
-- 24. security_audit_logs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS security_audit_logs (
    id              BIGSERIAL PRIMARY KEY,
    actor           TEXT NOT NULL DEFAULT 'system',
    action          TEXT NOT NULL,
    outcome         TEXT,
    ip_address      TEXT,
    detail          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_security_audit_ts ON security_audit_logs (created_at DESC);

-- ---------------------------------------------------------------------------
-- 25. admin_activity_logs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_activity_logs (
    id              BIGSERIAL PRIMARY KEY,
    actor           TEXT NOT NULL DEFAULT 'admin',
    module          TEXT,
    action          TEXT NOT NULL,
    detail          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_admin_activity_ts ON admin_activity_logs (created_at DESC);

-- ---------------------------------------------------------------------------
-- Immutability guards — never overwrite actual exchange execution records
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION forbid_exchange_execution_overwrite()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.is_exchange_execution IS TRUE OR OLD.immutable IS TRUE THEN
            -- Allow only non-financial status/meta touch on orders; fills are fully locked
            IF TG_TABLE_NAME = 'trade_fills' THEN
                RAISE EXCEPTION 'exchange_execution_fill_immutable: never overwrite actual exchange execution records';
            END IF;
            IF TG_TABLE_NAME = 'trade_orders' THEN
                IF NEW.qty IS DISTINCT FROM OLD.qty
                   OR NEW.price IS DISTINCT FROM OLD.price
                   OR NEW.fee_usdt IS DISTINCT FROM OLD.fee_usdt
                   OR NEW.side IS DISTINCT FROM OLD.side
                   OR NEW.order_type IS DISTINCT FROM OLD.order_type
                   OR NEW.exchange_order_id IS DISTINCT FROM OLD.exchange_order_id THEN
                    RAISE EXCEPTION 'exchange_execution_order_immutable: never overwrite actual exchange execution records';
                END IF;
            END IF;
        END IF;
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        IF OLD.is_exchange_execution IS TRUE OR OLD.immutable IS TRUE THEN
            RAISE EXCEPTION 'exchange_execution_delete_forbidden: never overwrite actual exchange execution records';
        END IF;
        RETURN OLD;
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_trade_orders_immutable ON trade_orders;
CREATE TRIGGER trg_trade_orders_immutable
    BEFORE UPDATE OR DELETE ON trade_orders
    FOR EACH ROW
    EXECUTE PROCEDURE forbid_exchange_execution_overwrite();

DROP TRIGGER IF EXISTS trg_trade_fills_immutable ON trade_fills;
CREATE TRIGGER trg_trade_fills_immutable
    BEFORE UPDATE OR DELETE ON trade_fills
    FOR EACH ROW
    EXECUTE PROCEDURE forbid_exchange_execution_overwrite();

-- ---------------------------------------------------------------------------
-- Legacy Architecture C tables (compat with existing writers)
-- Prefer §18 market_candles / trading_signals / trade_orders / trade_fills going forward.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS candles (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    open_time_ms    BIGINT NOT NULL,
    open            DOUBLE PRECISION NOT NULL,
    high            DOUBLE PRECISION NOT NULL,
    low             DOUBLE PRECISION NOT NULL,
    close           DOUBLE PRECISION NOT NULL,
    volume          DOUBLE PRECISION NOT NULL,
    quote_volume    DOUBLE PRECISION,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (symbol, interval, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_symbol_interval_time
    ON candles (symbol, interval, open_time_ms DESC);

CREATE TABLE IF NOT EXISTS signals (
    id              BIGSERIAL PRIMARY KEY,
    ts              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    symbol          TEXT NOT NULL,
    action          TEXT NOT NULL,
    score           DOUBLE PRECISION,
    confidence      DOUBLE PRECISION,
    allow_trade     BOOLEAN NOT NULL DEFAULT FALSE,
    confirmations   JSONB NOT NULL DEFAULT '[]'::jsonb,
    reasons         JSONB NOT NULL DEFAULT '[]'::jsonb,
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_signals_symbol_ts ON signals (symbol, ts DESC);

CREATE TABLE IF NOT EXISTS orders (
    id              BIGSERIAL PRIMARY KEY,
    ts              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    order_type      TEXT NOT NULL DEFAULT 'market',
    qty             DOUBLE PRECISION NOT NULL,
    price           DOUBLE PRECISION NOT NULL,
    fee_usdt        DOUBLE PRECISION NOT NULL DEFAULT 0,
    mode            TEXT NOT NULL DEFAULT 'simulation',
    status          TEXT NOT NULL DEFAULT 'filled',
    client_order_id TEXT,
    reason          TEXT,
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_orders_symbol_ts ON orders (symbol, ts DESC);

CREATE TABLE IF NOT EXISTS trades (
    id              BIGSERIAL PRIMARY KEY,
    ts              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    qty             DOUBLE PRECISION NOT NULL,
    price           DOUBLE PRECISION NOT NULL,
    fee_usdt        DOUBLE PRECISION NOT NULL DEFAULT 0,
    pnl_usdt        DOUBLE PRECISION NOT NULL DEFAULT 0,
    mode            TEXT NOT NULL DEFAULT 'simulation',
    reason          TEXT,
    order_id        BIGINT REFERENCES orders(id) ON DELETE SET NULL,
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_trades_symbol_ts ON trades (symbol, ts DESC);

CREATE TABLE IF NOT EXISTS strategy_config (
    key             TEXT PRIMARY KEY,
    value           JSONB NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id              BIGSERIAL PRIMARY KEY,
    ts              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    actor           TEXT NOT NULL DEFAULT 'system',
    action          TEXT NOT NULL,
    detail          JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs (ts DESC);
