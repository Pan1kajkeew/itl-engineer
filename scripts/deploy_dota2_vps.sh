#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "Missing .env. Copy .env.example to .env and configure Telegram/PandaScore credentials."
  exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is not installed. Install Docker Engine and the Compose plugin first."
  exit 1
fi

docker compose config --quiet
docker compose up -d --build
docker compose ps

echo
echo "Recent service logs:"
docker compose logs --tail=60 dota2-intelligence
