#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f .env ]]; then
  echo "Missing .env. Copy .env.example to .env and configure Telegram credentials."
  exit 1
fi
set -a
source .env
set +a
exec python3 -m dota2.telegram_bot
