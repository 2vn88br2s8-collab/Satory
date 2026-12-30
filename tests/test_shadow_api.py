from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from satory.shadow_api import COOKIE_NAME, COOKIE_PATH, create_shadow_router
from satory.shadow_redis import ShadowSession, ShadowSessionCapacityError, ShadowSessionError


@dataclass
class FakeBroker:
    token: str = "opaque-shadow-capability"
    available: bool = True
    revoked: list[str] | None = None

    def __post_init__(self):
        self.revoked = []

    def create(self):
        if not self.available:
            raise RedisConnectionError("redis unavailable")
        return self.token, ShadowSession(expires_at=1_800_000_900.0)

    def validate(self, token):
        if not self.available:
            raise RedisConnectionError("redis unavailable")
        if token != self.token:
            raise ShadowSessionError("invalid")
        return ShadowSession(expires_at=1_800_000_900.0)

    def revoke(self, token):
        if not self.available:
            raise RedisConnectionError("redis unavailable")
        self.revoked.append(token)
        return True


def make_client(broker=None, *, allowed_origins=None):
    app = FastAPI()
    app.include_router(
        create_shadow_router(
            broker or FakeBroker(),
            allowed_origins=allowed_origins,
            secure_cookie=True,
        )
    )
    return TestClient(app, base_url="https://satory.example")


def test_create_session_uses_secure_http_only_strict_cookie_and_no_token_body():
    response = make_client().post(
        "/api/v1/shadow/session",
        headers={"Origin": "https://satory.example"},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "created"
    assert "opaque-shadow-capability" not in response.text
    cookie = response.headers["set-cookie"].lower()
    assert COOKIE_NAME in cookie
    assert f"path={COOKIE_PATH}" in cookie
    assert "secure" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert response.headers["cache-control"] == "no-store"


def test_session_status_requires_cookie_and_does_not_cache():
    client = make_client()
    assert client.get("/api/v1/shadow/session").status_code == 401
    client.post(
        "/api/v1/shadow/session",
        headers={"Origin": "https://satory.example"},
    )

    response = client.get("/api/v1/shadow/session")
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert "opaque-shadow-capability" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_invalid_session_cookie_is_cleared():
    client = make_client()
    client.cookies.set(COOKIE_NAME, "invalid-capability", path=COOKIE_PATH, secure=True)

    response = client.get("/api/v1/shadow/session")

    assert response.status_code == 401
    assert "max-age=0" in response.headers["set-cookie"].lower()


def test_session_revoke_removes_broker_capability_and_cookie():
    broker = FakeBroker()
    client = make_client(broker)
    client.post(
        "/api/v1/shadow/session",
        headers={"Origin": "https://satory.example"},
    )

    response = client.delete(
        "/api/v1/shadow/session",
        headers={"Origin": "https://satory.example"},
    )
    assert response.status_code == 204
    assert broker.revoked == [broker.token]
    assert "max-age=0" in response.headers["set-cookie"].lower()


@pytest.mark.parametrize(
    "headers",
    [{}, {"Origin": "https://evil.example"}, {"Origin": "null"}],
)
def test_mutating_session_routes_reject_missing_or_untrusted_origin(headers):
    response = make_client().post("/api/v1/shadow/session", headers=headers)
    assert response.status_code == 403


def test_configured_origins_are_exact_not_suffix_matched():
    client = make_client(allowed_origins={"https://satory.example"})
    response = client.post(
        "/api/v1/shadow/session",
        headers={"Origin": "https://satory.example.attacker.test"},
    )
    assert response.status_code == 403


def test_session_creation_fails_closed_when_redis_is_unavailable():
    broker = FakeBroker(available=False)
    response = make_client(broker).post(
        "/api/v1/shadow/session",
        headers={"Origin": "https://satory.example"},
    )
    assert response.status_code == 503
    assert "set-cookie" not in response.headers


def test_session_capacity_is_reported_without_fallback():
    class FullBroker(FakeBroker):
        def create(self):
            raise ShadowSessionCapacityError("full")

    response = make_client(FullBroker()).post(
        "/api/v1/shadow/session",
        headers={"Origin": "https://satory.example"},
    )
    assert response.status_code == 503
