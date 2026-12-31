from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.testclient import TestClient

from satory.shade_control_api import create_shade_control_router
from satory.shade_controller import ShadeControlledSession
from satory.shade_runtime import ShadeRuntime


@dataclass
class FakeController:
    fail: bool = False

    async def create(self):
        if self.fail:
            raise RuntimeError("must be translated")
        return "opaque-control-capability", controlled()

    async def replace_identity(self, capability):
        assert capability == "old-capability-" + "a" * 32
        return "rotated-control-capability", controlled()

    async def revoke(self, capability):
        assert capability == "old-capability-" + "a" * 32
        return True

    async def browser_tabs(self, capability):
        return {"tabs": []}

    async def browser_create_tab(self, capability):
        return {"id": "abcdef12-3456"}

    async def browser_navigate(self, capability, target_id, url):
        return {"accepted": True}

    async def browser_screenshot(self, capability, target_id):
        return b"jpeg-data"

    async def browser_input(self, capability, target_id, action):
        return {"accepted": True}

    async def browser_close_tab(self, capability, target_id):
        return {"closed": True}


def controlled():
    runtime = ShadeRuntime(
        session_digest="digest", network_name="net", egress_network_name="egress",
        gateway_name="gateway", browser_name="browser",
        subnet="172.30.1.0/28", expires_at=1900.0,
    )
    return ShadeControlledSession(1900.0, runtime)


def make_client(controller=None):
    app = FastAPI()
    app.include_router(
        create_shade_control_router(
            controller or FakeController(), shared_secret="x" * 48
        )
    )
    return TestClient(app)


def test_private_control_api_requires_bearer_secret():
    response = make_client().post("/internal/v1/shade/sessions")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_private_control_api_returns_capability_only_over_no_store_channel():
    response = make_client().post(
        "/internal/v1/shade/sessions",
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 201
    assert response.json()["capability"] == "opaque-control-capability"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


def test_private_control_api_rotates_identity():
    response = make_client().post(
        "/internal/v1/shade/sessions/identity",
        json={"capability": "old-capability-" + "a" * 32},
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 200
    assert response.json()["capability"] == "rotated-control-capability"
    assert response.headers["cache-control"] == "no-store"


def test_private_control_api_revokes_session():
    response = make_client().request(
        "DELETE",
        "/internal/v1/shade/sessions",
        json={"capability": "old-capability-" + "a" * 32},
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 204



def test_private_browser_tabs_require_control_bearer_and_capability():
    client = make_client()
    response = client.post(
        "/internal/v1/shade/browser/tabs",
        json={"capability": "old-capability-" + "a" * 32},
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 200
    assert response.json() == {"tabs": []}
    assert response.headers["cache-control"] == "no-store"


def test_private_browser_screenshot_returns_no_store_jpeg():
    client = make_client()
    response = client.post(
        "/internal/v1/shade/browser/screenshot",
        json={"capability": "old-capability-" + "a" * 32, "target_id": "abcdef12-3456"},
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 200
    assert response.content == b"jpeg-data"
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"

def test_private_control_api_rejects_short_shared_secret():
    import pytest

    with pytest.raises(ValueError):
        create_shade_control_router(FakeController(), shared_secret="short")


def test_private_control_api_rejects_malformed_capability_body():
    response = make_client().post(
        "/internal/v1/shade/sessions/identity",
        json={"capability": "short"},
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 422


def test_private_control_api_marks_expired_capability_gone():
    from satori.shade_controller import ShadeControllerSessionError

    class ExpiredController(FakeController):
        async def replace_identity(self, capability):
            raise ShadeControllerSessionError("expired")

    response = make_client(ExpiredController()).post(
        "/internal/v1/shade/sessions/identity",
        json={"capability": "old-capability-" + "a" * 32},
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 410
    assert response.headers["cache-control"] == "no-store"

def test_private_browser_routes_reject_missing_bearer_secret():
    response = make_client().post(
        "/internal/v1/shade/browser/tabs",
        json={"capability": "old-capability-" + "a" * 32},
    )
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_private_browser_routes_translate_expired_capability():
    from satori.shade_controller import ShadeControllerSessionError

    class ExpiredBrowserController(FakeController):
        async def browser_tabs(self, capability):
            raise ShadeControllerSessionError("expired")

    response = make_client(ExpiredBrowserController()).post(
        "/internal/v1/shade/browser/tabs",
        json={"capability": "old-capability-" + "a" * 32},
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 410
    assert response.headers["cache-control"] == "no-store"


def test_private_browser_navigation_rejects_unknown_payload_fields():
    response = make_client().post(
        "/internal/v1/shade/browser/navigate",
        json={
            "capability": "old-capability-" + "a" * 32,
            "target_id": "abcdef12-3456",
            "url": "http://example.com",
            "extra": "rejected",
        },
        headers={"Authorization": "Bearer " + "x" * 48},
    )
    assert response.status_code == 422
