#!/usr/bin/env bash
# Install Futures AI dashboard on droplet (paper UI; live stays gated).
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/futures-ai-bot}"
REPO_URL="${REPO_URL:-https://github.com/PoloWeb3info/PoloWeb3info.git}"
BRANCH="${BRANCH:-cursor/futures-ai-step8-dashboard-a013}"
PORT="${DASHBOARD_PORT:-8080}"
SERVICE_NAME="futures-ai-dashboard"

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

# Reuse old panel password if present
ENV_FILE="$APP_DIR/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  touch "$ENV_FILE"
  chmod 600 "$ENV_FILE"
fi
if ! grep -q '^ADMIN_PASSWORD=' "$ENV_FILE" 2>/dev/null; then
  if [[ -f /opt/spot-ta-bot/.env.ta ]] && grep -q '^ADMIN_PASSWORD=' /opt/spot-ta-bot/.env.ta; then
    grep '^ADMIN_PASSWORD=' /opt/spot-ta-bot/.env.ta >> "$ENV_FILE"
  else
    echo "ADMIN_PASSWORD is required in $ENV_FILE (refusing default password)" >&2
    exit 1
  fi
fi
grep -q '^DASHBOARD_HOST=' "$ENV_FILE" || echo "DASHBOARD_HOST=0.0.0.0" >> "$ENV_FILE"
grep -q '^DASHBOARD_PORT=' "$ENV_FILE" || echo "DASHBOARD_PORT=$PORT" >> "$ENV_FILE"
grep -q '^TRADING_MODE=' "$ENV_FILE" || echo "TRADING_MODE=paper" >> "$ENV_FILE"
grep -q '^FUTURES_LIVE_ENABLED=' "$ENV_FILE" || echo "FUTURES_LIVE_ENABLED=0" >> "$ENV_FILE"

cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=Futures AI Dashboard
After=network.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
EnvironmentFile=${ENV_FILE}
Environment=PYTHONPATH=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python -m futures_ai_bot.dashboard.app
Restart=on-failure
RestartSec=3
User=root

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"
sleep 1
systemctl --no-pager --full status "$SERVICE_NAME" | head -n 20
curl -fsS "http://127.0.0.1:${PORT}/api/health" || true
echo
echo "Dashboard should be at http://$(curl -fsS ifconfig.me 2>/dev/null || echo 188.166.180.145):${PORT}/"
