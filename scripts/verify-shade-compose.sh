#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

export SATORI_SHADE_CONTROL_SECRET=ci-only-shade-controller-secret-0123456789abcdef
export SATORI_SHADE_GATEWAY_SECRET=ci-only-shade-gateway-secret-0123456789abcdef
export SATORI_REDIS_PASSWORD=ci-only-redis-password-0123456789abcdef
export REDIS_PASSWORD="$SATORI_REDIS_PASSWORD"
export SATORI_SHADE_RUNTIME_BROWSER_IMAGE=satori-shade-browser:ci
export SATORI_SHADE_RUNTIME_GATEWAY_IMAGE=satori-shade-tor:ci

docker compose -f compose.yaml -f compose.shade.yaml --profile shade config --quiet
docker compose -f compose.yaml -f compose.shade.yaml --profile shade config --format json |
  python -c '
import json, sys
config = json.load(sys.stdin)
services = config["services"]
assert {"api", "shade-controller", "shade-docker-gateway"} <= set(services)
socket_owners = []
for name, service in services.items():
    mounts = service.get("volumes", [])
    if any(
        mount.get("source") == "/var/run/docker.sock"
        or mount.get("target") == "/var/run/docker.sock"
        for mount in mounts
    ):
        socket_owners.append(name)
assert socket_owners == ["shade-docker-gateway"], (
    f"only shade-docker-gateway may own docker.sock; found {socket_owners}"
)
gateway_networks = set(services["shade-docker-gateway"].get("networks", {}))
api_networks = set(services["api"].get("networks", {}))
controller_networks = set(services["shade-controller"].get("networks", {}))
redis_networks = set(services["redis"].get("networks", {}))
assert gateway_networks == {"shade_gateway"}, (
    f"gateway must be isolated from API/default networks: {gateway_networks}"
)
assert "shade_gateway" not in api_networks, "public API must not reach the Docker gateway"
assert "shade_control" in api_networks, "development API must reach the development controller"
assert controller_networks == {"shade_gateway", "shade_control"}
assert "shade_gateway" in redis_networks, "gateway must reach Redis on its private network"
assert "shade_control" in redis_networks, "controller must reach Redis on its private network"
assert services["shade-controller"]["environment"]["SATORI_SHADE_DOCKER_GATEWAY_URL"] == "http://shade-docker-gateway:8765"
assert services["api"]["environment"]["SATORI_SHADE_CONTROL_URL"] == "http://shade-controller:8081"
for name in ("redis", "shade-controller", "shade-docker-gateway"):
    service = services[name]
    assert service.get("healthcheck", {}).get("test"), f"{name} requires a healthcheck"
    assert service.get("restart") == "unless-stopped", f"{name} requires restart policy"
assert services["shade-controller"]["depends_on"]["shade-docker-gateway"]["condition"] == "service_healthy"
print("Shade Compose socket ownership, network isolation and health supervision validated")
'


# Render the production overlay with synthetic CI-only values. No services are started.
export SATORI_POSTGRES_ADMIN_USER=satori_admin
export SATORI_POSTGRES_ADMIN_PASSWORD=ci-only-admin-password
export SATORI_POSTGRES_DB=satori
export SATORI_APP_DB_PASSWORD=ci-only-app-password
export SATORI_WORKER_DB_PASSWORD=ci-only-worker-password
export SATORI_DATABASE_URL=postgresql+psycopg://satory_app:ci-only-app-password@db:5432/satori
export SATORI_MIGRATION_DATABASE_URL=postgresql+psycopg://satory_admin:ci-only-admin-password@db:5432/satori
export SATORI_INGESTION_DATABASE_URL=postgresql+psycopg://satory_worker:ci-only-worker-password@db:5432/satori
export SATORI_OIDC_ISSUER=https://issuer.example.test/
export SATORI_OIDC_AUDIENCE=satori-ci
export SATORI_OIDC_JWKS_URL=https://issuer.example.test/.well-known/jwks.json
export SATORI_AI_CREDENTIALS_ENCRYPTION_KEY=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=
export SATORI_DOMAIN=satori.example.test
export SATORI_SHADE_TLS_DIR=/tmp/satori-shade-tls
export SATORI_SHADE_RUNTIME_BROWSER_IMAGE="satori-shade-browser@sha256:$(printf 'a%.0s' $(seq 1 64))"
export SATORI_SHADE_RUNTIME_GATEWAY_IMAGE="satori-shade-tor@sha256:$(printf 'b%.0s' $(seq 1 64))"

docker compose \
  -f compose.yaml \
  -f compose.production.yaml \
  -f compose.shade.yaml \
  -f compose.shade.production.yaml \
  --profile shade config --quiet

docker compose \
  -f compose.yaml \
  -f compose.production.yaml \
  -f compose.shade.yaml \
  -f compose.shade.production.yaml \
  --profile shade config --format json |
  python -c '
import json, sys
config = json.load(sys.stdin)
services = config["services"]
gateway = services["shade-docker-gateway"]
controller = services["shade-controller"]
api = services["api"]
socket_owners = [
    name for name, service in services.items()
    if any(
        mount.get("source") == "/var/run/docker.sock"
        or mount.get("target") == "/var/run/docker.sock"
        for mount in service.get("volumes", [])
    )
]
assert socket_owners == ["shade-docker-gateway"], socket_owners
assert gateway["environment"]["SATORI_ENVIRONMENT"] == "production"
assert controller["environment"]["SATORI_ENVIRONMENT"] == "production"
assert controller["environment"]["SATORI_SHADE_DOCKER_GATEWAY_URL"].startswith("https://")
assert gateway["environment"]["SATORI_SHADE_RUNTIME_BROWSER_IMAGE"].endswith("@sha256:" + "a" * 64)
assert gateway["environment"]["SATORI_SHADE_RUNTIME_GATEWAY_IMAGE"].endswith("@sha256:" + "b" * 64)
assert services["redis"]["environment"]["REDIS_PASSWORD"] == "ci-only-redis-password-0123456789abcdef"
redis_healthcheck = services["redis"]["healthcheck"]["test"]
assert "\"$$REDIS_PASSWORD\"" in redis_healthcheck[1], redis_healthcheck
assert "REDISCLI_AUTH=" in redis_healthcheck[1], redis_healthcheck
assert "redis-cli ping" in redis_healthcheck[1], redis_healthcheck
assert "-a " not in redis_healthcheck[1], redis_healthcheck
assert "--requirepass" in services["redis"]["command"]
assert services["redis"]["command"][-1] == "ci-only-redis-password-0123456789abcdef"
assert services["shade-docker-gateway"]["environment"]["SATORI_SHADE_REDIS_URL"].startswith("redis://:ci-only-redis-password-0123456789abcdef@")
assert services["shade-controller"]["environment"]["SATORI_REDIS_URL"].startswith("redis://:ci-only-redis-password-0123456789abcdef@")
assert "SATORI_SHADE_CONTROL_URL" not in services["shade-controller"]["environment"], "controller must not call itself through the API client"
assert api["environment"]["SATORI_SHADE_CONTROL_URL"] == "https://caddy:8443"
assert api["environment"]["SATORI_SHADE_CONTROL_CA_FILE"] == "/run/shade-control-tls/api-server-ca.crt"
assert api["environment"]["SATORI_SHADE_CONTROL_CLIENT_CERT_FILE"] == "/run/shade-control-tls/api-client.crt"
assert api["environment"]["SATORI_SHADE_CONTROL_CLIENT_KEY_FILE"] == "/run/shade-control-tls/api-client.key"
assert "shade_control" not in set(api.get("networks", {}))
assert set(controller.get("networks", {})) == {"shade_control", "shade_gateway"}
assert "shade_control" in set(services["caddy"].get("networks", {}))
assert services["caddy"]["depends_on"]["api"]["condition"] == "service_started"
assert services["caddy"]["environment"]["SATORI_SHADE_CONTROL_CLIENT_CA"] == "/run/shade-control-tls/api-client-ca.crt"
caddyfile_mounts = [mount for mount in services["caddy"]["volumes"] if mount.get("target") == "/etc/caddy/Caddyfile"]
assert len(caddyfile_mounts) == 1 and caddyfile_mounts[0]["source"].endswith("/infra/caddy/Caddyfile.shade")
assert any(mount.get("target") == "/run/shade-control-tls" for mount in api.get("volumes", []))
assert any(mount.get("target") == "/run/shade-control-tls" for mount in services["caddy"].get("volumes", []))
assert "shade_gateway" not in set(api.get("networks", {}))
assert set(gateway.get("networks", {})) == {"shade_gateway"}
print("Shade production API/controller mTLS, gateway mTLS, image pinning and Docker socket boundary rendered correctly")
'
