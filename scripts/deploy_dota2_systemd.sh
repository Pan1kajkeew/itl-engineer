#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SERVICE_NAME="itl-dota2-bot"
UNIT_PATH="/etc/systemd/system/${SERVICE_NAME}.service"
SERVICE_USER="${SUDO_USER:-${USER}}"

if [[ "$EUID" -ne 0 ]]; then
  echo "Run with sudo: sudo bash scripts/deploy_dota2_systemd.sh"
  exit 1
fi

if [[ ! -f "$APP_DIR/.env" ]]; then
  echo "Missing $APP_DIR/.env. Copy .env.example to .env and configure secrets first."
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required. Install Python 3.11+ and python3-venv first."
  exit 1
fi

if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemd is not available on this host."
  exit 1
fi

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/python" -m compileall -q "$APP_DIR/dota2"

mkdir -p "$APP_DIR/data/runtime" "$APP_DIR/dota2/output"
chown -R "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR/data" "$APP_DIR/dota2/output" "$APP_DIR/.venv"
chown "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR/.env"
chmod 600 "$APP_DIR/.env"

cat > "$UNIT_PATH" <<EOF
[Unit]
Description=ITL Dota 2 Telegram Intelligence Bot
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP_DIR/.venv/bin/python -m dota2.telegram_bot
Restart=always
RestartSec=5
TimeoutStopSec=30
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=$APP_DIR/data/runtime $APP_DIR/dota2/output

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"
systemctl status "$SERVICE_NAME" --no-pager
