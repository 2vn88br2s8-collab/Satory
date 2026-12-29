#!/usr/bin/env sh
set -eu

DB_USER="${POSTGRES_USER:-satory}"
DB_NAME="${POSTGRES_DB:-satory}"

docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" \
  -f /workspace/database/ddl/001_initial_schema.sql

docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" \
  -f /workspace/database/ddl/verify_schema.sql
