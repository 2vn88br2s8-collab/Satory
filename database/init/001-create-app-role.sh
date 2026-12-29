#!/usr/bin/env bash
set -euo pipefail

: "${SATORY_APP_DB_PASSWORD:?SATORY_APP_DB_PASSWORD must be set}"
: "${SATORY_WORKER_DB_PASSWORD:?SATORY_WORKER_DB_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v app_password="$SATORY_APP_DB_PASSWORD" \
  -v worker_password="$SATORY_WORKER_DB_PASSWORD" <<'SQL'
SELECT CASE
    WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'satory_app')
    THEN format(
        'ALTER ROLE satory_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD %L',
        :'app_password'
    )
    ELSE format(
        'CREATE ROLE satory_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD %L',
        :'app_password'
    )
END
\gexec

SELECT CASE
    WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'satory_worker')
    THEN format(
        'ALTER ROLE satory_worker WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD %L',
        :'worker_password'
    )
    ELSE format(
        'CREATE ROLE satory_worker WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD %L',
        :'worker_password'
    )
END
\gexec
SQL
