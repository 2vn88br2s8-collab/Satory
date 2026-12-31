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
