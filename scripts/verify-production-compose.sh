#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

export SATORI_DOMAIN=production.example.invalid
export SATORI_POSTGRES_ADMIN_USER=satori_admin
export SATORI_POSTGRES_ADMIN_PASSWORD=ci-admin-password-not-for-deployment
export SATORI_POSTGRES_DB=satory
export SATORI_REDIS_PASSWORD=ci-redis-password-not-for-deployment
export REDIS_PASSWORD="$SATORI_REDIS_PASSWORD"
export SATORI_APP_DB_PASSWORD=ci-app-password-not-for-deployment
export SATORI_WORKER_DB_PASSWORD=ci-worker-password-not-for-deployment
export SATORI_DATABASE_URL=postgresql+psycopg://satory_app:ci-app-password-not-for-deployment@db:5432/satory
export SATORI_INGESTION_DATABASE_URL=postgresql+psycopg://satory_worker:ci-worker-password-not-for-deployment@db:5432/satory
export SATORI_MIGRATION_DATABASE_URL=postgresql+psycopg://satory_admin:ci-admin-password-not-for-deployment@db:5432/satory
export SATORI_OIDC_ISSUER=https://identity.example.invalid/
export SATORI_OIDC_AUDIENCE=satori-api
export SATORI_OIDC_JWKS_URL=https://identity.example.invalid/.well-known/jwks.json
export SATORI_AI_CREDENTIALS_ENCRYPTION_KEY=ci-only-placeholder-key-not-for-deployment

docker compose -f compose.yaml -f compose.production.yaml --profile tools config --quiet
docker compose -f compose.yaml -f compose.production.yaml --profile tools config --format json |
  python -c '
import json, sys
config = json.load(sys.stdin)
services = config["services"]
assert set(("db", "redis", "api", "worker", "caddy")) <= set(services)
for name in ("db", "redis", "api"):
    assert not services[name].get("ports"), f"{name} must not publish a host port"
assert services["caddy"]["ports"]
caddyfile_mounts = [mount for mount in services["caddy"]["volumes"] if mount.get("target") == "/etc/caddy/Caddyfile"]
assert len(caddyfile_mounts) == 1 and caddyfile_mounts[0]["source"].endswith("/infra/caddy/Caddyfile")
assert all(port.get("published") in ("80", "443") for port in services["caddy"]["ports"])
assert services["api"]["environment"]["SATORI_ENVIRONMENT"] == "production"
assert services["api"]["environment"]["SATORI_REDIS_URL"].startswith("redis://:ci-redis-password-not-for-deployment@")
redis = services["redis"]
redis_command = redis["command"]
assert redis_command[redis_command.index("--appendonly") + 1] == "yes"
assert redis_command[redis_command.index("--appendfsync") + 1] == "always"
assert redis_command[redis_command.index("--maxmemory-policy") + 1] == "noeviction"
assert redis_command[redis_command.index("--requirepass") + 1] == "ci-redis-password-not-for-deployment"
assert redis["environment"]["REDIS_PASSWORD"] == "ci-redis-password-not-for-deployment"
redis_healthcheck = redis["healthcheck"]["test"][1]
assert "REDISCLI_AUTH=\"$$REDIS_PASSWORD\"" in redis_healthcheck
assert "redis-cli ping" in redis_healthcheck
assert "-a " not in redis_healthcheck
print("production Compose model validated")
'
