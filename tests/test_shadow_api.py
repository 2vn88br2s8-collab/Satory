from dataclasses import dataclass, field

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from satori.shade_control_client import ShadeControlClientError, ShadeControlSession
from satori.shadow_api import (
    COOKIE_NAME,
    COOKIE_PATH,
    LEGACY_COOKIE_NAME,
    create_shade_router,
)
from satori.shadow_redis import ShadowSession, ShadowSessionError


@dataclass
class FakeBroker:
    available: bool = True
    valid_tokens: set[str] = field(default_factory=set)

    def validate(self, token):
        if not self.available:
            raise RedisConnectionError("redis unavailable")
        if token not in self.valid_tokens:
            raise ShadowSessionError("invalid")
        return ShadowSession(expires_at=1_800_000_900.0)


@dataclass
class FakeController:
    fail: bool = False
    created: int = 0
    replaced: list[str] = field(default_factory=list)
    revoked: list[str] = field(default_factory=list)

    async def create(self):
        if self.fail:
            raise ShadeControlClientError("private controller unavailable")
        self.created += 1
        return ShadeControlSession("opaque-shade-capability-" + "x" * 32, 1_800_000_900.0)

    async def replace_identity(self, capability):
        if self.fail:
            raise ShadeControlClientError("private controller unavailable")
        self.replaced.append(capability)
        return ShadeControlSession("rotated-shade-capability-" + "y" * 32, 1_800_000_900.0)

    async def revoke(self, capability):
        if self.fail:
            raise ShadeControlClientError("private controller unavailable")
        self.revoked.append(capability)

    async def browser_tabs(self, capability):
        return {"tabs": [{"id": "tab-12345678", "title": "blank", "url": "about:blank"}]}

    async def browser_create_tab(self, capability):
        return {"id": "tab-12345678"}

    async def browser_navigate(self, capability, target_id, url):
        return {"accepted": True}

    async def browser_screenshot(self, capability, target_id):
        return b"jpeg-data"

    async def browser_input(self, capability, target_id, action):
        return {"accepted": True}

    async def browser_close_tab(self, capability, target_id):
        return {"closed": True}


def make_client(broker=None, controller=None, *, allowed_origins=None):
    app = FastAPI()
    app.include_router(
        create_shade_router(
            broker or FakeBroker(),
            controller or FakeController(),
            allowed_origins=allowed_origins,
            secure_cookie=True,
        )
    )
    return TestClient(app, base_url="https://satori.example")


def test_create_session_uses_private_controller_and_secure_cookie():
    controller = FakeController()
    response = make_client(controller=controller).post(
        "/api/v1/shade/session",
        headers={"Origin": "https://satori.example"},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "created"
    assert "opaque-shade-capability" not in response.text
    assert controller.created == 1
    cookie = response.headers["set-cookie"].lower()
    assert COOKIE_NAME in cookie
    assert f"path={COOKIE_PATH}" in cookie
    assert "secure" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert response.headers["cache-control"] == "no-store"


def test_session_status_uses_redis_validation_and_does_not_cache():
    broker = FakeBroker(valid_tokens={"valid-" + "x" * 32})
    client = make_client(broker=broker)
    client.cookies.set(COOKIE_NAME, "valid-" + "x" * 32, path=COOKIE_PATH, secure=True)

    response = client.get("/api/v1/shade/session")

    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert response.headers["cache-control"] == "no-store"


def test_invalid_session_cookie_is_cleared():
    client = make_client()
    client.cookies.set(COOKIE_NAME, "invalid-capability", path=COOKIE_PATH, secure=True)

    response = client.get("/api/v1/shade/session")

    assert response.status_code == 401
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert response.headers["cache-control"] == "no-store"


def test_identity_replacement_rotates_cookie_only_after_controller_success():
    controller = FakeController()
    client = make_client(controller=controller)
    client.cookies.set(COOKIE_NAME, "old-capability-" + "a" * 32, path=COOKIE_PATH, secure=True)

    response = client.post(
        "/api/v1/shade/session/identity",
        headers={"Origin": "https://satori.example"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "identity_replaced"
    assert controller.replaced == ["old-capability-" + "a" * 32]
    assert "rotated-shade-capability" not in response.text
    assert "rotated-shade-capability" in response.headers["set-cookie"]


def test_identity_replacement_fails_without_changing_cookie():
    controller = FakeController(fail=True)
    client = make_client(controller=controller)
    old = "old-capability-" + "a" * 32
    client.cookies.set(COOKIE_NAME, old, path=COOKIE_PATH, secure=True)

    response = client.post(
        "/api/v1/shade/session/identity",
        headers={"Origin": "https://satori.example"},
    )

    assert response.status_code == 503
    assert COOKIE_NAME not in response.headers.get("set-cookie", "")


def test_session_revoke_calls_private_controller_and_clears_cookie():
    controller = FakeController()
    client = make_client(controller=controller)
    token = "opaque-shade-capability-" + "x" * 32
    client.cookies.set(COOKIE_NAME, token, path=COOKIE_PATH, secure=True)

    response = client.delete(
        "/api/v1/shade/session",
        headers={"Origin": "https://satori.example"},
    )
    assert response.status_code == 204
    assert controller.revoked == [token]
    assert "max-age=0" in response.headers["set-cookie"].lower()


def test_session_revoke_preserves_cookie_when_controller_is_unavailable():
    controller = FakeController(fail=True)
    client = make_client(controller=controller)
    client.cookies.set(
        COOKIE_NAME, "opaque-shade-capability-" + "x" * 32,
        path=COOKIE_PATH, secure=True,
    )

    response = client.delete(
        "/api/v1/shade/session",
        headers={"Origin": "https://satori.example"},
    )

    assert response.status_code == 503
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "headers",
    [{}, {"Origin": "https://evil.example"}, {"Origin": "null"}],
)
def test_mutating_session_routes_reject_missing_or_untrusted_origin(headers):
    response = make_client().post("/api/v1/shade/session", headers=headers)
    assert response.status_code == 403



def test_browser_tabs_requires_valid_session_and_returns_no_store():
    broker = FakeBroker(valid_tokens={"valid-" + "x" * 32})
    client = make_client(broker=broker)
    client.cookies.set(COOKIE_NAME, "valid-" + "x" * 32, path=COOKIE_PATH, secure=True)
    response = client.get("/api/v1/shade/browser/tabs", headers={"Origin": "https://satori.example"})
    assert response.status_code == 200
    assert response.json()["tabs"][0]["id"] == "tab-12345678"
    assert response.headers["cache-control"] == "no-store"


def test_browser_screenshot_is_binary_and_not_cached():
    broker = FakeBroker(valid_tokens={"valid-" + "x" * 32})
    client = make_client(broker=broker)
    client.cookies.set(COOKIE_NAME, "valid-" + "x" * 32, path=COOKIE_PATH, secure=True)
    response = client.post(
        "/api/v1/shade/browser/screenshot",
        json={"target_id": "tab-12345678"},
        headers={"Origin": "https://satori.example"},
    )
    assert response.status_code == 200
    assert response.content == b"jpeg-data"
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"


def test_browser_input_rejects_untrusted_origin():
    broker = FakeBroker(valid_tokens={"valid-" + "x" * 32})
    client = make_client(broker=broker)
    client.cookies.set(COOKIE_NAME, "valid-" + "x" * 32, path=COOKIE_PATH, secure=True)
    response = client.post(
        "/api/v1/shade/browser/input",
        json={"target_id": "tab-12345678", "action": {"kind": "scroll"}},
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403

def test_configured_origins_are_exact_not_suffix_matched():
    client = make_client(allowed_origins={"https://satori.example"})
    response = client.post(
        "/api/v1/shade/session",
        headers={"Origin": "https://satori.example.attacker.test"},
    )
    assert response.status_code == 403


def test_session_creation_fails_closed_when_controller_is_unavailable():
    response = make_client(controller=FakeController(fail=True)).post(
        "/api/v1/shade/session",
        headers={"Origin": "https://satori.example"},
    )
    assert response.status_code == 503
    assert "set-cookie" not in response.headers


def test_session_status_fails_closed_when_redis_is_unavailable():
    client = make_client(broker=FakeBroker(available=False))
    client.cookies.set(COOKIE_NAME, "valid-" + "x" * 32, path=COOKIE_PATH, secure=True)

    response = client.get("/api/v1/shade/session")

    assert response.status_code == 503


def test_identity_replacement_clears_cookie_when_controller_rejects_expired_capability():
    class ExpiredController(FakeController):
        async def replace_identity(self, capability):
            raise ShadeControlClientError(
                "expired", status_code=410
            )

    client = make_client(controller=ExpiredController())
    client.cookies.set(
        COOKIE_NAME, "expired-capability-" + "a" * 32,
        path=COOKIE_PATH, secure=True,
    )

    response = client.post(
        "/api/v1/shade/session/identity",
        headers={"Origin": "https://satori.example"},
    )

    assert response.status_code == 401
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert response.headers["cache-control"] == "no-store"


def test_legacy_satory_cookie_is_migrated_to_satori_cookie():
    token = "legacy-capability-" + "x" * 32
    broker = FakeBroker(valid_tokens={token})
    client = make_client(broker=broker)
    client.cookies.set(
        LEGACY_COOKIE_NAME, token, path=COOKIE_PATH, secure=True
    )

    response = client.get("/api/v1/shade/session")

    assert response.status_code == 200
    cookies = response.headers.get_list("set-cookie")
    assert any(COOKIE_NAME in cookie and "max-age=900" in cookie for cookie in cookies)
    assert any(LEGACY_COOKIE_NAME in cookie and "max-age=0" in cookie for cookie in cookies)


def test_identity_rejects_malformed_cookie_without_contacting_controller():
    controller = FakeController()
    client = make_client(controller=controller)
    client.cookies.set(COOKIE_NAME, "short", path=COOKIE_PATH, secure=True)

    response = client.post(
        "/api/v1/shade/session/identity",
        headers={"Origin": "https://satori.example"},
    )

    assert response.status_code == 401
    assert controller.replaced == []
    assert "max-age=0" in response.headers["set-cookie"].lower()


def test_revoke_clears_malformed_cookie_without_contacting_controller():
    controller = FakeController()
    client = make_client(controller=controller)
    client.cookies.set(COOKIE_NAME, "short", path=COOKIE_PATH, secure=True)

    response = client.delete(
        "/api/v1/shade/session",
        headers={"Origin": "https://satori.example"},
    )

    assert response.status_code == 204
    assert controller.revoked == []
    assert "max-age=0" in response.headers["set-cookie"].lower()
