#!/usr/bin/env sh
set -eu

backup_dir="${SATORI_BACKUP_DIR:-${SATORY_BACKUP_DIR:-./backups}}"
keep_count="${SATORI_BACKUP_KEEP:-${SATORY_BACKUP_KEEP:-14}}"
db_user="${SATORI_POSTGRES_ADMIN_USER:-${POSTGRES_USER:-satory_admin}}"
db_name="${SATORI_POSTGRES_DB:-${POSTGRES_DB:-satory}}"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
filename="satori_${db_name}_${timestamp}.dump"

case "$keep_count" in
  ''|*[!0-9]*) echo "SATORI_BACKUP_KEEP must be a non-negative integer." >&2; exit 2 ;;
esac
mkdir -p "$backup_dir"
chmod 700 "$backup_dir"
target="$backup_dir/$filename"
temporary="$target.partial"
manifest="$target.sha256"
manifest_tmp="$manifest.partial"
trap 'rm -f "$temporary" "$manifest_tmp"' EXIT HUP INT TERM

docker compose exec -T db pg_dump \
  --username "$db_user" --dbname "$db_name" --format=custom --no-owner > "$temporary"
[ -s "$temporary" ] || { echo "Backup is empty." >&2; exit 1; }
docker compose exec -T db pg_restore --list - < "$temporary" >/dev/null
(
  cd "$backup_dir"
  digest="$(sha256sum "$(basename "$temporary")" | awk '{print $1}')"
  printf '%s  %s\\n' "$digest" "$filename" > "$(basename "$manifest_tmp")"
)
chmod 600 "$temporary" "$manifest_tmp"
mv "$temporary" "$target"
mv "$manifest_tmp" "$manifest"
trap - EXIT HUP INT TERM
echo "Verified backup and SHA-256 manifest: $target"

if [ -n "${SATORI_BACKUP_S3_URI:-${SATORY_BACKUP_S3_URI:-}}" ]; then
  if ! command -v aws >/dev/null 2>&1; then
    echo "S3 backup requested but AWS CLI is unavailable." >&2
    exit 1
  fi
  remote_base="${SATORI_BACKUP_S3_URI:-${SATORY_BACKUP_S3_URI:-}}"
  remote_uri="${remote_base%/}/$filename"
  kms_key="${SATORI_BACKUP_S3_KMS_KEY_ID:-}"
  if [ -n "$kms_key" ]; then
    aws s3 cp "$target" "$remote_uri" --sse aws:kms --sse-kms-key-id "$kms_key" --checksum-algorithm SHA256
    aws s3 cp "$manifest" "$remote_uri.sha256" --sse aws:kms --sse-kms-key-id "$kms_key"
  else
    aws s3 cp "$target" "$remote_uri" --sse AES256 --checksum-algorithm SHA256
    aws s3 cp "$manifest" "$remote_uri.sha256" --sse AES256
  fi
  remote_bucket="${remote_uri#s3://}"
  remote_bucket="${remote_bucket%%/*}"
  remote_key="${remote_uri#s3://$remote_bucket/}"
  local_size="$(wc -c < "$target" | tr -d ' ')"
  remote_size="$(aws s3api head-object --bucket "$remote_bucket" --key "$remote_key" --query ContentLength --output text)"
  [ "$remote_size" = "$local_size" ] || {
    echo "Remote backup size does not match the local dump." >&2; exit 1;
  }
  local_manifest_size="$(wc -c < "$manifest" | tr -d ' ')"
  remote_manifest_size="$(aws s3api head-object --bucket "$remote_bucket" --key "$remote_key.sha256" --query ContentLength --output text)"
  [ "$remote_manifest_size" = "$local_manifest_size" ] || {
    echo "Remote checksum manifest size does not match." >&2; exit 1;
  }
  local_digest="$(sha256sum "$target" | awk '{print $1}')"
  remote_digest="$(aws s3 cp "$remote_uri" - | sha256sum | awk '{print $1}')"
  [ "$remote_digest" = "$local_digest" ] || {
    echo "Downloaded S3 backup checksum does not match the local dump." >&2; exit 1;
  }
  aws s3 cp "$remote_uri.sha256" - | cmp - "$manifest" || {
    echo "Downloaded S3 checksum manifest does not match the local manifest." >&2; exit 1;
  }
  echo "Uploaded and downloaded-checksum-verified backup plus manifest: $remote_uri"
  echo "S3 server-side encryption was requested; configure immutable retention/versioning separately."
fi

if [ "$keep_count" -gt 0 ]; then
  find "$backup_dir" -maxdepth 1 -type f -name "satori_${db_name}_*.dump" \
    -printf '%T@ %p\n' | sort -nr |
    awk -v keep="$keep_count" 'NR > keep { $1=""; sub(/^ /, ""); print }' |
    while IFS= read -r old_file; do
      [ -n "$old_file" ] || continue
      rm -f -- "$old_file" "$old_file.sha256"
    done
fi
