#!/usr/bin/env sh
set -eu

docker compose run --rm migrate

docker compose exec -T db bash -c \
  'psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /workspace/database/ddl/verify_schema.sql'

docker compose exec -T db bash -c \
  'psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /workspace/database/security/verify_rls.sql'

docker compose exec -T db bash -c \
  'psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /workspace/database/seeds/initial_sources.sql'
