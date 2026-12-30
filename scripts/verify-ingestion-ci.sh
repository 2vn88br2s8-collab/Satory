#!/usr/bin/env sh
set -eu

docker compose exec -T db bash -c \
  'psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /workspace/database/security/seed_ingestion_ci.sql'

docker compose run --rm --entrypoint python worker scripts/verify_ingestion_integration.py

docker compose run --rm --entrypoint python migrate scripts/verify_source_registry.py

docker compose run --rm --entrypoint python worker scripts/verify_statistics_integration.py
