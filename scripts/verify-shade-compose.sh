#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

export SATORI_SHADE_CONTROL_SECRET=ci-only-shade-controller-secret-0123456789abcdef
export SATORI_SHADE_GATEWAY_SECRET=ci-only-shade-gateway-secret-0123456789abcdef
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
assert {"shade_gateway", "shade_control"} <= controller_networks
assert "shade_gateway" in redis_networks, "gateway must reach Redis on its private network"
assert services["shade-controller"]["environment"]["SATORI_SHADE_DOCKER_GATEWAY_URL"] == "http://shade-docker-gateway:8765"
assert services["api"]["environment"]["SATORI_SHADE_CONTROL_URL"] == "http://shade-controller:8081"
print("Shade Compose socket ownership and network isolation validated")
'
