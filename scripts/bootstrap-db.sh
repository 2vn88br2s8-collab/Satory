#!/usr/bin/env sh
set -eu

docker compose run --rm api alembic upgrade head

docker compose exec -T db bash -c \
  'psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /workspace/database/ddl/verify_schema.sql'
\ndocker compose exec -T db bash -c \\\n  'psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /workspace/database/security/verify_rls.sql'\n