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
for name in ("api", "shade-controller"):
    mounts = services[name].get("volumes", [])
    assert not any(
        mount.get("source") == "/var/run/docker.sock"
        or mount.get("target") == "/var/run/docker.sock"
        for mount in mounts
    ), f"{name} must not mount the Docker socket"
gateway_mounts = services["shade-docker-gateway"].get("volumes", [])
assert sum(
    mount.get("source") == "/var/run/docker.sock"
    and mount.get("target") == "/var/run/docker.sock"
    for mount in gateway_mounts
) == 1, "only the Docker gateway must own docker.sock"
assert services["shade-controller"]["environment"]["SATORI_SHADE_DOCKER_GATEWAY_URL"] == "http://shade-docker-gateway:8765"
assert services["api"]["environment"]["SATORI_SHADE_CONTROL_URL"] == "http://shade-controller:8081"
print("Shade Compose socket-ownership boundary validated")
'
