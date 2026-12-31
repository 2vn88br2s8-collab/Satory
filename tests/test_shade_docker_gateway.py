from __future__ import annotations

import pytest
from fastapi import HTTPException

from satori.shade_docker_gateway import _safe_engine_target


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("POST", "/networks/create", "/networks/create"),
        ("GET", "/containers/json?all=1", "/containers/json?all=1"),\n        ("GET", "/networks?filters=%7B%7D", "/networks?filters=%7B%7D"),
        ("POST", "/containers/create?name=satori-shade-browser-aaaaaaaaaaaaaaaaaaaaaaaa", "/containers/create?name=satori-shade-browser-aaaaaaaaaaaaaaaaaaaaaaaa"),
        ("POST", "/containers/aaaaaaaaaaaaaaaaaaaaaaaa/start", "/containers/aaaaaaaaaaaaaaaaaaaaaaaa/start"),
        ("PUT", "/containers/aaaaaaaaaaaaaaaaaaaaaaaa/archive?path=%2Frun%2Fshade", "/containers/aaaaaaaaaaaaaaaaaaaaaaaa/archive?path=%2Frun%2Fshade"),
        ("DELETE", "/networks/aaaaaaaaaaaaaaaaaaaaaaaa", "/networks/aaaaaaaaaaaaaaaaaaaaaaaa"),\n        ("DELETE", "/networks/satori-shade-net-aaaaaaaaaaaaaaaaaaaaaaaa", "/networks/satori-shade-net-aaaaaaaaaaaaaaaaaaaaaaaa"),\n        ("DELETE", "/containers/satori-shade-browser-aaaaaaaaaaaaaaaaaaaaaaaa", "/containers/satori-shade-browser-aaaaaaaaaaaaaaaaaaaaaaaa"),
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
        ("POST", "/containers/aaaaaaaaaaaaaaaaaaaaaaaa/exec"),
        ("GET", "/containers/json?unexpected=1"),
        ("GET", "/containers/json?all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1&all=1"),
    ],
)
def test_shade_gateway_rejects_routes_outside_allowlist(method, path):
    with pytest.raises(HTTPException):
        _safe_engine_target(method, path)
