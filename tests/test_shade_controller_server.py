from types import SimpleNamespace

from fastapi.testclient import TestClient
from pydantic import SecretStr

from satori.shade_controller_server import create_shade_controller_app


class FakeLease:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def assert_owned(self):
        return None


class FakeBroker:
    def __init__(self, *, available=True):
        self.available = available

    def ping(self):
        return self.available

    def controller_lease(self):
        return FakeLease()

    def session_lease_for_digest(self, _digest):
        return FakeLease()

    def is_digest_active(self, _digest):
        return True


class FakeEngine:
    def __init__(self, *, available=True):
        self.available = available

    async def ping(self):
        return self.available

    async def list_managed(self):
        return []

    async def list_managed_networks(self):
        return []


def settings(**overrides):
    values = {
        "redis_url": "redis://redis:6379/0",
        "shade_control_secret": SecretStr("s" * 48),
        "shade_runtime_browser_image": "satori-shade-browser:test",
        "shade_runtime_gateway_image": "satori-shade-tor:test",
        "shade_runtime_max_sessions": 64,
        "shade_docker_socket_path": "/var/run/docker.sock",
        "shade_docker_gateway_url": None,
        "shade_docker_gateway_secret": None,
        "shade_docker_gateway_ca_file": None,
        "shade_docker_gateway_client_cert_file": None,
        "shade_docker_gateway_client_key_file": None,
        "shade_namespace": "default",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_private_controller_app_requires_redis_and_fixed_images():
    import pytest

    with pytest.raises(ValueError, match="shared Redis"):
        create_shade_controller_app(
            settings(redis_url=None), broker=FakeBroker(), engine=FakeEngine()
        )

    with pytest.raises(ValueError, match="fixed browser"):
        create_shade_controller_app(
            settings(shade_runtime_browser_image=None),
            broker=FakeBroker(),
            engine=FakeEngine(),
        )


def test_private_controller_app_exposes_only_health_and_internal_control_routes():
    app = create_shade_controller_app(
        settings(), broker=FakeBroker(), engine=FakeEngine()
    )
    assert app.openapi_url is None
    assert app.docs_url is None
    with TestClient(app) as client:
        assert client.post("/internal/v1/shade/sessions").status_code == 401
        assert client.post(
            "/internal/v1/shade/sessions/identity",
            json={"capability": "c" * 48},
        ).status_code == 401
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_private_controller_readiness_fails_closed_when_redis_is_unavailable():
    app = create_shade_controller_app(
        settings(), broker=FakeBroker(available=False), engine=FakeEngine()
    )
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 503
        assert client.get("/health/live").status_code == 200


def test_private_controller_rejects_unauthenticated_mutation():
    app = create_shade_controller_app(
        settings(), broker=FakeBroker(), engine=FakeEngine()
    )
    with TestClient(app) as client:
        assert client.post("/internal/v1/shade/sessions").status_code == 401


def test_production_controller_requires_immutable_image_digests():
    import pytest

    with pytest.raises(ValueError, match="immutable sha256"):
        create_shade_controller_app(
            settings(environment="production"),
            broker=FakeBroker(),
            engine=FakeEngine(),
        )

    immutable_images = settings(
        environment="production",
        shade_runtime_browser_image="registry.example/shade-browser@sha256:" + "a" * 64,
        shade_runtime_gateway_image="registry.example/shade-tor@sha256:" + "b" * 64,
    )
    with pytest.raises(ValueError, match="requires the Docker fencing gateway"):
        create_shade_controller_app(
            immutable_images, broker=FakeBroker(), engine=FakeEngine(),
        )

    with pytest.raises(ValueError, match="mTLS"):
        create_shade_controller_app(
            settings(
                **{
                    **immutable_images.__dict__,
                    "shade_docker_gateway_url": "https://shade-gateway.internal",
                    "shade_docker_gateway_secret": SecretStr("g" * 48),
                }
            ),
            broker=FakeBroker(), engine=FakeEngine(),
        )

    secure_settings = settings(
        **{
            **immutable_images.__dict__,
            "shade_docker_gateway_url": "https://shade-gateway.internal",
            "shade_docker_gateway_secret": SecretStr("g" * 48),
            "shade_docker_gateway_ca_file": "/run/secrets/gateway-ca.pem",
            "shade_docker_gateway_client_cert_file": "/run/secrets/controller.crt",
            "shade_docker_gateway_client_key_file": "/run/secrets/controller.key",
        }
    )
    app = create_shade_controller_app(
        secure_settings, broker=FakeBroker(), engine=FakeEngine(),
        browser_transport=object(),
    )
    assert app.title == "Satori Shade Private Controller"


def test_private_controller_readiness_fails_closed_when_docker_is_unavailable():
    app = create_shade_controller_app(
        settings(), broker=FakeBroker(), engine=FakeEngine(available=False)
    )
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 503


def test_production_controller_rejects_non_https_gateway_and_malformed_digest():
    import pytest

    valid_images = {
        "shade_runtime_browser_image": "registry.example/shade-browser@sha256:" + "a" * 64,
        "shade_runtime_gateway_image": "registry.example/shade-tor@sha256:" + "b" * 64,
    }
    with pytest.raises(ValueError, match="immutable sha256"):
        create_shade_controller_app(
            settings(
                environment="production",
                **{
                    **valid_images,
                    "shade_runtime_browser_image":
                        "registry.example/shade-browser@sha256:" + "A" * 64,
                },
            ),
            broker=FakeBroker(), engine=FakeEngine(),
        )

    with pytest.raises(ValueError, match="HTTPS Docker gateway"):
        create_shade_controller_app(
            settings(
                environment="production",
                **valid_images,
                shade_docker_gateway_url="http://shade-gateway.internal",
                shade_docker_gateway_secret=SecretStr("g" * 48),
            ),
            broker=FakeBroker(), engine=FakeEngine(),
        )
