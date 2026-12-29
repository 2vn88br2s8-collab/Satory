#!/usr/bin/env sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "Usage: SATORY_CONFIRM_RESTORE=YES $0 /path/to/backup.dump" >&2
  exit 2
fi
if [ "${SATORY_CONFIRM_RESTORE:-}" != "YES" ]; then
  echo "Restore is destructive. Set SATORY_CONFIRM_RESTORE=YES to continue." >&2
  exit 2
fi

backup_file="$1"
if [ ! -f "$backup_file" ] || [ ! -s "$backup_file" ]; then
  echo "Backup file does not exist or is empty: $backup_file" >&2
  exit 1
fi

db_user="${POSTGRES_USER:-satory_admin}"
db_name="${POSTGRES_DB:-satory}"

docker compose exec -T db pg_restore --list - < "$backup_file" >/dev/null

echo "Stopping API and worker before restore..."
docker compose stop api worker || true

docker compose exec -T db pg_restore \
  --username "$db_user" \
  --dbname "$db_name" \
  --clean \
  --if-exists \
  --no-owner \
  --no-acl \
  --exit-on-error - < "$backup_file"

echo "Restore completed. Starting API..."
docker compose start api
