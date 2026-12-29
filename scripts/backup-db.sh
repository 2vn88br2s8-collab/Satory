#!/usr/bin/env sh
set -eu

backup_dir="${SATORY_BACKUP_DIR:-./backups}"
keep_count="${SATORY_BACKUP_KEEP:-14}"
db_user="${POSTGRES_USER:-satory_admin}"
db_name="${POSTGRES_DB:-satory}"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
filename="satory_${db_name}_${timestamp}.dump"

mkdir -p "$backup_dir"
chmod 700 "$backup_dir"
target="$backup_dir/$filename"
temporary="$target.partial"
trap 'rm -f "$temporary"' EXIT HUP INT TERM

docker compose exec -T db pg_dump \
  --username "$db_user" \
  --dbname "$db_name" \
  --format=custom \
  --no-owner \
  --no-acl > "$temporary"

if [ ! -s "$temporary" ]; then
  echo "Backup file is empty; refusing to publish it." >&2
  exit 1
fi

docker compose exec -T db pg_restore --list - < "$temporary" >/dev/null
chmod 600 "$temporary"
mv "$temporary" "$target"
trap - EXIT HUP INT TERM

echo "Verified database backup: $target"

if [ -n "${SATORY_BACKUP_S3_URI:-}" ]; then
  if ! command -v aws >/dev/null 2>&1; then
    echo "SATORY_BACKUP_S3_URI is set but AWS CLI is unavailable." >&2
    exit 1
  fi
  remote_uri="${SATORY_BACKUP_S3_URI%/}/$filename"
  aws s3 cp "$target" "$remote_uri" --sse AES256
  echo "Uploaded backup: $remote_uri"
fi

case "$keep_count" in
  ''|*[!0-9]*) echo "SATORY_BACKUP_KEEP must be a non-negative integer." >&2; exit 1 ;;
esac
if [ "$keep_count" -gt 0 ]; then
  find "$backup_dir" -maxdepth 1 -type f -name "satory_${db_name}_*.dump" \
    -printf '%T@ %p\n' | sort -nr | awk -v keep="$keep_count" 'NR > keep { $1=""; sub(/^ /, ""); print }' |
    while IFS= read -r old_file; do
      [ -n "$old_file" ] && rm -f -- "$old_file"
    done
fi
