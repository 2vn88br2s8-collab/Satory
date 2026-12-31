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

# Intentional word splitting: SATORI_COMPOSE_FILES is a list of Compose CLI flags.
# shellcheck disable=SC2086
if running_ids="$(docker compose $compose_files ps --status running -q)" && [ -n "$running_ids" ]; then
  echo "OK   Compose has running containers"
else
  echo "FAIL no running Compose containers or Compose query failed" >&2
  failed=1
fi

if [ -n "$domain" ]; then
  if curl --fail --silent --show-error --max-time 8 "https://$domain/health/ready" >/dev/null; then
    echo "OK   public HTTPS readiness"
  else
    echo "FAIL public HTTPS readiness" >&2
    failed=1
  fi
else
  echo "SKIP public HTTPS check (SATORI_DOMAIN is unset)"
fi

check_shade_service() {
  service="$1"
  container_id="$(docker compose $compose_files --profile shade ps -q "$service" 2>/dev/null || true)"
  if [ -z "$container_id" ]; then
    echo "FAIL Shade service $service has no Compose container" >&2
    failed=1
    return
  fi
  state="$(docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id" 2>/dev/null || true)"
  if [ "$state" = "running healthy" ]; then
    echo "OK   Shade service $service is running and healthy"
  else
    echo "FAIL Shade service $service state: ${state:-unavailable}" >&2
    failed=1
  fi
}

if [ -n "${SATORI_SHADE_CONTROL_SECRET:-}" ]; then
  echo "Checking enabled Satori Shade services"
  check_shade_service redis
  check_shade_service shade-docker-gateway
  check_shade_service shade-controller
else
  echo "SKIP Satori Shade checks (SATORI_SHADE_CONTROL_SECRET is unset)"
fi

usage="$(df -P . | awk 'NR == 2 {gsub(/%/, "", $5); print $5}')"
if [ -z "$usage" ]; then
  echo "FAIL unable to read disk usage" >&2
  failed=1
elif [ "$usage" -ge "$critical_percent" ]; then
  echo "CRITICAL disk usage ${usage}% (threshold ${critical_percent}%)" >&2
  failed=1
elif [ "$usage" -ge "$warn_percent" ]; then
  echo "WARN disk usage ${usage}% (threshold ${warn_percent}%)"
else
  echo "OK   disk usage ${usage}%"
fi
exit "$failed"
