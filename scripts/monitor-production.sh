#!/usr/bin/env sh
set -eu

compose_files="${SATORI_COMPOSE_FILES:--f compose.yaml -f compose.production.yaml}"
domain="${SATORI_DOMAIN:-}"
warn_percent="${SATORI_DISK_WARN_PERCENT:-85}"
critical_percent="${SATORI_DISK_CRITICAL_PERCENT:-95}"
failed=0

case "$warn_percent:$critical_percent" in
  *[!0-9:]*|:*) echo "Disk thresholds must be integers." >&2; exit 2 ;;
esac
if [ "$warn_percent" -ge "$critical_percent" ] || [ "$critical_percent" -gt 100 ]; then
  echo "Expected 0 <= warning < critical <= 100." >&2; exit 2
fi

check() {
  label="$1"
  shift
  if "$@"; then
    printf 'OK   %s\n' "$label"
  else
    printf 'FAIL %s\n' "$label" >&2
    failed=1
  fi
}

# Intentional word splitting: SATORI_COMPOSE_FILES is a list of Compose CLI flags.
# shellcheck disable=SC2086
check "Compose services running" docker compose $compose_files ps --status running
if [ -n "$domain" ]; then
  check "Public HTTPS readiness" curl --fail --silent --show-error --max-time 8 "https://$domain/health/ready"
else
  echo "SKIP public HTTPS check (SATORI_DOMAIN is unset)"
fi

usage="$(df -P . | awk 'NR == 2 {gsub(/%/, "", $5); print $5}')"
if [ -z "$usage" ]; then
  echo "FAIL unable to read disk usage" >&2
  failed=1
elif [ "$usage" -ge "$critical_percent" ]; then
  echo "CRITICAL disk usage ${usage}% (threshold ${critical_percent}%)" >&2
  failed=1
elif [ "$usage" -ge "$warn_percent" ]; then
  echo "WARN disk usage ${usage}% (threshold ${warn_percent}%)" >&2
else
  echo "OK   disk usage ${usage}%"
fi
exit "$failed"
