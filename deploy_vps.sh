#!/usr/bin/env bash
set -euo pipefail

# One-step setup script for a fresh Ubuntu/Debian cloud VPS (e.g., Oracle Cloud Always Free)
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="dcspotify"
CURRENT_USER="$(whoami)"

echo "==> Installing system packages (Python, venv, FFmpeg, Opus)..."
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip ffmpeg libopus0

echo "==> Creating virtual environment and installing Python dependencies..."
cd "$APP_DIR"
if [ -d "$APP_DIR/.venv/Scripts" ]; then
    echo "==> Removing Windows .venv before creating Linux .venv..."
    rm -rf "$APP_DIR/.venv"
fi
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

if [ ! -f "$APP_DIR/.env" ]; then
    cp "$APP_DIR/.env.example" "$APP_DIR/.env"
    echo ""
    echo "IMPORTANT: .env was created from .env.example."
    echo "Edit $APP_DIR/.env and set your DISCORD_TOKEN before starting the service:"
    echo "  nano $APP_DIR/.env"
fi

echo "==> Installing systemd 24/7 service ($SERVICE_NAME)..."
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=dcspotify Discord Music Bot (24/7)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${CURRENT_USER}
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/run_24_7.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"

if grep -q "your_discord_bot_token_here" "$APP_DIR/.env"; then
    echo ""
    echo "==> Setup complete! Add your token to .env, then start the bot:"
    echo "    nano $APP_DIR/.env"
    echo "    sudo systemctl start $SERVICE_NAME"
else
    sudo systemctl restart "$SERVICE_NAME"
    echo ""
    echo "==> $SERVICE_NAME is now running 24/7!"
    echo "    Check logs with: sudo journalctl -u $SERVICE_NAME -f"
fi
