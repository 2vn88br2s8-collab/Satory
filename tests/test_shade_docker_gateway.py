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
        ("POST", f"/containers/{BROWSER_NAME}/exec", f"/containers/{BROWSER_NAME}/exec"),
        ("POST", "/exec/" + "b" * 64 + "/start", "/exec/" + "b" * 64 + "/start"),
        ("GET", "/exec/" + "b" * 64 + "/json", "/exec/" + "b" * 64 + "/json"),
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
        ("PUT", f"/containers/{CONTAINER_ID}/archive?path=%2Fetc%2Fpasswd"),
        ("GET", "/images/json"),
        ("POST", "/exec/abc/start"),
        ("POST", f"/containers/{CONTAINER_ID}/attach"),
        ("POST", "/exec/" + "b" * 64 + "/resize"),
        ("GET", "/containers/json?unexpected=1"),
        ("GET", "/containers/json?" + "&".join(["all=1"] * 17)),
        ("GET", "/containers/json?all=1&all=0"),
        ("GET", "/containers/json?all"),
        ("GET", "/containers/json?all=%ZZ"),
        ("GET", "/containers/json?all=%FF"),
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


@pytest.mark.asyncio
async def test_gateway_client_stream_uses_same_live_fencing_headers():
    import httpx

    from satori.shade_docker_gateway import (
        ShadeDockerGatewayClient,
        shade_docker_fencing_context,
    )

    seen = {}

    async def handler(request):
        seen["path"] = request.url.path
        seen["target"] = request.headers.get("x-shade-docker-target")
        seen["lease"] = request.headers.get("x-shade-controller-lease")
        return httpx.Response(200, content=b"streamed-docker-output")

    client = ShadeDockerGatewayClient(
        "https://shade-gateway.internal", "s" * 48
    )
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://shade-gateway.internal/",
        transport=httpx.MockTransport(handler),
    )

    class Lease:
        lease_value = "fenced-token:11"

    with shade_docker_fencing_context(Lease(), Lease(), "e" * 64):
        async with client.stream(
            "POST", "/v1.45/exec/" + "a" * 64 + "/start", json={"Detach": False}
        ) as response:
            assert await response.aread() == b"streamed-docker-output"

    assert seen == {
        "path": "/v1/engine",
        "target": "/exec/" + "a" * 64 + "/start",
        "lease": "fenced-token:11",
    }
    await client.aclose()


@pytest.mark.asyncio
async def test_pinned_controller_lease_does_not_release_per_request():
    from satori.shadow_redis import PinnedShadeControllerLease

    class Lease:
        lease_value = "controller:7"
        lease_key = "controller-key"
        fencing_token = 7

        def __init__(self):
            self.entered = 0
            self.exited = 0
            self.checked = 0

        async def __aenter__(self):
            self.entered += 1
            return self

        async def __aexit__(self, exc_type, exc, tb):
            self.exited += 1

        async def assert_owned(self):
            self.checked += 1

    lease = Lease()
    pinned = PinnedShadeControllerLease(lease)
    async with pinned as current:
        await current.assert_owned()
        assert current.lease_value == "controller:7"
    assert lease.entered == 0
    assert lease.exited == 0
    # Entering the pinned view checks the process lease; the explicit call checks again.
    assert lease.checked == 2


@pytest.mark.parametrize(
    ("labels", "digest", "expected"),
    [
        (
            {"io.satori.shade.managed": "true", "io.satori.shade.session": "a" * 64},
            "a" * 64,
            True,
        ),
        (
            {"io.satori.shade.managed": "true", "io.satori.shade.session": "b" * 64},
            "a" * 64,
            False,
        ),
        (
            {"io.satori.shade.managed": "false", "io.satori.shade.session": "a" * 64},
            "a" * 64,
            False,
        ),
        ([], "a" * 64, False),
        (None, "a" * 64, False),
    ],
)
def test_gateway_resource_labels_are_bound_to_exact_session(labels, digest, expected):
    from satori.shade_docker_gateway import _owned_session_labels

    assert _owned_session_labels(labels, digest) is expected


@pytest.mark.asyncio
async def test_browser_gateway_client_forwards_controller_and_session_epochs():
    import httpx

    from satori.shade_docker_gateway import (
        ShadeDockerGatewayClient,
        shade_docker_session_context,
    )

    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = await request.aread()
        return httpx.Response(200, json={"targetId": "tab-1"})

    client = ShadeDockerGatewayClient(
        "https://shade-gateway.internal", "g" * 48
    )
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://shade-gateway.internal/",
        transport=httpx.MockTransport(handler),
    )

    class Lease:
        def __init__(self, value):
            self.lease_value = value

    with shade_docker_session_context(
        Lease("controller-process-epoch:12"),
        Lease("session-capability-epoch:8"),
        "e" * 64,
    ):
        result = await client.browser_relay(
            "a" * 64, "GET", "/internal/v1/browser/tabs"
        )

    assert result == {"targetId": "tab-1"}
    assert seen["url"] == "https://shade-gateway.internal/v1/browser/relay"
    assert seen["headers"]["x-shade-controller-lease"] == "controller-process-epoch:12"
    assert seen["headers"]["x-shade-session-lease"] == "session-capability-epoch:8"
    assert seen["headers"]["x-shade-session-digest"] == "e" * 64
    assert seen["headers"]["x-shade-gateway-token"] == "g" * 48
    await client.aclose()


@pytest.mark.asyncio
async def test_browser_gateway_client_fails_closed_without_dual_lease_context():
    from satori.shade_docker_gateway import ShadeDockerGatewayClient

    client = ShadeDockerGatewayClient(
        "https://shade-gateway.internal", "g" * 48
    )
    with pytest.raises(RuntimeError, match="active session fencing context"):
        await client.browser_relay(
            "a" * 64, "GET", "/internal/v1/browser/tabs"
        )
    await client.aclose()


def test_gateway_inventory_filters_other_sessions_and_malformed_entries():
    from satori.shade_docker_gateway import _filter_owned_listing

    own = {
        "Id": "a" * 64,
        "Labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": "a" * 64,
        },
    }
    other = {
        "Id": "b" * 64,
        "Labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": "b" * 64,
        },
    }
    unmanaged = {"Id": "c" * 64, "Labels": {}}

    assert _filter_owned_listing([own, other, unmanaged, None], "a" * 64) == [own]
    with pytest.raises(ValueError, match="not an array"):
        _filter_owned_listing({"Id": "unexpected"}, "a" * 64)


@pytest.mark.parametrize("method", [None, [], {}, 123, "PATCH", "GET"])
def test_browser_gateway_method_validation_is_type_safe(method):
    from satori.shade_docker_gateway import _browser_relay_method_allowed

    assert _browser_relay_method_allowed(method) is (method in {"GET", "POST", "DELETE"}
        if isinstance(method, str) else False)


@pytest.mark.parametrize(
    ("max_request_bytes", "max_response_bytes"),
    [
        (0, 1024),
        (17 * 1024 * 1024, 1024),
        (1024, 0),
        (1024, 65 * 1024 * 1024),
    ],
)
def test_gateway_rejects_unbounded_or_tiny_size_configuration(
    max_request_bytes, max_response_bytes
):
    from satori.shade_docker_gateway import (
        GatewayConfigError,
        create_shade_docker_gateway_app,
    )

    with pytest.raises(GatewayConfigError, match="size limit"):
        create_shade_docker_gateway_app(
            "redis://localhost:6379/0",
            shared_secret="g" * 48,
            max_request_bytes=max_request_bytes,
            max_response_bytes=max_response_bytes,
        )


def test_gateway_process_allows_http_only_outside_production(monkeypatch):
    import sys
    from types import SimpleNamespace

    import satori.shade_docker_gateway as gateway

    calls = []
    monkeypatch.setenv("SATORI_SHADE_REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_SECRET", "g" * 48)
    monkeypatch.setenv("SATORI_ENVIRONMENT", "development")
    for key in (
        "SATORI_SHADE_GATEWAY_TLS_CERT",
        "SATORI_SHADE_GATEWAY_TLS_KEY",
        "SATORI_SHADE_GATEWAY_CLIENT_CA",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(gateway, "create_shade_docker_gateway_app", lambda *a, **k: "app")
    monkeypatch.setitem(
        sys.modules,
        "uvicorn",
        SimpleNamespace(run=lambda *a, **k: calls.append((a, k))),
    )

    gateway.main()

    assert calls[0][0] == ("app",)
    assert not any(key.startswith("ssl_") for key in calls[0][1])


def test_production_gateway_process_refuses_to_start_without_mtls(monkeypatch):
    import sys
    from types import SimpleNamespace

    import satori.shade_docker_gateway as gateway

    monkeypatch.setenv("SATORI_SHADE_REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_SECRET", "g" * 48)
    monkeypatch.setenv("SATORI_ENVIRONMENT", "production")
    for key in (
        "SATORI_SHADE_GATEWAY_TLS_CERT",
        "SATORI_SHADE_GATEWAY_TLS_KEY",
        "SATORI_SHADE_GATEWAY_CLIENT_CA",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(gateway, "create_shade_docker_gateway_app", lambda *a, **k: "app")
    monkeypatch.setitem(
        sys.modules,
        "uvicorn",
        SimpleNamespace(run=lambda *a, **k: pytest.fail("uvicorn must not start")),
    )

    with pytest.raises(gateway.GatewayConfigError, match="requires mutual TLS"):
        gateway.main()


@pytest.mark.parametrize(
    ("name", "labels", "expected"),
    [
        (
            "/satori-shade-browser-" + "a" * 24,
            {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": "a" * 64,
                "io.satori.shade.kind": "browser",
                "io.satori.shade.expires-at": "1798761600",
            },
            True,
        ),
        (
            "/unrelated-container",
            {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": "a" * 64,
                "io.satori.shade.kind": "browser",
                "io.satori.shade.expires-at": "1798761600",
            },
            False,
        ),
        (
            "/satori-shade-browser-" + "a" * 24,
            {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": "b" * 64,
                "io.satori.shade.kind": "browser",
                "io.satori.shade.expires-at": "1798761600",
            },
            False,
        ),
        (
            "/satori-shade-tor-" + "a" * 24,
            {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": "a" * 64,
                "io.satori.shade.kind": "gateway",
                "io.satori.shade.expires-at": "1798761600",
            },
            False,
        ),
    ],
)
def test_browser_container_ownership_requires_exact_name_and_session_labels(
    name, labels, expected
):
    from satori.shade_docker_gateway import _browser_container_owned_by_session

    assert _browser_container_owned_by_session(
        {"Name": name, "Config": {"Labels": labels}}, "a" * 64
    ) is expected


@pytest.mark.parametrize(
    ("kind", "name", "image", "expected"),
    [
        ("browser", "/satori-shade-browser-" + "a" * 24, "browser@sha256:" + "b" * 64, True),
        ("gateway", "/satori-shade-tor-" + "a" * 24, "tor@sha256:" + "c" * 64, True),
        ("browser", "/satori-shade-browser-" + "a" * 24, "browser:mutable", False),
        ("gateway", "/satori-shade-browser-" + "a" * 24, "tor@sha256:" + "c" * 64, False),
    ],
)
def test_gateway_inspected_container_must_match_role_name_and_image(
    kind, name, image, expected
):
    from satori.shade_docker_gateway import _container_matches_session_policy

    digest = "a" * 64
    inspected = {
        "Name": name,
        "Config": {
            "Image": image,
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.kind": kind,
                "io.satori.shade.expires-at": "1798761600",
            },
        },
    }
    assert _container_matches_session_policy(
        inspected,
        digest,
        browser_image="browser@sha256:" + "b" * 64,
        gateway_image="tor@sha256:" + "c" * 64,
    ) is expected

def _valid_shade_create_payload(role: str, digest: str) -> tuple[str, dict]:
    suffix = digest[:24]
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1798761600",
        "io.satori.shade.kind": role,
    }
    if role == "browser":
        name = f"satori-shade-browser-{suffix}"
        payload = {
            "Image": "satori-shade-browser@sha256:" + "a" * 64,
            "Env": [
                "SHADE_BROWSER_CONTROL_TOKEN_FILE=/run/shade/control.token",
                "HTTP_PROXY=socks5h://shade-tor:9050",
                "HTTPS_PROXY=socks5h://shade-tor:9050",
                "ALL_PROXY=socks5h://shade-tor:9050",
                "http_proxy=socks5h://shade-tor:9050",
                "https_proxy=socks5h://shade-tor:9050",
                "all_proxy=socks5h://shade-tor:9050",
                "NO_PROXY=127.0.0.1,localhost,shade-tor",
                "no_proxy=127.0.0.1,localhost,shade-tor",
            ],
            "Labels": labels,
            "HostConfig": {
                "NetworkMode": f"satori-shade-net-{suffix}",
                "ReadonlyRootfs": True, "Privileged": False, "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"], "Memory": 1_073_741_824,
                "MemorySwap": 1_073_741_824, "NanoCpus": 1_000_000_000,
                "PidsLimit": 256, "Init": True, "RestartPolicy": {"Name": "no"},
                "Tmpfs": {
                    "/tmp": "rw,noexec,nosuid,size=128m,mode=1777",
                    "/run": "rw,noexec,nosuid,size=32m,mode=0755",
                    "/run/shade": "rw,noexec,nosuid,size=1m,mode=0700,uid=10001,gid=10001",
                    "/home/shade": "rw,noexec,nosuid,size=128m,mode=0700,uid=10001,gid=10001",
                },
                "Binds": [], "PortBindings": {}, "PublishAllPorts": False,
                "ReadonlyPaths": ["/proc/bus", "/proc/fs", "/proc/irq", "/proc/sys"],
                "MaskedPaths": ["/proc/kcore", "/proc/keys", "/proc/timer_list"],
            },
        }
    else:
        name = f"satori-shade-tor-{suffix}"
        payload = {
            "Image": "satori-shade-tor@sha256:" + "b" * 64,
            "Env": [
                "SHADE_SESSION_CIDR=172.30.0.0/28",
                "SHADE_TOR_TRANSPORT=direct",
                "SHADE_BRIDGE_FILE=/run/shade/bridges",
            ],
            "Labels": labels,
            "ExposedPorts": {"9050/tcp": {}},
            "HostConfig": {
                "NetworkMode": f"satori-shade-egress-{suffix}",
                "ReadonlyRootfs": True, "Privileged": False, "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"], "Memory": 536_870_912,
                "MemorySwap": 536_870_912, "PidsLimit": 128, "Init": True,
                "RestartPolicy": {"Name": "no"},
                "Tmpfs": {
                    "/tmp": "rw,noexec,nosuid,size=64m,mode=1777",
                    "/run/shade": "rw,noexec,nosuid,size=1m,mode=0755",
                },
                "Binds": [], "PortBindings": {}, "PublishAllPorts": False,
            },
        }
    return name, payload


@pytest.mark.parametrize("role", ["browser", "gateway"])
def test_gateway_accepts_only_the_pinned_shade_container_sandbox(role):
    from satori.shade_docker_gateway import _valid_container_create_payload

    digest = "c" * 64
    name, payload = _valid_shade_create_payload(role, digest)
    assert _valid_container_create_payload(
        payload, session_digest=digest, name=name,
        browser_image="satori-shade-browser@sha256:" + "a" * 64,
        gateway_image="satori-shade-tor@sha256:" + "b" * 64,
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p["HostConfig"].update({"Privileged": True}),
        lambda p: p["HostConfig"].update({"Binds": ["/:/host:rw"]}),
        lambda p: p["HostConfig"].update({"PidMode": "host"}),
        lambda p: p["HostConfig"].update({"Devices": [{"PathOnHost": "/dev/kvm"}]}),
        lambda p: p["HostConfig"].update({"NetworkMode": "host"}),
        lambda p: p["HostConfig"].update({"SecurityOpt": []}),
        lambda p: p.update({"Image": "attacker/image:latest"}),
        lambda p: p.update({"Volumes": {"/host": {}}}),
        lambda p: p["Labels"].update({"io.satori.shade.expires-at": "not-a-time"}),
    ],
)
def test_gateway_rejects_container_sandbox_escape_payloads(mutate):
    from copy import deepcopy

    from satori.shade_docker_gateway import _valid_container_create_payload

    digest = "c" * 64
    name, payload = _valid_shade_create_payload("browser", digest)
    payload = deepcopy(payload)
    mutate(payload)
    assert not _valid_container_create_payload(
        payload, session_digest=digest, name=name,
        browser_image="satori-shade-browser@sha256:" + "a" * 64,
        gateway_image="satori-shade-tor@sha256:" + "b" * 64,
    )


def test_gateway_rejects_unconfigured_container_images():
    from satori.shade_docker_gateway import _valid_container_create_payload

    digest = "c" * 64
    name, payload = _valid_shade_create_payload("browser", digest)
    assert not _valid_container_create_payload(
        payload, session_digest=digest, name=name,
        browser_image=None, gateway_image=None,
    )


def _valid_shade_network_payload(role: str, digest: str) -> dict:
    suffix = digest[:24]
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1798761600",
        "io.satori.shade.kind": role,
    }
    payload = {
        "Name": f"satori-shade-{'net' if role == 'session' else 'egress'}-{suffix}",
        "CheckDuplicate": True,
        "Driver": "bridge",
        "Internal": role == "session",
        "Attachable": False,
        "EnableIPv6": False,
        "Labels": labels,
    }
    if role == "session":
        payload["IPAM"] = {
            "Driver": "default", "Config": [{"Subnet": "172.30.0.0/28"}]
        }
    return payload


@pytest.mark.parametrize("role", ["session", "egress"])
def test_gateway_accepts_only_expected_shade_bridge_networks(role):
    from satori.shade_docker_gateway import _valid_network_create_payload

    digest = "d" * 64
    payload = _valid_shade_network_payload(role, digest)
    assert _valid_network_create_payload(payload, session_digest=digest)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update({"Driver": "host"}),
        lambda p: p.update({"Internal": False}),
        lambda p: p.update({"Attachable": True}),
        lambda p: p.update({"EnableIPv6": True}),
        lambda p: p.update({"Options": {"com.docker.network.bridge.name": "docker0"}}),
        lambda p: p.update({"Ingress": True}),
        lambda p: p["Labels"].update({"io.satori.shade.kind": "egress"}),
        lambda p: p["IPAM"].update({"Options": {"driver": "evil"}}),
        lambda p: p["IPAM"]["Config"][0].update({"Gateway": "172.30.0.1"}),
        lambda p: p["IPAM"]["Config"][0].update({"Subnet": "0.0.0.0/0"}),
    ],
)
def test_gateway_rejects_network_driver_and_ipam_escape_payloads(mutate):
    from copy import deepcopy

    from satori.shade_docker_gateway import _valid_network_create_payload

    digest = "d" * 64
    payload = deepcopy(_valid_shade_network_payload("session", digest))
    mutate(payload)
    assert not _valid_network_create_payload(payload, session_digest=digest)


@pytest.mark.parametrize(
    ("network_ref", "payload", "expected"),
    [
        (
            f"satori-shade-net-{'d' * 24}",
            {"Container": f"satori-shade-tor-{'d' * 24}",
             "EndpointConfig": {"Aliases": ["shade-tor"]}},
            True,
        ),
        (
            f"satori-shade-net-{'d' * 24}",
            {"Container": f"satori-shade-browser-{'d' * 24}",
             "EndpointConfig": {"Aliases": ["shade-tor"]}},
            False,
        ),
        (
            f"satori-shade-net-{'d' * 24}",
            {"Container": f"satori-shade-tor-{'d' * 24}",
             "EndpointConfig": {"Aliases": ["other"]}},
            False,
        ),
        (
            "other-network",
            {"Container": f"satori-shade-tor-{'d' * 24}",
             "EndpointConfig": {"Aliases": ["shade-tor"]}},
            False,
        ),
        (
            f"satori-shade-net-{'d' * 24}",
            {"Container": f"satori-shade-tor-{'d' * 24}",
             "EndpointConfig": {"Aliases": ["shade-tor"]}, "Links": ["host"]},
            False,
        ),
    ],
)
def test_gateway_only_connects_session_tor_to_private_browser_network(
    network_ref, payload, expected
):
    from satori.shade_docker_gateway import _valid_network_attachment

    assert _valid_network_attachment(
        network_ref, payload, session_digest="d" * 64
    ) is expected


@pytest.mark.parametrize(
    ("deadline", "now", "expected"),
    [(12.5, 10.0, 2.5), (10.001, 10.0, 0.001)],
)
def test_gateway_operation_budget_uses_one_absolute_deadline(deadline, now, expected):
    from satori.shade_docker_gateway import _remaining_operation_time

    assert _remaining_operation_time(deadline, now=now) == pytest.approx(expected)


def test_gateway_operation_budget_rejects_expired_deadline():
    from satori.shade_docker_gateway import _remaining_operation_time

    with pytest.raises(TimeoutError, match="deadline exceeded"):
        _remaining_operation_time(10.0, now=10.0)


@pytest.mark.parametrize(
    "cidr",
    [
        "999.999.999.999/28",
        "172.31.0.0/28",
        "172.30.0.1/28",
        "10.0.0.0/28",
        "172.30.0.0/24",
    ],
)
def test_gateway_rejects_invalid_or_out_of_pool_tor_session_cidr(cidr):
    from copy import deepcopy

    from satori.shade_docker_gateway import _valid_container_create_payload

    digest = "c" * 64
    name, payload = _valid_shade_create_payload("gateway", digest)
    payload = deepcopy(payload)
    payload["Env"][0] = f"SHADE_SESSION_CIDR={cidr}"
    assert not _valid_container_create_payload(
        payload, session_digest=digest, name=name,
        browser_image="satori-shade-browser@sha256:" + "a" * 64,
        gateway_image="satori-shade-tor@sha256:" + "b" * 64,
    )


def test_production_gateway_requires_digest_pinned_shade_images(monkeypatch):
    import sys
    from types import SimpleNamespace

    import satori.shade_docker_gateway as gateway

    monkeypatch.setenv("SATORI_SHADE_REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_SECRET", "g" * 48)
    monkeypatch.setenv("SATORI_ENVIRONMENT", "production")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_TLS_CERT", "/tls/server.crt")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_TLS_KEY", "/tls/server.key")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_CLIENT_CA", "/tls/client-ca.crt")
    monkeypatch.setenv("SATORI_SHADE_RUNTIME_BROWSER_IMAGE", "satori-shade-browser:latest")
    monkeypatch.setenv("SATORI_SHADE_RUNTIME_GATEWAY_IMAGE", "satori-shade-tor:latest")
    monkeypatch.setattr(
        gateway, "create_shade_docker_gateway_app", lambda *a, **k: "app"
    )
    monkeypatch.setitem(
        sys.modules,
        "uvicorn",
        SimpleNamespace(run=lambda *a, **k: pytest.fail("uvicorn must not start")),
    )

    with pytest.raises(gateway.GatewayConfigError, match="pinned by sha256 digest"):
        gateway.main()


def test_production_gateway_rejects_whitespace_in_digest_pinned_image(monkeypatch):
    import sys
    from types import SimpleNamespace

    import satori.shade_docker_gateway as gateway

    monkeypatch.setenv("SATORI_SHADE_REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_SECRET", "g" * 48)
    monkeypatch.setenv("SATORI_ENVIRONMENT", "production")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_TLS_CERT", "/tls/server.crt")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_TLS_KEY", "/tls/server.key")
    monkeypatch.setenv("SATORI_SHADE_GATEWAY_CLIENT_CA", "/tls/client-ca.crt")
    monkeypatch.setenv(
        "SATORI_SHADE_RUNTIME_BROWSER_IMAGE",
        "satori shade-browser@sha256:" + "a" * 64,
    )
    monkeypatch.setenv(
        "SATORI_SHADE_RUNTIME_GATEWAY_IMAGE",
        "satori-shade-tor@sha256:" + "b" * 64,
    )
    monkeypatch.setattr(
        gateway, "create_shade_docker_gateway_app", lambda *a, **k: "app"
    )
    monkeypatch.setitem(
        sys.modules,
        "uvicorn",
        SimpleNamespace(run=lambda *a, **k: pytest.fail("uvicorn must not start")),
    )

    with pytest.raises(gateway.GatewayConfigError, match="pinned by sha256 digest"):
        gateway.main()


def test_gateway_requires_tor_firewall_cidr_to_match_actual_session_network():
    from copy import deepcopy

    from satori.shade_docker_gateway import _gateway_cidr_matches_session_network

    digest = "e" * 64
    name, payload = _valid_shade_create_payload("gateway", digest)
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1798761600",
        "io.satori.shade.kind": "session",
    }
    network = {
        "Name": f"satori-shade-net-{digest[:24]}",
        "Driver": "bridge",
        "Internal": True,
        "Attachable": False,
        "EnableIPv6": False,
        "Labels": labels,
        "IPAM": {
            "Driver": "default",
            "Config": [{"Subnet": "172.30.0.0/28", "Gateway": "172.30.0.1"}],
        },
    }
    assert _gateway_cidr_matches_session_network(
        payload, network, session_digest=digest
    )

    mismatched = deepcopy(payload)
    mismatched["Env"][0] = "SHADE_SESSION_CIDR=172.30.0.16/28"
    assert not _gateway_cidr_matches_session_network(
        mismatched, network, session_digest=digest
    )

    wrong_network = deepcopy(network)
    wrong_network["Name"] = f"satori-shade-net-{'f' * 24}"
    assert not _gateway_cidr_matches_session_network(
        payload, wrong_network, session_digest=digest
    )

    ambiguous_ipam = deepcopy(network)
    ambiguous_ipam["IPAM"]["Config"].append({"Subnet": "172.30.0.16/28"})
    assert not _gateway_cidr_matches_session_network(
        payload, ambiguous_ipam, session_digest=digest
    )


def _valid_shade_network_inspection(role: str, digest: str) -> dict:
    network = _valid_shade_network_payload(role, digest)
    inspected = {
        "Name": network["Name"],
        "Driver": network["Driver"],
        "Internal": network["Internal"],
        "Attachable": network["Attachable"],
        "EnableIPv6": network["EnableIPv6"],
        "Labels": network["Labels"],
    }
    if role == "session":
        inspected["IPAM"] = {
            "Driver": "default",
            "Config": [{"Subnet": "172.30.0.0/28", "Gateway": "172.30.0.1"}],
        }
    else:
        inspected["IPAM"] = {"Driver": "default", "Config": []}
    return inspected


@pytest.mark.parametrize("role", ["session", "egress"])
def test_gateway_accepts_only_inspected_session_network_policy(role):
    from copy import deepcopy

    from satori.shade_docker_gateway import _gateway_network_matches_session_policy

    digest = "f" * 64
    network = _valid_shade_network_inspection(role, digest)
    assert _gateway_network_matches_session_policy(
        network, session_digest=digest, kind=role
    )
    for field, value in (
        ("Driver", "host"),
        ("Internal", role == "egress"),
        ("Attachable", True),
        ("EnableIPv6", True),
    ):
        changed = deepcopy(network)
        changed[field] = value
        assert not _gateway_network_matches_session_policy(
            changed, session_digest=digest, kind=role
        )
    changed = deepcopy(network)
    changed["Labels"]["io.satori.shade.kind"] = "other"
    assert not _gateway_network_matches_session_policy(
        changed, session_digest=digest, kind=role
    )


@pytest.mark.parametrize("role", ["session", "egress"])
def test_gateway_rejects_inspected_network_with_non_default_ipam_driver(role):
    from copy import deepcopy

    from satori.shade_docker_gateway import _gateway_network_matches_session_policy

    digest = "f" * 64
    network = _valid_shade_network_inspection(role, digest)
    network = deepcopy(network)
    network["IPAM"]["Driver"] = "untrusted-driver"
    assert not _gateway_network_matches_session_policy(
        network, session_digest=digest, kind=role
    )


def test_gateway_rejects_egress_network_with_unexpected_ipam_subnet():
    from copy import deepcopy

    from satori.shade_docker_gateway import _gateway_network_matches_session_policy

    digest = "f" * 64
    network = deepcopy(_valid_shade_network_inspection("egress", digest))
    network["IPAM"]["Config"] = [{"Subnet": "0.0.0.0/0"}]
    assert not _gateway_network_matches_session_policy(
        network, session_digest=digest, kind="egress"
    )

@pytest.mark.parametrize(
    ("role", "mutate"),
    [
        (
            "session",
            lambda network: network["IPAM"]["Config"][0].update(
                {"IPRange": "172.30.0.0/29"}
            ),
        ),
        (
            "session",
            lambda network: network["IPAM"]["Config"][0].update(
                {"AuxiliaryAddresses": {"reserved": "172.30.0.2"}}
            ),
        ),
        (
            "egress",
            lambda network: network["IPAM"].update(
                {"Options": {"driver-option": "unexpected"}}
            ),
        ),
    ],
)
def test_gateway_rejects_unapproved_inspected_ipam_options(role, mutate):
    from copy import deepcopy

    from satori.shade_docker_gateway import _gateway_network_matches_session_policy

    digest = "f" * 64
    network = deepcopy(_valid_shade_network_inspection(role, digest))
    mutate(network)
    assert not _gateway_network_matches_session_policy(
        network, session_digest=digest, kind=role
    )


def test_gateway_accepts_docker_default_null_ipam_options():
    from copy import deepcopy

    from satori.shade_docker_gateway import _gateway_network_matches_session_policy

    digest = "f" * 64
    network = deepcopy(_valid_shade_network_inspection("session", digest))
    network["IPAM"]["Options"] = None
    assert _gateway_network_matches_session_policy(
        network, session_digest=digest, kind="session"
    )


def test_gateway_rejects_session_network_with_invalid_inspected_ipam():
    from copy import deepcopy

    from satori.shade_docker_gateway import _gateway_network_matches_session_policy

    digest = "f" * 64
    network = _valid_shade_network_inspection("session", digest)
    for subnet in ("172.30.0.1/28", "172.31.0.0/28", "172.30.0.0/24", "0.0.0.0/0"):
        changed = deepcopy(network)
        changed["IPAM"]["Config"][0]["Subnet"] = subnet
        assert not _gateway_network_matches_session_policy(
            changed, session_digest=digest, kind="session"
        )
    changed = deepcopy(network)
    changed["IPAM"]["Config"].append({"Subnet": "172.30.0.16/28"})
    assert not _gateway_network_matches_session_policy(
        changed, session_digest=digest, kind="session"
    )



@pytest.mark.parametrize(
    ("value", "maximum", "expected"),
    [
        (None, 1024, False),
        ("0", 1024, False),
        ("1024", 1024, False),
        ("1025", 1024, True),
        ("99999999999999999999", 1024, True),
    ],
)
def test_gateway_parses_upstream_content_length_with_a_strict_limit(
    value, maximum, expected
):
    from satori.shade_docker_gateway import _content_length_exceeds_limit

    assert _content_length_exceeds_limit(value, maximum) is expected


@pytest.mark.parametrize("value", ["", "-1", "+1", "1.0", "1, 2", "999999999999999999999"])
def test_gateway_rejects_malformed_or_ambiguous_upstream_content_length(value):
    from satori.shade_docker_gateway import _content_length_exceeds_limit

    with pytest.raises(ValueError, match="content length is invalid"):
        _content_length_exceeds_limit(value, 1024)



@pytest.mark.asyncio
async def test_gateway_stream_release_runs_when_upstream_close_fails():
    from satori.shade_docker_gateway import _close_upstream_and_release

    class Upstream:
        async def aclose(self):
            raise RuntimeError("upstream close failed")

    class RedisStub:
        def __init__(self):
            self.calls = []

        async def eval(self, *args):
            self.calls.append(args)
            return 1

    redis = RedisStub()
    with pytest.raises(RuntimeError, match="upstream close failed"):
        await _close_upstream_and_release(
            Upstream(), redis, "controller-active", "session-active", "operation-1"
        )

    assert len(redis.calls) == 1
    assert redis.calls[0][1:] == (
        2, "controller-active", "session-active", "operation-1"
    )


@pytest.mark.asyncio
async def test_gateway_stream_release_failure_is_not_silently_swallowed():
    from satori.shade_docker_gateway import _close_upstream_and_release

    class Upstream:
        async def aclose(self):
            return None

    class RedisStub:
        async def eval(self, *args):
            raise ConnectionError("redis unavailable")

    with pytest.raises(ConnectionError, match="redis unavailable"):
        await _close_upstream_and_release(
            Upstream(), RedisStub(), "controller-active", "session-active", "operation-2"
        )


def test_gateway_operation_admission_prunes_expired_entries_and_rejects_reused_ids():
    from satori.shade_docker_gateway import _OPERATION_BEGIN

    assert _OPERATION_BEGIN.count("ZREMRANGEBYSCORE") == 1
    assert _OPERATION_BEGIN.count("ZSCORE") == 1
    assert _OPERATION_BEGIN.count("'NX'") == 2
    assert "KEYS[3]" in _OPERATION_BEGIN and "KEYS[4]" in _OPERATION_BEGIN
    assert "redis.call('ZREM', KEYS[3], ARGV[3])" in _OPERATION_BEGIN


@pytest.mark.parametrize("resource_kind", ["container", "network"])
def test_gateway_system_inventory_exposes_only_strictly_owned_shade_resources(resource_kind):
    from satori.shade_docker_gateway import _filter_managed_listing

    digest = "a" * 64
    if resource_kind == "container":
        valid = {
            "Names": [f"/satori-shade-browser-{digest[:24]}"],
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.kind": "browser",
                "io.satori.shade.expires-at": "1798761600",
            },
        }
        wrong_name = {"Names": ["/unrelated-container"], "Labels": valid["Labels"]}
    else:
        valid = {
            "Name": f"satori-shade-net-{digest[:24]}",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.kind": "session",
                "io.satori.shade.expires-at": "1798761600",
            },
        }
        wrong_name = {"Name": "unrelated-network", "Labels": valid["Labels"]}
    unmanaged = {
        **valid,
        "Labels": {**valid["Labels"], "io.satori.shade.managed": "false"},
    }
    malformed = {
        **valid,
        "Labels": {**valid["Labels"], "io.satori.shade.session": "not-a-digest"},
    }

    assert _filter_managed_listing(
        [valid, unmanaged, {**valid, "Labels": None}], resource_kind=resource_kind
    ) == [valid]
    with pytest.raises(ValueError, match="name violates Shade policy"):
        _filter_managed_listing([wrong_name], resource_kind=resource_kind)
    with pytest.raises(ValueError, match="malformed Shade labels"):
        _filter_managed_listing([malformed], resource_kind=resource_kind)
    with pytest.raises(ValueError, match="invalid row"):
        _filter_managed_listing(["invalid"], resource_kind=resource_kind)


def test_gateway_system_inventory_rejects_unknown_resource_kind():
    from satori.shade_docker_gateway import _filter_managed_listing

    with pytest.raises(ValueError, match="inventory is invalid"):
        _filter_managed_listing([], resource_kind="anything")


@pytest.mark.parametrize(
    ("method", "path", "digest", "expected"),
    [
        ("GET", "/containers/json", "0" * 64, True),
        ("GET", "/networks", "0" * 64, True),
        ("POST", "/containers/create", "0" * 64, False),
        ("DELETE", "/containers/abcdefabcdef", "0" * 64, False),
        ("POST", "/networks/create", "0" * 64, False),
        ("POST", "/v1/browser/relay", "0" * 64, False),
        ("POST", "/containers/create", "a" * 64, True),
    ],
)
def test_gateway_system_inventory_lease_is_read_only(method, path, digest, expected):
    from satori.shade_docker_gateway import _system_inventory_route_allowed

    assert _system_inventory_route_allowed(method, path, digest) is expected


def test_gateway_system_inventory_filter_rejects_unhashable_resource_kind_label():
    from satori.shade_docker_gateway import _filter_managed_listing

    item = {
        "Names": ["/satori-shade-browser-" + "a" * 24],
        "Labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": "a" * 64,
            "io.satori.shade.kind": ["browser"],
        },
    }
    with pytest.raises(ValueError, match="malformed Shade labels"):
        _filter_managed_listing([item], resource_kind="container")


def test_gateway_operation_active_key_ttl_covers_latest_registered_operation():
    from satori.shade_docker_gateway import _OPERATION_BEGIN

    assert _OPERATION_BEGIN.count("ZREVRANGE") == 1
    assert "tonumber(latest[2]) - now_ms + 30000" in _OPERATION_BEGIN
    assert "tonumber(ARGV[4]) + 30000" not in _OPERATION_BEGIN


@pytest.mark.asyncio
async def test_gateway_request_body_reader_enforces_size_limit():
    from satori.shade_docker_gateway import _read_bounded_request_body

    class Request:
        async def stream(self):
            yield b"abc"
            yield b"de"

    assert await _read_bounded_request_body(
        Request(), maximum=5, timeout_seconds=1
    ) == b"abcde"

    with pytest.raises(HTTPException) as error:
        await _read_bounded_request_body(
            Request(), maximum=4, timeout_seconds=1
        )
    assert error.value.status_code == 413


@pytest.mark.asyncio
async def test_gateway_request_body_reader_enforces_wall_clock_deadline():
    import asyncio

    from satori.shade_docker_gateway import _read_bounded_request_body

    class SlowRequest:
        async def stream(self):
            await asyncio.sleep(0.02)
            yield b"late"

    with pytest.raises(HTTPException) as error:
        await _read_bounded_request_body(
            SlowRequest(), maximum=1024, timeout_seconds=0.001
        )
    assert error.value.status_code == 408
