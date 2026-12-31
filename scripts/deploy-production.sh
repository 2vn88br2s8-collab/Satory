#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

COMPOSE="docker compose -f compose.yaml -f compose.production.yaml"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-satori}"

if [ ! -f .env ]; then
  echo "Missing .env. Copy .env.example and configure production values first." >&2
  exit 2
fi

# Compose performs required-variable checks and validates the merged production model.
$COMPOSE config --quiet

echo "Building application images..."
$COMPOSE build api worker

echo "Starting database and Redis..."
$COMPOSE up -d db redis

echo "Waiting for database and Redis health..."
attempt=0
while [ "$attempt" -lt 60 ]; do
  db_state=$($COMPOSE ps --format json db 2>/dev/null | python -c 'import json,sys; rows=json.load(sys.stdin); print(rows[0].get("Health", "") if rows else "")' 2>/dev/null || true)
  redis_state=$($COMPOSE ps --format json redis 2>/dev/null | python -c 'import json,sys; rows=json.load(sys.stdin); print(rows[0].get("Health", "") if rows else "")' 2>/dev/null || true)
  if [ "$db_state" = healthy ] && [ "$redis_state" = healthy ]; then
    break
  fi
  attempt=$((attempt + 1))
  sleep 2
done
if [ "$db_state" != healthy ] || [ "$redis_state" != healthy ]; then
  $COMPOSE ps
  $COMPOSE logs --tail=100 db redis
  echo "Database or Redis did not become healthy." >&2
  exit 1
fi

echo "Applying versioned database migrations..."
$COMPOSE --profile tools run --rm migrate

echo "Starting API, ingestion worker and HTTPS proxy..."
$COMPOSE --profile tools up -d api worker caddy

echo "Waiting for API readiness..."
attempt=0
while [ "$attempt" -lt 60 ]; do
  if $COMPOSE exec -T api python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)" >/dev/null 2>&1; then
    echo "Satori production services are ready."
    $COMPOSE ps
    exit 0
  fi
  attempt=$((attempt + 1))
  sleep 2
done

$COMPOSE ps
$COMPOSE logs --tail=150 api caddy
echo "Satori deployment did not pass the readiness check." >&2
exit 1
