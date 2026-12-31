#!/usr/bin/env sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "Usage: SATORI_CONFIRM_RESTORE=YES $0 /path/to/backup.dump" >&2
  exit 2
fi
if [ "${SATORI_CONFIRM_RESTORE:-${SATORY_CONFIRM_RESTORE:-}}" != "YES" ]; then
  echo "Restore is destructive. Set SATORI_CONFIRM_RESTORE=YES to continue." >&2
  exit 2
fi
backup_file="$1"
[ -f "$backup_file" ] && [ -s "$backup_file" ] || {
  echo "Backup file does not exist or is empty: $backup_file" >&2; exit 1;
}
if [ -f "$backup_file.sha256" ]; then
  (cd "$(dirname "$backup_file")" && sha256sum -c "$(basename "$backup_file").sha256")
else
  echo "WARNING: no SHA-256 sidecar found; integrity is not independently verified." >&2
fi

db_user="${SATORI_POSTGRES_ADMIN_USER:-${POSTGRES_USER:-satory_admin}}"
db_name="${SATORI_POSTGRES_DB:-${POSTGRES_DB:-satory}}"
docker compose exec -T db pg_restore --list - < "$backup_file" >/dev/null

services_stopped=0
restart_application() {
  result=$?
  trap - EXIT HUP INT TERM
  if [ "$services_stopped" -eq 1 ]; then
    echo "Ensuring API and worker are started after restore attempt..."
    if ! docker compose start api worker; then
      echo "Could not restart API and worker automatically." >&2
      [ "$result" -ne 0 ] || result=1
    fi
  fi
  exit "$result"
}
trap restart_application EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Stopping API and worker before restore..."
services_stopped=1
docker compose stop api worker
docker compose exec -T db pg_restore \
  --username "$db_user" --dbname "$db_name" --clean --if-exists \
  --no-owner --exit-on-error - < "$backup_file"

echo "Starting API and worker..."
docker compose start api worker
services_stopped=0
attempt=0
while [ "$attempt" -lt 30 ]; do
  if docker compose exec -T api python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)" >/dev/null 2>&1; then
    echo "Database restore completed; API readiness check passed."
    exit 0
  fi
  attempt=$((attempt + 1))
  sleep 2
done
docker compose ps
docker compose logs --tail=100 api worker
echo "Restore completed but application readiness did not recover." >&2
exit 1
