from __future__ import annotations

import httpx
import pytest

from satori.shade_docker import DockerEngineError, ShadeDockerEngine


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload

    @property
    def text(self):
        return self._payload if isinstance(self._payload, str) else ""


class FakeClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        self.response = FakeResponse(201, {})

    async def request(self, method, path, json=None):
        self.calls.append((method, path, json))
        return self.response

    async def aclose(self):
        return None


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    return ShadeDockerEngine("/var/run/docker.sock")


@pytest.mark.asyncio
async def test_docker_network_payload_is_internal_for_session(engine):
    await engine.create_network(
        "shade-session", "172.30.1.0/28", {"io.satori.shade.managed": "true"},
        internal=True,
    )
    method, path, payload = engine._client.calls[-1]
    assert method == "POST" and path == "/v1.45/networks/create"
    assert payload["Internal"] is True
    assert payload["IPAM"]["Config"][0]["Subnet"] == "172.30.1.0/28"


@pytest.mark.asyncio
async def test_gateway_is_unpublished_and_receives_only_session_cidr(engine):
    await engine.create_gateway(
        "shade-tor", "satori-shade-tor:test", "shade-egress",
        "172.30.1.0/28", {}, memory_bytes=536_870_912, pids_limit=128,
        transport="direct", bridge_lines=(),
    )
    _, _, payload = engine._client.calls[-1]
    assert payload["Env"] == [
        "SHADE_SESSION_CIDR=172.30.1.0/28",
        "SHADE_TOR_TRANSPORT=direct",
    ]
    assert payload["HostConfig"]["PortBindings"] == {}
    assert payload["HostConfig"]["Binds"] == []
    assert payload["HostConfig"]["ReadonlyRootfs"] is True
    assert payload["HostConfig"]["CapDrop"] == ["ALL"]


@pytest.mark.asyncio
async def test_gateway_receives_bridge_transport_without_publishing_socks(engine):
    bridge = (
        "Bridge obfs4 198.51.100.10:443 "
        "0123456789ABCDEF0123456789ABCDEF01234567 "
        "cert=abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG iat-mode=0"
    )
    await engine.create_gateway(
        "shade-tor-bridge", "satori-shade-tor:test", "shade-egress",
        "172.30.1.0/28", {}, memory_bytes=536_870_912, pids_limit=128,
        transport="obfs4", bridge_lines=(bridge,),
    )
    _, _, payload = engine._client.calls[-1]
    assert "SHADE_TOR_TRANSPORT=obfs4" in payload["Env"]
    assert "SHADE_BRIDGE_LINES=" + bridge in payload["Env"]
    assert payload["HostConfig"]["PortBindings"] == {}


@pytest.mark.asyncio
async def test_browser_is_restricted_to_tor_proxy_and_has_no_host_mounts(engine):
    await engine.create_browser(
        "shade-browser", "satori-shade-browser:test", "shade-session", {},
        memory_bytes=1_073_741_824, nano_cpus=1_000_000_000, pids_limit=256,
    )
    _, _, payload = engine._client.calls[-1]
    assert "ALL_PROXY=socks5h://shade-tor:9050" in payload["Env"]
    assert payload["HostConfig"]["NetworkMode"] == "shade-session"
    assert payload["HostConfig"]["Binds"] == []
    assert payload["HostConfig"]["PortBindings"] == {}
    assert payload["HostConfig"]["PublishAllPorts"] is False
    assert payload["HostConfig"]["ReadonlyRootfs"] is True
    assert payload["HostConfig"]["CapDrop"] == ["ALL"]


@pytest.mark.asyncio
async def test_docker_errors_do_not_expose_response_body(engine):
    engine._client.response = FakeResponse(500, {"message": "private path and token"})
    with pytest.raises(DockerEngineError) as error:
        await engine.start_browser("shade-browser")
    assert "private path" not in str(error.value)
    assert "token" not in str(error.value)


@pytest.mark.asyncio
async def test_inventory_includes_gateway_only_partial_runtime(engine):
    digest = "a" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["/satori-shade-tor-" + digest[:24]],
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "gateway",
            },
        }],
    )
    managed = await engine.list_managed()
    assert len(managed) == 1
    assert managed[0].gateway_name == "satori-shade-tor-" + digest[:24]
    assert managed[0].browser_name == ""
    assert managed[0].expires_at == 1900.0


def test_docker_client_requires_absolute_socket_path(monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    with pytest.raises(ValueError):
        ShadeDockerEngine("relative/docker.sock")



@pytest.mark.asyncio
async def test_docker_inventory_discovers_only_well_formed_managed_networks(engine):
    digest = "b" * 64
    engine._client.response = FakeResponse(
        200,
        [
            {
                "Name": "satori-shade-net-" + digest[:24],
                "Labels": {
                    "io.satori.shade.managed": "true",
                    "io.satori.shade.session": digest,
                    "io.satori.shade.expires-at": "1900",
                    "io.satori.shade.kind": "session",
                },
            },
            {
                "Name": "unrelated-network",
                "Labels": {
                    "io.satori.shade.managed": "true",
                    "io.satori.shade.session": "invalid",
                    "io.satori.shade.kind": "session",
                },
            },
        ],
    )

    networks = await engine.list_managed_networks()

    assert len(networks) == 1
    assert networks[0].session_digest == digest
    assert networks[0].kind == "session"


@pytest.mark.asyncio
async def test_docker_readiness_requires_engine_ok_response(engine):
    engine._client.response = FakeResponse(200, "OK")
    assert await engine.ping() is True

    engine._client.response = FakeResponse(200, "not-ready")
    assert await engine.ping() is False

    engine._client.response = FakeResponse(503, "unavailable")
    with pytest.raises(DockerEngineError):
        await engine.ping()
