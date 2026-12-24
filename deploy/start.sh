#!/usr/bin/env bash
# Build the stack, start it, and index the catalog PDF.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ ! -f .env ]]; then
  echo "Create .env from .env.example and set GEMINI_API_KEY, TELEGRAM_BOT_TOKEN, and ADMIN_SECRET."
  exit 1
fi

if [[ ! -f data/idf-technician-manual.pdf ]]; then
  echo "The catalog PDF is missing from data/."
  exit 1
fi

docker compose build ingest
docker compose up -d --build
docker compose run --rm ingest

echo "Waiting for API health..."
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8080/health >/dev/null; then
    docker compose ps
    exit 0
  fi
  sleep 2
done

echo "API health did not become ready."
docker compose ps
exit 1
