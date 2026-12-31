from __future__ import annotations

import pytest
from fastapi import HTTPException

from satori.shade_docker_gateway import _safe_engine_target

CONTAINER_ID = "a" * 24
BROWSER_NAME = f"satori-shade-browser-{CONTAINER_ID}"
NETWORK_NAME = f"satori-shade-net-{CONTAINER_ID}"


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("POST", "/networks/create", "/networks/create"),
        ("GET", "/containers/json?all=1", "/containers/json?all=1"),
        ("GET", "/networks?filters=%7B%7D", "/networks?filters=%7B%7D"),
        (
            "POST",
            f"/containers/create?name={BROWSER_NAME}",
            f"/containers/create?name={BROWSER_NAME}",
        ),
        (
            "POST",
            f"/containers/{CONTAINER_ID}/start",
            f"/containers/{CONTAINER_ID}/start",
        ),
        (
            "PUT",
            f"/containers/{CONTAINER_ID}/archive?path=%2Frun%2Fshade",
            f"/containers/{CONTAINER_ID}/archive?path=%2Frun%2Fshade",
        ),
        (
            "DELETE",
            f"/networks/{CONTAINER_ID}",
            f"/networks/{CONTAINER_ID}",
        ),
        ("DELETE", f"/networks/{NETWORK_NAME}", f"/networks/{NETWORK_NAME}"),
        ("DELETE", f"/containers/{BROWSER_NAME}", f"/containers/{BROWSER_NAME}"),
    ],
)
def test_shade_gateway_allows_required_engine_routes(method, path, expected):
    assert _safe_engine_target(method, path) == expected


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", "/containers/json"),
        ("GET", "http://docker/containers/json"),
        ("GET", "/containers/../images/json"),
        ("GET", "/containers/%2e%2e/images/json"),
        ("GET", "/images/json"),
        ("POST", "/exec/abc/start"),
        ("POST", f"/containers/{CONTAINER_ID}/exec"),
        ("GET", "/containers/json?unexpected=1"),
        ("GET", "/containers/json?" + "&".join(["all=1"] * 17)),
    ],
)
def test_shade_gateway_rejects_routes_outside_allowlist(method, path):
    with pytest.raises(HTTPException):
        _safe_engine_target(method, path)


@pytest.mark.asyncio
async def test_gateway_client_forwards_exact_lease_context_and_docker_target():
    import httpx

    from satori.shade_docker_gateway import (
        ShadeDockerGatewayClient,
        shade_docker_fencing_context,
    )

    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = await request.aread()
        return httpx.Response(201, json={"Id": "a" * 64})

    client = ShadeDockerGatewayClient(
        "https://shade-gateway.internal", "g" * 48, api_version="v1.45"
    )
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://shade-gateway.internal/",
        transport=httpx.MockTransport(handler),
    )

    class Lease:
        def __init__(self, value):
            self.lease_value = value

    with shade_docker_fencing_context(
        Lease("controller-token:4"),
        Lease("session-token:9"),
        "d" * 64,
    ):
        response = await client.request(
            "POST", "/v1.45/networks/create", json={"Name": "shade"}
        )

    assert response.status_code == 201
    assert seen["url"] == "https://shade-gateway.internal/v1/engine"
    assert seen["headers"]["x-shade-docker-target"] == "/networks/create"
    assert seen["headers"]["x-shade-controller-lease"] == "controller-token:4"
    assert seen["headers"]["x-shade-session-lease"] == "session-token:9"
    assert seen["headers"]["x-shade-session-digest"] == "d" * 64
    assert seen["headers"]["x-shade-gateway-token"] == "g" * 48
    assert b'"Name":"shade"' in seen["body"]
    await client.aclose()


@pytest.mark.asyncio
async def test_gateway_client_fails_closed_without_lease_context():
    from satori.shade_docker_gateway import ShadeDockerGatewayClient

    client = ShadeDockerGatewayClient(
        "https://shade-gateway.internal", "g" * 48
    )
    with pytest.raises(RuntimeError, match="active fencing context"):
        await client.request("GET", "/v1.45/containers/json")
    await client.aclose()


def test_gateway_fencing_context_rejects_inactive_or_malformed_lease():
    from satori.shade_docker_gateway import shade_docker_fencing_context

    class Lease:
        lease_value = None

    with pytest.raises(RuntimeError, match="lease is not active"):
        with shade_docker_fencing_context(Lease(), Lease(), "d" * 64):
            pass

    class ActiveLease:
        lease_value = "lease:1"

    with pytest.raises(RuntimeError, match="digest is invalid"):
        with shade_docker_fencing_context(ActiveLease(), ActiveLease(), "invalid"):
            pass
