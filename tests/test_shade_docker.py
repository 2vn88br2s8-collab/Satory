from __future__ import annotations

import io
import tarfile

import httpx
import pytest

from satori.shade_docker import DockerEngineError, ShadeDockerEngine
from satori.shade_runtime import ShadeRuntimeLeaseError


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
        self.uploads = []
        self.response = None
        self.upload_response = None

    async def request(self, method, path, json=None, content=None, headers=None):
        self.calls.append((method, path, json))
        if method == "PUT":
            if self.upload_response is not None:
                return self.upload_response
            self.uploads.append((path, content, headers))
            return FakeResponse(200, {})
        if self.response is not None:
            return self.response
        if method == "POST" and path.endswith("/start"):
            return FakeResponse(204, {})
        if method == "POST" and "/containers/create?" in path:
            return FakeResponse(201, {"Id": "a" * 64})
        if method == "POST" and path.endswith("/networks/create"):
            return FakeResponse(201, {"Id": "b" * 64})
        return FakeResponse(200, {})

    async def aclose(self):
        return None


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    return ShadeDockerEngine("/var/run/docker.sock")


@pytest.mark.asyncio
async def test_gateway_stale_lease_conflict_is_classified_as_lease_loss(engine):
    engine._via_gateway = True
    engine._client.response = FakeResponse(409, {"detail": "Fencing lease is stale"})

    with pytest.raises(ShadeRuntimeLeaseError, match="fencing lease"):
        await engine.remove_network("satori-shade-net-" + "a" * 24)


@pytest.mark.asyncio
async def test_gateway_policy_forbidden_is_not_classified_as_lease_loss(engine):
    engine._via_gateway = True
    engine._client.response = FakeResponse(
        403, {"detail": "Container is outside this Shade session"}
    )

    with pytest.raises(DockerEngineError, match="HTTP 403"):
        await engine.remove_network("satori-shade-net-" + "a" * 24)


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
        "SHADE_BRIDGE_FILE=/run/shade/bridges",
    ]
    assert payload["HostConfig"]["PortBindings"] == {}
    assert payload["HostConfig"]["Binds"] == []
    assert payload["HostConfig"]["ReadonlyRootfs"] is True
    assert payload["HostConfig"]["MemorySwap"] == 536_870_912
    assert payload["HostConfig"]["CapDrop"] == ["ALL"]
    assert "mode=0755" in payload["HostConfig"]["Tmpfs"]["/run/shade"]


@pytest.mark.asyncio
async def test_gateway_bridge_secret_is_injected_into_tmpfs_not_environment(engine):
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
    assert engine._client.uploads == []
    await engine.start_gateway("shade-tor-bridge")
    _, _, payload = next(call for call in engine._client.calls if "/containers/create?" in call[1])
    assert "SHADE_TOR_TRANSPORT=obfs4" in payload["Env"]
    assert "SHADE_BRIDGE_FILE=/run/shade/bridges" in payload["Env"]
    assert all(bridge not in value for value in payload["Env"])
    upload_path, archive, headers = engine._client.uploads[-1]
    assert "/archive?path=%2Frun%2Fshade" in upload_path
    assert headers["Content-Type"] == "application/x-tar"
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as bundle:
        member = bundle.getmember("bridges")
        assert member.mode == 0o444
        assert member.uid == member.gid == 0
        assert member.type == tarfile.REGTYPE
        assert member.mtime == 0
        assert bundle.extractfile(member).read().decode() == bridge + "\n"


@pytest.mark.asyncio
async def test_browser_is_restricted_to_tor_and_control_token_is_tmpfs_only(engine):
    digest = "a" * 64
    await engine.create_browser(
        "shade-browser", "satori-shade-browser:test", "shade-session",
        {"io.satori.shade.session": digest},
        memory_bytes=1_073_741_824, nano_cpus=1_000_000_000, pids_limit=256,
    )
    assert engine._client.uploads == []
    await engine.start_browser("shade-browser")
    _, _, payload = next(call for call in engine._client.calls if "/containers/create?" in call[1])
    assert "ALL_PROXY=socks5h://shade-tor:9050" in payload["Env"]
    assert "NO_PROXY=127.0.0.1,localhost,shade-tor" in payload["Env"]
    assert "SHADE_BROWSER_CONTROL_TOKEN_FILE=/run/shade/control.token" in payload["Env"]
    assert digest not in "\n".join(payload["Env"])
    assert payload["HostConfig"]["NetworkMode"] == "shade-session"
    assert payload["HostConfig"]["Binds"] == []
    assert payload["HostConfig"]["PortBindings"] == {}
    assert payload["HostConfig"]["PublishAllPorts"] is False
    assert payload["HostConfig"]["ReadonlyRootfs"] is True
    assert payload["HostConfig"]["MemorySwap"] == 1_073_741_824
    assert payload["HostConfig"]["CapDrop"] == ["ALL"]
    _, archive, _ = engine._client.uploads[-1]
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as bundle:
        member = bundle.getmember("control.token")
        assert member.mode == 0o400
        assert member.uid == member.gid == 10001
        assert member.type == tarfile.REGTYPE
        assert member.mtime == 0
        control_token = bundle.extractfile(member).read()
        assert control_token != digest.encode()
        assert len(control_token) == 64
        assert all(byte in b"0123456789abcdef" for byte in control_token)


@pytest.mark.asyncio
async def test_browser_rejects_missing_or_malformed_session_digest(engine):
    with pytest.raises(DockerEngineError):
        await engine.create_browser(
            "shade-browser", "satori-shade-browser:test", "shade-session", {},
            memory_bytes=1_073_741_824, nano_cpus=1_000_000_000, pids_limit=256,
        )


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
            "Id": "000000000000000000000000000000000000000000000000000000000000000a",
            "State": "running",
            "Status": "Up 1 minute (healthy)",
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
                "Id": "00000000000000000000000000000000000000000000000000000000000000c8",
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
                    "io.satori.shade.managed": "false",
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



@pytest.mark.asyncio
async def test_docker_inventory_rejects_duplicate_gateway_containers_for_one_capability(engine):
    digest = "c" * 64
    row = {
        "Names": ["/satori-shade-tor-" + digest[:24]],
            "Id": "000000000000000000000000000000000000000000000000000000000000000b",
        "Labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": digest,
            "io.satori.shade.expires-at": "1900",
            "io.satori.shade.kind": "gateway",
        },
    }
    engine._client.response = FakeResponse(200, [row, dict(row)])

    with pytest.raises(DockerEngineError):
        await engine.list_managed()


@pytest.mark.asyncio
async def test_docker_inventory_rejects_mismatched_expiry_metadata(engine):
    digest = "d" * 64
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1900",
    }
    engine._client.response = FakeResponse(
        200,
        [
            {
                "Names": ["/satori-shade-tor-" + digest[:24]],
            "Id": "000000000000000000000000000000000000000000000000000000000000000c",
                "Labels": {**labels, "io.satori.shade.kind": "gateway"},
            },
            {
                "Names": ["/satori-shade-browser-" + digest[:24]],
            "Id": "000000000000000000000000000000000000000000000000000000000000000d",
                "Labels": {
                    **labels,
                    "io.satori.shade.expires-at": "2000",
                    "io.satori.shade.kind": "browser",
                },
            },
        ],
    )

    with pytest.raises(DockerEngineError):
        await engine.list_managed()



@pytest.mark.asyncio
async def test_docker_container_inventory_rejects_malformed_label_types(engine):
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["/satori-shade-tor-" + "a" * 24],
            "Id": "000000000000000000000000000000000000000000000000000000000000000e",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": 123,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "gateway",
            },
        }],
    )

    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_network_inventory_rejects_malformed_label_types(engine):
    digest = "b" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Name": "satori-shade-net-" + digest[:24],
                "Id": "00000000000000000000000000000000000000000000000000000000000000c9",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": ["session"],
            },
        }],
    )

    assert await engine.list_managed_networks() == []







@pytest.mark.asyncio
async def test_docker_inventory_marks_exited_or_unhealthy_containers_incomplete(engine):
    digest = "f" * 64
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1900",
    }
    engine._client.response = FakeResponse(
        200,
        [
            {
                "Names": ["/satori-shade-tor-" + digest[:24]],
            "Id": "000000000000000000000000000000000000000000000000000000000000000f",
                "State": "exited",
                "Status": "Exited (1) 2 minutes ago",
                "Labels": {**labels, "io.satori.shade.kind": "gateway"},
            },
            {
                "Names": ["/satori-shade-browser-" + digest[:24]],
            "Id": "0000000000000000000000000000000000000000000000000000000000000010",
                "State": "running",
                "Status": "Up 1 minute (unhealthy)",
                "Labels": {**labels, "io.satori.shade.kind": "browser"},
            },
        ],
    )

    managed = await engine.list_managed()

    assert len(managed) == 1
    assert managed[0].gateway_running is False
    assert managed[0].browser_running is False


@pytest.mark.asyncio
async def test_docker_network_inventory_rejects_duplicate_managed_network_kind(engine):
    digest = "c" * 64
    row = {
        "Name": "satori-shade-net-" + digest[:24],
                "Id": "00000000000000000000000000000000000000000000000000000000000000ca",
        "Labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": digest,
            "io.satori.shade.expires-at": "1900",
            "io.satori.shade.kind": "session",
        },
    }
    engine._client.response = FakeResponse(200, [row, dict(row)])

    with pytest.raises(DockerEngineError):
        await engine.list_managed_networks()


@pytest.mark.asyncio
async def test_docker_network_inventory_rejects_inconsistent_expiry(engine):
    digest = "d" * 64
    base = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1900",
    }
    engine._client.response = FakeResponse(
        200,
        [
            {
                "Name": "satori-shade-net-" + digest[:24],
                "Id": "00000000000000000000000000000000000000000000000000000000000000cb",
                "Labels": {**base, "io.satori.shade.kind": "session"},
            },
            {
                "Name": "satori-shade-egress-" + digest[:24],
                "Id": "00000000000000000000000000000000000000000000000000000000000000cc",
                "Labels": {
                    **base,
                    "io.satori.shade.expires-at": "2000",
                    "io.satori.shade.kind": "egress",
                },
            },
        ],
    )

    with pytest.raises(DockerEngineError):
        await engine.list_managed_networks()


@pytest.mark.asyncio
async def test_docker_network_creation_classifies_only_pool_overlap_as_retryable(engine):
    engine._client.response = FakeResponse(
        409, {"message": "Pool overlaps with other one on this address space"}
    )
    from satori.shade_runtime import ShadeSubnetConflictError

    with pytest.raises(ShadeSubnetConflictError):
        await engine.create_network(
            "shade-session", "172.30.1.0/28", {}, internal=True
        )


@pytest.mark.asyncio
async def test_docker_network_creation_does_not_classify_duplicate_name_as_subnet_conflict(engine):
    engine._client.response = FakeResponse(409, {"message": "network with name exists"})

    with pytest.raises(DockerEngineError, match="creation conflict"):
        await engine.create_network(
            "shade-session", "172.30.1.0/28", {}, internal=True
        )


@pytest.mark.asyncio
async def test_docker_container_inventory_fails_closed_on_malformed_managed_identity(engine):
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["/satori-shade-tor-" + "a" * 24],
            "Id": "0000000000000000000000000000000000000000000000000000000000000011",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": "invalid",
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "gateway",
            },
        }],
    )

    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_network_inventory_fails_closed_on_malformed_managed_expiry(engine):
    digest = "e" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Name": "satori-shade-net-" + digest[:24],
                "Id": "00000000000000000000000000000000000000000000000000000000000000cd",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "not-an-expiry",
                "io.satori.shade.kind": "session",
            },
        }],
    )

    assert await engine.list_managed_networks() == []


@pytest.mark.asyncio
async def test_docker_container_inventory_marks_missing_status_unhealthy(engine):
    digest = "9" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["/satori-shade-browser-" + digest[:24]],
            "Id": "0000000000000000000000000000000000000000000000000000000000000012",
            "State": "running",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "browser",
            },
        }],
    )

    managed = await engine.list_managed()
    assert len(managed) == 1
    assert managed[0].browser_running is False


@pytest.mark.asyncio
async def test_docker_container_inventory_rejects_overlong_expiry(engine):
    digest = "1" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["/satori-shade-browser-" + digest[:24]],
            "Id": "0000000000000000000000000000000000000000000000000000000000000013",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "9" * 5000,
                "io.satori.shade.kind": "browser",
            },
        }],
    )

    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_network_inventory_rejects_overlong_expiry(engine):
    digest = "2" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Name": "satori-shade-net-" + digest[:24],
                "Id": "00000000000000000000000000000000000000000000000000000000000000ce",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "9" * 5000,
                "io.satori.shade.kind": "session",
            },
        }],
    )

    assert await engine.list_managed_networks() == []


@pytest.mark.asyncio
async def test_docker_container_inventory_rejects_unexpected_managed_name(engine):
    digest = "3" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["/attacker-controlled-name"],
            "Id": "0000000000000000000000000000000000000000000000000000000000000014",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "browser",
            },
        }],
    )

    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_container_inventory_rejects_ambiguous_multiple_names(engine):
    digest = "4" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": [
                "/satori-shade-browser-" + digest[:24],
                "/unexpected-alias",
            ],
            "Id": "0000000000000000000000000000000000000000000000000000000000000015",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "browser",
            },
        }],
    )

    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_container_inventory_rejects_noncanonical_name_path(engine):
    digest = "5" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["//satori-shade-browser-" + digest[:24]],
            "Id": "0000000000000000000000000000000000000000000000000000000000000016",
            "State": "running",
            "Status": "Up 1 minute (healthy)",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "browser",
            },
        }],
    )

    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_container_inventory_requires_canonical_running_status(engine):
    digest = "6" * 64
    engine._client.response = FakeResponse(
        200,
        [{
            "Names": ["/satori-shade-browser-" + digest[:24]],
            "Id": "0000000000000000000000000000000000000000000000000000000000000017",
            "State": "running",
            "Status": "unknown",
            "Labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "browser",
            },
        }],
    )

    managed = await engine.list_managed()
    assert len(managed) == 1
    assert managed[0].browser_running is False


@pytest.mark.asyncio
async def test_docker_container_inventory_rejects_non_object_rows(engine):
    engine._client.response = FakeResponse(200, ["unexpected"])
    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_container_inventory_rejects_non_object_labels(engine):
    engine._client.response = FakeResponse(200, [{"Labels": None}])
    assert await engine.list_managed() == []


@pytest.mark.asyncio
async def test_docker_network_inventory_rejects_non_object_rows(engine):
    engine._client.response = FakeResponse(200, ["unexpected"])
    assert await engine.list_managed_networks() == []


@pytest.mark.asyncio
async def test_docker_network_inventory_rejects_non_object_labels(engine):
    engine._client.response = FakeResponse(200, [{"Labels": None}])
    assert await engine.list_managed_networks() == []


@pytest.mark.asyncio
async def test_gateway_bridge_secret_is_uploaded_after_tmpfs_mount_is_started(engine):
    bridge = "Bridge snowflake 198.51.100.11:443"
    await engine.create_gateway(
        "shade-tor-delayed", "satori-shade-tor:test", "shade-egress",
        "172.30.1.0/28", {}, memory_bytes=536_870_912, pids_limit=128,
        transport="snowflake", bridge_lines=(bridge,),
    )
    assert engine._client.uploads == []
    await engine.start_gateway("shade-tor-delayed")
    assert len(engine._client.uploads) == 1
    assert "shade-tor-delayed" not in engine._pending_secrets


@pytest.mark.asyncio
async def test_browser_control_token_is_uploaded_after_tmpfs_mount_is_started(engine):
    digest = "b" * 64
    await engine.create_browser(
        "shade-browser-delayed", "satori-shade-browser:test", "shade-session",
        {"io.satori.shade.session": digest},
        memory_bytes=1_073_741_824, nano_cpus=1_000_000_000, pids_limit=256,
    )
    assert engine._client.uploads == []
    await engine.start_browser("shade-browser-delayed")
    assert len(engine._client.uploads) == 1
    assert "shade-browser-delayed" not in engine._pending_secrets


@pytest.mark.asyncio
async def test_secret_upload_failure_after_container_start_fails_closed(engine):
    digest = "c" * 64
    await engine.create_browser(
        "shade-browser-fail", "satori-shade-browser:test", "shade-session",
        {"io.satori.shade.session": digest},
        memory_bytes=1_073_741_824, nano_cpus=1_000_000_000, pids_limit=256,
    )
    engine._client.upload_response = FakeResponse(500, {"message": "private secret path"})
    with pytest.raises(DockerEngineError, match="secret injection failed"):
        await engine.start_browser("shade-browser-fail")
    assert "shade-browser-fail" not in engine._pending_secrets


@pytest.mark.asyncio
async def test_container_start_failure_discards_pending_secret(engine):
    digest = "d" * 64
    await engine.create_browser(
        "shade-browser-start-fail", "satori-shade-browser:test", "shade-session",
        {"io.satori.shade.session": digest},
        memory_bytes=1_073_741_824, nano_cpus=1_000_000_000, pids_limit=256,
    )
    engine._client.response = FakeResponse(500, {"message": "start failed"})
    with pytest.raises(DockerEngineError):
        await engine.start_browser("shade-browser-start-fail")
    assert "shade-browser-start-fail" not in engine._pending_secrets



@pytest.mark.asyncio
async def test_browser_readiness_waits_for_healthy_agent(engine):
    engine._client.response = FakeResponse(
        200, {"State": {"Status": "running", "Health": {"Status": "healthy"}}}
    )
    await engine.wait_browser_ready("shade-browser")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        {"Status": "exited", "Health": {"Status": "starting"}},
        {"Status": "running", "Health": {"Status": "unhealthy"}},
    ],
)
async def test_browser_readiness_fails_closed_on_exited_or_unhealthy_agent(engine, state):
    engine._client.response = FakeResponse(200, {"State": state})
    with pytest.raises(DockerEngineError, match="failed its health check"):
        await engine.wait_browser_ready("shade-browser")


@pytest.mark.asyncio
async def test_browser_readiness_timeout_is_bounded(engine):
    with pytest.raises(DockerEngineError, match="readiness timed out"):
        await engine.wait_browser_ready("shade-browser", timeout_seconds=0)



@pytest.mark.asyncio
async def test_browser_readiness_does_not_accept_healthy_status_for_stopped_container(engine):
    engine._client.response = FakeResponse(
        200, {"State": {"Status": "exited", "Health": {"Status": "healthy"}}}
    )
    with pytest.raises(DockerEngineError, match="failed its health check"):
        await engine.wait_browser_ready("shade-browser")



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "mode", "uid", "gid"),
    [
        ("control.token", 0o444, 10001, 10001),
        ("control.token", 0o400, 0, 0),
        ("bridges", 0o400, 0, 0),
        ("bridges", 0o444, 10001, 10001),
        ("control.token", 0o400, 10001, 10001 + 1),
        ("unknown", 0o400, 10001, 10001),
        ([], 0o400, 10001, 10001),
    ],
)
async def test_tmpfs_secret_upload_rejects_noncanonical_metadata(
    engine, filename, mode, uid, gid
):
    with pytest.raises(DockerEngineError, match="payload is invalid"):
        await engine._upload_secret_file(
            "a" * 64, filename, b"secret", mode=mode, uid=uid, gid=gid
        )
    assert engine._client.uploads == []



@pytest.mark.asyncio
@pytest.mark.parametrize(
    "container_id",
    [
        "",
        "short",
        "A" * 64,
        "a" * 65,
        "../" + "a" * 64,
        "a" * 12 + "/../../etc",
        [],
    ],
)
async def test_tmpfs_secret_upload_rejects_noncanonical_container_ids(
    engine, container_id
):
    with pytest.raises(DockerEngineError, match="payload is invalid"):
        await engine._upload_secret_file(
            container_id, "control.token", b"secret",
            mode=0o400, uid=10001, gid=10001,
        )
    assert engine._client.uploads == []


@pytest.mark.asyncio
async def test_tmpfs_secret_archive_is_deterministic_and_ustar_only(engine):
    kwargs = {
        "mode": 0o400,
        "uid": 10001,
        "gid": 10001,
    }
    await engine._upload_secret_file("a" * 64, "control.token", b"secret", **kwargs)
    first = engine._client.uploads[-1][1]
    await engine._upload_secret_file("a" * 64, "control.token", b"secret", **kwargs)
    second = engine._client.uploads[-1][1]
    assert first == second
    with tarfile.open(fileobj=io.BytesIO(first), mode="r:") as bundle:
        assert first[257:265] == b"ustar\x0000"
        member = bundle.getmember("control.token")
        assert member.name == "control.token"
        assert member.linkname == ""
        assert member.pax_headers == {}



@pytest.mark.asyncio
@pytest.mark.parametrize(
    "secret",
    [
        b"",
        b"x" * 16_385,
        bytearray(b"secret"),
        "secret",
        None,
    ],
)
async def test_tmpfs_secret_upload_rejects_invalid_secret_bytes(engine, secret):
    with pytest.raises(DockerEngineError, match="payload is invalid"):
        await engine._upload_secret_file(
            "a" * 64, "control.token", secret,
            mode=0o400, uid=10001, gid=10001,
        )
    assert engine._client.uploads == []


@pytest.mark.asyncio
async def test_docker_mutation_waits_for_inflight_request_before_propagating_cancellation(engine):
    import asyncio

    class DelayedClient(FakeClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.completed = 0

        async def request(self, method, path, json=None, content=None, headers=None):
            self.calls.append((method, path, json))
            self.started.set()
            await self.release.wait()
            self.completed += 1
            return FakeResponse(201, {"Id": "a" * 64})

    client = DelayedClient()
    engine._client = client
    first = asyncio.create_task(
        engine.create_network("shade-first", "172.30.1.0/28", {}, internal=True)
    )
    await asyncio.wait_for(client.started.wait(), timeout=1)
    first.cancel()
    await asyncio.sleep(0)
    assert not first.done()

    second = asyncio.create_task(
        engine.create_network("shade-second", "172.30.2.0/28", {}, internal=True)
    )
    await asyncio.sleep(0)
    assert len(client.calls) == 1

    client.release.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    await asyncio.wait_for(second, timeout=1)

    assert client.completed == 2
    assert [call[2]["Name"] for call in client.calls] == [
        "shade-first", "shade-second"
    ]


@pytest.mark.asyncio
async def test_docker_mutation_lock_serializes_concurrent_engine_writes(engine):
    import asyncio

    class TrackingClient(FakeClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.active = 0
            self.max_active = 0

        async def request(self, method, path, json=None, content=None, headers=None):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.calls.append((method, path, json))
            await asyncio.sleep(0)
            self.active -= 1
            return FakeResponse(201, {"Id": "a" * 64})

    client = TrackingClient()
    engine._client = client
    await asyncio.gather(
        engine.create_network("shade-one", "172.30.1.0/28", {}, internal=True),
        engine.create_network("shade-two", "172.30.2.0/28", {}, internal=True),
        engine.create_network("shade-three", "172.30.3.0/28", {}, internal=True),
    )

    assert client.max_active == 1
    assert len(client.calls) == 3



@pytest.mark.asyncio
async def test_container_inventory_ignores_invalid_id_without_poisoning_valid_runtime(engine):
    digest = "a" * 64
    base = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1900",
        "io.satori.shade.kind": "browser",
    }
    engine._client.response = FakeResponse(200, [
        {
            "Names": ["/satori-shade-browser-" + digest[:24]],
            "Id": "invalid",
            "State": "running",
            "Status": "Up 1 minute (healthy)",
            "Labels": base,
        },
        {
            "Names": ["/satori-shade-browser-" + digest[:24]],
            "Id": "a" * 64,
            "State": "running",
            "Status": "Up 1 minute (healthy)",
            "Labels": base,
        },
    ])

    managed = await engine.list_managed()

    assert len(managed) == 1
    assert managed[0].browser_id == "a" * 64


@pytest.mark.asyncio
async def test_network_inventory_ignores_invalid_id_without_poisoning_valid_network(engine):
    digest = "b" * 64
    row = {
        "Name": "satori-shade-net-" + digest[:24],
        "Labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": digest,
            "io.satori.shade.expires-at": "1900",
            "io.satori.shade.kind": "session",
        },
    }
    engine._client.response = FakeResponse(200, [
        {**row, "Id": "invalid"},
        {**row, "Id": "b" * 64},
    ])

    managed = await engine.list_managed_networks()

    assert len(managed) == 1
    assert managed[0].network_id == "b" * 64
