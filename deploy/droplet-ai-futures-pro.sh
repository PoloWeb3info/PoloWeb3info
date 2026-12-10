#!/usr/bin/env bash
# Install AI Futures Pro (paper) on droplet — greenfield path, never imports futures_ai_bot.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/ai-futures-pro}"
REPO_URL="${REPO_URL:-https://github.com/PoloWeb3info/PoloWeb3info.git}"
BRANCH="${BRANCH:-cursor/ai-futures-pro-phase2-bfd9}"
PORT="${DASHBOARD_PORT:-8080}"
SERVICE_NAME="ai-futures-pro"

mkdir -p "$APP_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
  git -C "$APP_DIR" fetch origin "$BRANCH"
  git -C "$APP_DIR" checkout "$BRANCH"
  git -C "$APP_DIR" pull --ff-only origin "$BRANCH"
else
  git clone --branch "$BRANCH" --single-branch "$REPO_URL" "$APP_DIR"
fi

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -U pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

ENV_FILE="$APP_DIR/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  PASS="$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-20)"
  SECRET="$(openssl rand -hex 24)"
  cat > "$ENV_FILE" <<EOF
BOT_ADMIN_USERNAME=admin
BOT_ADMIN_PASSWORD=${PASS}
# BOT_ADMIN_PASSWORD_HASH is written by admin_auth on first boot / password change
BOT_SESSION_SECRET=${SECRET}
BOT_SESSION_TTL_SEC=28800
BOT_LOGIN_MAX_ATTEMPTS=5
BOT_LOGIN_WINDOW_SEC=900
BOT_LOGIN_LOCKOUT_SEC=900
# Step 8.2 API security (optional)
# BOT_SECRETS_KEY=  # defaults to BOT_SESSION_SECRET
# BOT_REQUIRE_HTTPS=false
# BOT_HTTPS_ALLOW_PRIVATE=true
# BOT_ADMIN_IP_WHITELIST=
# BOT_TRUST_PROXY_HEADERS=true
DASHBOARD_HOST=0.0.0.0
DASHBOARD_PORT=${PORT}
BOT_TRADING_ENABLED=false
BOT_PAPER_MODE=true
BOT_MAX_DAILY_LOSS_PCT=2
BOT_INITIAL_CAPITAL_USDT=300
BOT_RISK_PER_TRADE_PCT=0.5
BOT_POSITION_LEVERAGE=3
SCAN_UNIVERSE_SIZE=150
WATCHLIST_SIZE=100
MIN_CONFIRMATIONS=3
MIN_QUOTE_VOLUME_USDT=1000000
PRIMARY_TIMEFRAME=15m
SCAN_INTERVAL_SEC=90
FUTURES_INTEL_INTERVAL_SEC=120
POSITION_MARK_INTERVAL_SEC=15
# Optional heavy deps on 2GB droplet — leave empty to use SQLite + memory cache
# DATABASE_URL=postgresql://user:pass@127.0.0.1:5432/ai_futures_pro
# REDIS_URL=redis://127.0.0.1:6379/0
AI_FUTURES_PRO_ROOT=${APP_DIR}
AI_FUTURES_PRO_DB_NAMESPACE=ai_futures_pro
EOF
  chmod 600 "$ENV_FILE"
  echo "Created $ENV_FILE (admin password stored only on server)"
fi

cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=AI Futures Pro (paper)
After=network.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
EnvironmentFile=${ENV_FILE}
Environment=PYTHONPATH=${APP_DIR}
Environment=AI_FUTURES_PRO_ROOT=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python -m ai_futures_pro.dashboard.app
Restart=on-failure
RestartSec=3
User=root

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"
sleep 2
systemctl --no-pager --full status "$SERVICE_NAME" | head -n 25
curl -fsS "http://127.0.0.1:${PORT}/api/health" || true
echo
