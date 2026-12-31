from __future__ import annotations

import asyncio

import pytest

from satori.shade_runtime import (
    ManagedNetwork,
    ManagedRuntime,
    ShadeRuntimeCapacityError,
    ShadeRuntimeError,
    ShadeRuntimeLeaseError,
    ShadeSubnetConflictError,
    ShadeSessionOrchestrator,
)


class FakeEngine:
    def __init__(self):
        self.networks = {}
        self.gateways = {}
        self.browsers = {}
        self.started = []
        self.removed = []
        self.container_remove_requests = []
        self.network_remove_requests = []
        self.fail_browser = False

    async def create_network(self, name, subnet, labels, *, internal):
        used = {item["subnet"] for item in self.networks.values() if item["subnet"]}
        if subnet and subnet in used:
            raise ShadeSubnetConflictError("subnet conflict")
        self.networks[name] = {"subnet": subnet, "labels": labels, "internal": internal}

    async def create_gateway(self, name, image, egress_network, subnet, labels, *,
                             memory_bytes, pids_limit, transport="direct", bridge_lines=()):
        assert image == "satori-shade-tor:test"
        assert egress_network in self.networks
        assert self.networks[egress_network]["internal"] is False
        assert memory_bytes == 536_870_912 and pids_limit == 128
        self.gateways[name] = {
            "egress": egress_network, "subnet": subnet, "labels": labels,
            "transport": transport, "bridge_lines": bridge_lines,
        }

    async def connect_gateway(self, name, session_network):
        assert session_network in self.networks
        self.gateways[name]["session"] = session_network

    async def create_browser(self, name, image, network, labels, *,
                             memory_bytes, nano_cpus, pids_limit):
        if self.fail_browser:
            raise RuntimeError("image unavailable")
        assert image == "satori-shade-browser:test"
        assert self.networks[network]["internal"] is True
        assert memory_bytes == 1_073_741_824
        assert nano_cpus == 1_000_000_000 and pids_limit == 256
        self.browsers[name] = {
            "network": network, "labels": labels, "mounts": [], "ports": []
        }

    async def start_gateway(self, name):
        assert name in self.gateways
        self.started.append(("gateway", name))

    async def wait_gateway_ready(self, name, *, assert_owned=None):
        if assert_owned is not None:
            await assert_owned()
        assert name in self.gateways
        self.started.append(("gateway-ready", name))

    async def start_browser(self, name):
        assert name in self.browsers
        self.started.append(("browser", name))

    async def wait_browser_ready(self, name, *, assert_owned=None):
        if assert_owned is not None:
            await assert_owned()
        assert name in self.browsers
        self.started.append(("browser-ready", name))

    async def remove_container(self, name):
        self.container_remove_requests.append(name)
        if name in self.browsers:
            self.browsers.pop(name)
            self.removed.append(("browser", name))
        elif name in self.gateways:
            self.gateways.pop(name)
            self.removed.append(("gateway", name))

    async def remove_network(self, name):
        self.network_remove_requests.append(name)
        if any(item["network"] == name for item in self.browsers.values()):
            raise RuntimeError("browser still attached")
        if any(item.get("session") == name for item in self.gateways.values()):
            raise RuntimeError("gateway still attached")
        self.networks.pop(name, None)
        self.removed.append(("network", name))

    async def list_managed_networks(self):
        result = []
        for name, network in self.networks.items():
            labels = network["labels"]
            if labels.get("io.satori.shade.managed") != "true":
                continue
            result.append(ManagedNetwork(
                labels["io.satori.shade.session"], name,
                labels["io.satori.shade.kind"],
                float(labels["io.satori.shade.expires-at"]),
            ))
        return result

    async def list_managed(self):
        grouped = {}
        for kind, resources in (("gateway", self.gateways), ("browser", self.browsers)):
            for name, resource in resources.items():
                labels = resource["labels"]
                digest = labels["io.satori.shade.session"]
                suffix = digest[:24]
                item = grouped.setdefault(
                    digest,
                    ManagedRuntime(
                        digest,
                        f"satori-shade-net-{suffix}",
                        f"satori-shade-egress-{suffix}",
                        "",
                        "",
                        float(labels["io.satori.shade.expires-at"]),
                        True,
                        True,
                    ),
                )
                if kind == "gateway":
                    grouped[digest] = ManagedRuntime(
                        item.session_digest, item.network_name, item.egress_network_name,
                        name, item.browser_name, item.expires_at,
                        bool(resource.get("running", True)), item.browser_running,
                    )
                else:
                    grouped[digest] = ManagedRuntime(
                        item.session_digest, item.network_name, item.egress_network_name,
                        item.gateway_name, name, item.expires_at,
                        item.browser_running, bool(resource.get("running", True)),
                    )
        return list(grouped.values())


def make_orchestrator(engine, clock, *, tor_transport="direct", tor_bridges=()):
    return ShadeSessionOrchestrator(
        engine, browser_image="satori-shade-browser:test",
        gateway_image="satori-shade-tor:test", clock=clock,
        tor_transport=tor_transport, tor_bridges=tor_bridges,
    )


@pytest.mark.asyncio
async def test_runtime_creates_private_network_gateway_and_browser():
    engine = FakeEngine()
    runtime = await make_orchestrator(engine, lambda: 1000.0).start("capability-a", 1900.0)
    assert runtime.subnet.endswith("/28")
    assert engine.networks[runtime.network_name]["internal"] is True
    assert engine.networks[runtime.egress_network_name]["internal"] is False
    assert engine.gateways[runtime.gateway_name]["session"] == runtime.network_name
    assert engine.browsers[runtime.browser_name]["network"] == runtime.network_name
    assert engine.browsers[runtime.browser_name]["mounts"] == []
    assert engine.browsers[runtime.browser_name]["ports"] == []
    assert engine.started == [
        ("gateway", runtime.gateway_name),
        ("gateway-ready", runtime.gateway_name),
        ("browser", runtime.browser_name),
        ("browser-ready", runtime.browser_name),
    ]


@pytest.mark.asyncio
async def test_replace_identity_destroys_old_runtime_and_creates_fresh_tor_gateway():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    old = await orchestrator.start("old-capability", 1900.0)
    fresh = await orchestrator.replace_identity("old-capability", "new-capability", 1900.0)
    assert old.session_digest != fresh.session_digest
    assert old.browser_name not in engine.browsers
    assert old.gateway_name not in engine.gateways
    assert fresh.browser_name in engine.browsers
    assert fresh.gateway_name in engine.gateways
    assert engine.removed[:2] == [("browser", old.browser_name), ("gateway", old.gateway_name)]


@pytest.mark.asyncio
async def test_replace_identity_switches_gateway_context_from_old_to_new_session():
    import hashlib
    from contextlib import contextmanager

    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    await orchestrator.start("old-capability", 1900.0)
    seen = []

    @contextmanager
    def operation_context(digest):
        seen.append(digest)
        yield

    await orchestrator.replace_identity(
        "old-capability",
        "new-capability",
        1900.0,
        operation_context_factory=operation_context,
    )

    old_digest = hashlib.sha256(b"old-capability").hexdigest()
    new_digest = hashlib.sha256(b"new-capability").hexdigest()
    assert seen == [old_digest, old_digest, new_digest]


@pytest.mark.asyncio
async def test_obfs4_transport_is_applied_to_the_dedicated_gateway():
    bridge = (
        "Bridge obfs4 198.51.100.10:443 "
        "0123456789ABCDEF0123456789ABCDEF01234567 "
        "cert=abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG iat-mode=0"
    )
    engine = FakeEngine()
    runtime = await make_orchestrator(
        engine, lambda: 1000.0, tor_transport="obfs4", tor_bridges=(bridge,)
    ).start("bridge-capability", 1900.0)
    gateway = engine.gateways[runtime.gateway_name]
    assert gateway["transport"] == "obfs4"
    assert gateway["bridge_lines"] == (bridge,)


@pytest.mark.asyncio
async def test_invalid_bridge_configuration_fails_before_any_resource_creation():
    engine = FakeEngine()
    with pytest.raises(ValueError):
        make_orchestrator(
            engine, lambda: 1000.0, tor_transport="obfs4", tor_bridges=("ControlPort 9051",)
        )
    assert engine.networks == {} and engine.gateways == {} and engine.browsers == {}


@pytest.mark.asyncio
async def test_runtime_rejects_expired_capability_and_invalid_token():
    orchestrator = make_orchestrator(FakeEngine(), lambda: 1000.0)
    with pytest.raises(ShadeRuntimeError):
        await orchestrator.start("capability-a", 999.0)
    with pytest.raises(ShadeRuntimeError):
        await orchestrator.start("snowman-\u2603", 1900.0)


@pytest.mark.asyncio
async def test_runtime_capacity_is_enforced_before_provisioning():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    orchestrator._max_sessions = 1
    await orchestrator.start("capability-a", 1900.0)
    with pytest.raises(ShadeRuntimeCapacityError):
        await orchestrator.start("capability-b", 1900.0)


@pytest.mark.asyncio
async def test_runtime_rolls_back_all_resources_when_browser_creation_fails():
    engine = FakeEngine()
    engine.fail_browser = True
    with pytest.raises(ShadeRuntimeError):
        await make_orchestrator(engine, lambda: 1000.0).start("capability-a", 1900.0)
    assert engine.networks == {} and engine.gateways == {} and engine.browsers == {}


@pytest.mark.asyncio
async def test_runtime_stop_removes_containers_before_networks():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("capability-a", 1900.0)
    assert await orchestrator.stop("capability-a") is True
    assert engine.browsers == {} and engine.gateways == {} and engine.networks == {}
    assert [kind for kind, _ in engine.removed] == [
        "browser", "gateway", "network", "network"
    ]
    assert await orchestrator.stop("capability-a") is False
    assert runtime.gateway_name.startswith("satori-shade-tor-")


@pytest.mark.asyncio
async def test_runtime_cleanup_removes_only_expired_sessions():
    engine = FakeEngine()
    now = [1000.0]
    orchestrator = make_orchestrator(engine, lambda: now[0])
    expired = await orchestrator.start("expired", 1100.0)
    live = await orchestrator.start("live", 2000.0)
    now[0] = 1500.0
    assert await orchestrator.cleanup_expired() == 1
    assert expired.browser_name not in engine.browsers
    assert live.browser_name in engine.browsers


@pytest.mark.asyncio
async def test_expired_cleanup_waits_for_active_session_lease_before_deleting_runtime():
    engine = FakeEngine()
    now = [1000.0]
    orchestrator = make_orchestrator(engine, lambda: now[0])
    runtime = await orchestrator.start("expired-capability", 1200.0)
    now[0] = 1500.0
    entered = asyncio.Event()
    release = asyncio.Event()

    class HeldSessionLease:
        async def __aenter__(self):
            entered.set()
            await release.wait()
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def assert_owned(self):
            return None

    task = asyncio.create_task(orchestrator.cleanup_expired(
        session_lease_provider=lambda digest: HeldSessionLease()
    ))
    await asyncio.wait_for(entered.wait(), timeout=1)
    assert runtime.browser_name in engine.browsers
    release.set()
    assert await asyncio.wait_for(task, timeout=1) == 1
    assert runtime.browser_name not in engine.browsers


@pytest.mark.asyncio
async def test_runtime_cleanup_uses_immutable_container_and_network_ids():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("immutable-id-capability", 1900.0)
    digest = runtime.session_digest
    runtime = ManagedRuntime(
        runtime.session_digest, runtime.network_name, runtime.egress_network_name,
        runtime.gateway_name, runtime.browser_name, runtime.expires_at,
        True, True, "a" * 64, "b" * 64,
    )

    async def list_networks():
        return [
            ManagedNetwork(digest, runtime.network_name, "session", 1900.0, "c" * 64),
            ManagedNetwork(digest, runtime.egress_network_name, "egress", 1900.0, "d" * 64),
        ]

    engine.list_managed_networks = list_networks
    await orchestrator._remove(runtime)

    assert engine.container_remove_requests == ["b" * 64, "a" * 64]
    assert engine.network_remove_requests == ["c" * 64, "d" * 64]


@pytest.mark.asyncio
async def test_runtime_assigns_distinct_subnets_to_distinct_capabilities():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    first = await orchestrator.start("capability-a", 1900.0)
    second = await orchestrator.start("capability-b", 1900.0)
    assert first.subnet != second.subnet



@pytest.mark.asyncio
async def test_runtime_cleanup_removes_orphan_networks_without_containers():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    digest = "a" * 64
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1900",
        "io.satori.shade.kind": "session",
    }
    name = "satori-shade-net-" + digest[:24]
    engine.networks[name] = {"subnet": "172.30.10.0/28", "labels": labels, "internal": True}

    assert await orchestrator.cleanup_orphan_networks() == 1
    assert name not in engine.networks


@pytest.mark.asyncio
async def test_runtime_cleanup_keeps_networks_for_live_managed_runtime():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    live = await orchestrator.start("live", 1900.0)

    assert await orchestrator.cleanup_orphan_networks() == 0
    assert live.network_name in engine.networks
    assert live.egress_network_name in engine.networks


@pytest.mark.asyncio
async def test_runtime_cleanup_removes_resources_with_revoked_capabilities():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("revoked-capability", 1900.0)

    removed = await orchestrator.cleanup_inactive(lambda digest: False)

    assert removed == 1
    assert runtime.browser_name not in engine.browsers
    assert runtime.gateway_name not in engine.gateways
    assert runtime.network_name not in engine.networks
    assert runtime.egress_network_name not in engine.networks


@pytest.mark.asyncio
async def test_inactive_cleanup_reports_partial_resource_removal_failures():
    class FailingRemovalEngine(FakeEngine):
        async def remove_container(self, name):
            self.container_remove_requests.append(name)
            raise RuntimeError("Docker daemon rejected container removal")

    engine = FailingRemovalEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("stuck-capability", 1900.0)

    with pytest.raises(ShadeRuntimeError, match="inactive-runtime cleanup incomplete"):
        await orchestrator.cleanup_inactive(lambda _digest: False)

    assert runtime.browser_name in engine.browsers
    assert runtime.gateway_name in engine.gateways


@pytest.mark.asyncio
async def test_orphan_network_cleanup_reports_failed_network_removal():
    class FailingNetworkEngine(FakeEngine):
        async def remove_network(self, name):
            self.network_remove_requests.append(name)
            raise RuntimeError("Docker daemon unavailable")

    engine = FailingNetworkEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    digest = "f" * 64
    name = "satori-shade-net-" + digest[:24]
    engine.networks[name] = {
        "subnet": "172.30.50.0/28",
        "labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": digest,
            "io.satori.shade.expires-at": "1900",
            "io.satori.shade.kind": "session",
        },
        "internal": True,
    }

    with pytest.raises(ShadeRuntimeError, match="orphan-network cleanup incomplete"):
        await orchestrator.cleanup_orphan_networks()

    assert name in engine.networks


@pytest.mark.asyncio
async def test_orphan_cleanup_propagates_gateway_fencing_rejection():
    class FencedEngine(FakeEngine):
        async def remove_network(self, name):
            self.network_remove_requests.append(name)
            raise ShadeRuntimeLeaseError("gateway fencing lease rejected")

    engine = FencedEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    digest = "9" * 64
    name = "satori-shade-net-" + digest[:24]
    engine.networks[name] = {
        "subnet": "172.30.51.0/28",
        "labels": {
            "io.satori.shade.managed": "true",
            "io.satori.shade.session": digest,
            "io.satori.shade.expires-at": "1900",
            "io.satori.shade.kind": "session",
        },
        "internal": True,
    }

    with pytest.raises(ShadeRuntimeLeaseError, match="gateway fencing lease rejected"):
        await orchestrator.cleanup_orphan_networks()

    assert name in engine.networks


@pytest.mark.asyncio
async def test_expired_cleanup_continues_after_one_runtime_fails():
    class SelectiveFailureEngine(FakeEngine):
        def __init__(self):
            super().__init__()
            self.failed_digest = None

        async def remove_container(self, name):
            resource = self.browsers.get(name) or self.gateways.get(name)
            if resource and resource["labels"]["io.satori.shade.session"] == self.failed_digest:
                self.container_remove_requests.append(name)
                raise RuntimeError("temporary Docker removal failure")
            await super().remove_container(name)

    engine = SelectiveFailureEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    failed = await orchestrator.start("first-expired", 1900.0)
    recovered = await orchestrator.start("second-expired", 1900.0)
    engine.failed_digest = failed.session_digest

    with pytest.raises(ShadeRuntimeError, match="expired-runtime cleanup incomplete"):
        await orchestrator.cleanup_expired(lambda _digest: False)

    assert failed.browser_name in engine.browsers
    assert failed.gateway_name in engine.gateways
    assert recovered.browser_name not in engine.browsers
    assert recovered.gateway_name not in engine.gateways
    assert recovered.network_name not in engine.networks


@pytest.mark.asyncio
async def test_inactive_cleanup_propagates_controller_lease_loss_during_removal():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    first = await orchestrator.start("lease-loss-first", 1900.0)
    second = await orchestrator.start("lease-loss-second", 1900.0)
    checks = 0

    async def assert_owned():
        nonlocal checks
        checks += 1
        if checks == 10:
            raise ShadeRuntimeError("controller lease lost")

    with pytest.raises(ShadeRuntimeError, match="controller lease lost"):
        await orchestrator.cleanup_inactive(
            lambda _digest: False, assert_owned=assert_owned
        )

    # Lease loss after the first browser deletion must stop the entire pass.
    assert first.browser_name not in engine.browsers
    assert first.gateway_name in engine.gateways
    assert second.browser_name in engine.browsers
    assert second.gateway_name in engine.gateways


@pytest.mark.asyncio
async def test_inactive_cleanup_propagates_docker_gateway_fencing_rejection():
    class FencedEngine(FakeEngine):
        async def remove_container(self, name):
            self.container_remove_requests.append(name)
            raise ShadeRuntimeLeaseError("gateway fencing lease rejected")

    engine = FencedEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    first = await orchestrator.start("gateway-fence-first", 1900.0)
    second = await orchestrator.start("gateway-fence-second", 1900.0)

    with pytest.raises(ShadeRuntimeLeaseError, match="gateway fencing lease rejected"):
        await orchestrator.cleanup_inactive(lambda _digest: False)

    assert first.browser_name in engine.browsers
    assert second.browser_name in engine.browsers
    assert first.gateway_name in engine.gateways
    assert second.gateway_name in engine.gateways


@pytest.mark.asyncio
async def test_inactive_cleanup_propagates_session_lease_loss():
    class LostSessionLease:
        async def __aenter__(self):
            raise ShadeRuntimeError("session lease lost")

        async def __aexit__(self, exc_type, exc, tb):
            return None

    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    first = await orchestrator.start("session-lease-first", 1900.0)
    second = await orchestrator.start("session-lease-second", 1900.0)

    with pytest.raises(ShadeRuntimeError, match="session lease lost"):
        await orchestrator.cleanup_inactive(
            lambda _digest: False,
            session_lease_provider=lambda _digest: LostSessionLease(),
        )

    assert first.browser_name in engine.browsers
    assert second.browser_name in engine.browsers
    assert first.gateway_name in engine.gateways
    assert second.gateway_name in engine.gateways


@pytest.mark.asyncio
async def test_runtime_cleanup_keeps_resources_with_active_capabilities():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("active-capability", 1900.0)

    removed = await orchestrator.cleanup_inactive(lambda digest: True)

    assert removed == 0
    assert runtime.browser_name in engine.browsers
    assert runtime.gateway_name in engine.gateways



@pytest.mark.asyncio
async def test_runtime_cleanup_removes_active_but_incomplete_gateway_after_crash():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    digest = "c" * 64
    suffix = digest[:24]
    network_name = f"satori-shade-net-{suffix}"
    egress_name = f"satori-shade-egress-{suffix}"
    gateway_name = f"satori-shade-tor-{suffix}"
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1900",
        "io.satori.shade.kind": "gateway",
    }
    engine.networks[network_name] = {
        "subnet": "172.30.20.0/28",
        "labels": {**labels, "io.satori.shade.kind": "session"},
        "internal": True,
    }
    engine.networks[egress_name] = {
        "subnet": None,
        "labels": {**labels, "io.satori.shade.kind": "egress"},
        "internal": False,
    }
    engine.gateways[gateway_name] = {
        "egress": egress_name,
        "subnet": "172.30.20.0/28",
        "labels": labels,
        "session": network_name,
    }

    # Redis still reports the capability active: partial provisioning is not usable.
    assert await orchestrator.cleanup_incomplete() == 1
    assert engine.gateways == {}
    assert engine.networks == {}



@pytest.mark.asyncio
async def test_runtime_cleanup_removes_active_but_incomplete_browser_after_crash():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    digest = "e" * 64
    suffix = digest[:24]
    network_name = f"satori-shade-net-{suffix}"
    egress_name = f"satori-shade-egress-{suffix}"
    browser_name = f"satori-shade-browser-{suffix}"
    labels = {
        "io.satori.shade.managed": "true",
        "io.satori.shade.session": digest,
        "io.satori.shade.expires-at": "1900",
        "io.satori.shade.kind": "browser",
    }
    engine.networks[network_name] = {
        "subnet": "172.30.30.0/28",
        "labels": {**labels, "io.satori.shade.kind": "session"},
        "internal": True,
    }
    engine.networks[egress_name] = {
        "subnet": None,
        "labels": {**labels, "io.satori.shade.kind": "egress"},
        "internal": False,
    }
    engine.browsers[browser_name] = {
        "network": network_name,
        "labels": labels,
        "mounts": [],
        "ports": [],
    }

    assert await orchestrator.cleanup_incomplete() == 1
    assert engine.browsers == {}
    assert engine.gateways == {}
    assert engine.networks == {}



@pytest.mark.asyncio
async def test_runtime_cleanup_removes_dead_gateway_even_with_active_browser():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("dead-gateway", 1900.0)
    engine.gateways[runtime.gateway_name]["running"] = False

    assert await orchestrator.cleanup_incomplete() == 1
    assert engine.browsers == {}
    assert engine.gateways == {}
    assert engine.networks == {}



@pytest.mark.asyncio
async def test_runtime_cleanup_removes_dead_browser_even_with_active_gateway():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("dead-browser", 1900.0)
    engine.browsers[runtime.browser_name]["running"] = False

    assert await orchestrator.cleanup_incomplete() == 1
    assert engine.browsers == {}
    assert engine.gateways == {}
    assert engine.networks == {}


@pytest.mark.asyncio
async def test_runtime_does_not_retry_generic_network_creation_failure():
    class FailingNetworkEngine(FakeEngine):
        def __init__(self):
            super().__init__()
            self.attempts = 0

        async def create_network(self, name, subnet, labels, *, internal):
            self.attempts += 1
            raise RuntimeError("Docker daemon unavailable")

    engine = FailingNetworkEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)

    with pytest.raises(ShadeRuntimeError, match="network provisioning failed"):
        await orchestrator.start("network-error", 1900.0)

    assert engine.attempts == 1
    assert engine.removed == []


@pytest.mark.asyncio
async def test_runtime_retries_after_an_actual_subnet_conflict():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    digest = orchestrator._digest("second-session")
    conflicting_subnet = orchestrator._subnet(digest, 0)
    engine.networks["pre-existing-network"] = {
        "subnet": conflicting_subnet,
        "labels": {},
        "internal": True,
    }

    runtime = await orchestrator.start("second-session", 1900.0)

    assert runtime.subnet != conflicting_subnet
    assert runtime.network_name in engine.networks


@pytest.mark.asyncio
async def test_runtime_cleanup_stops_after_controller_lease_is_lost_between_mutations():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("lease-loss", 1900.0)
    managed = (await engine.list_managed())[0]
    checks = 0

    async def assert_owned():
        nonlocal checks
        checks += 1
        if checks == 4:
            raise RuntimeError("controller lease lost")

    with pytest.raises(RuntimeError, match="controller lease lost"):
        await orchestrator._remove(managed, assert_owned=assert_owned)

    # The browser deletion completed; no later container or network mutation starts.
    assert engine.removed == [("browser", runtime.browser_name)]
    assert runtime.gateway_name in engine.gateways
    assert runtime.network_name in engine.networks


@pytest.mark.asyncio
async def test_orphan_network_cleanup_stops_after_controller_lease_loss():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    digests = ("1" * 64, "2" * 64)
    names = []
    for digest in digests:
        name = "satori-shade-net-" + digest[:24]
        names.append(name)
        engine.networks[name] = {
            "subnet": "172.30.40.0/28" if digest.startswith("1") else "172.30.41.0/28",
            "labels": {
                "io.satori.shade.managed": "true",
                "io.satori.shade.session": digest,
                "io.satori.shade.expires-at": "1900",
                "io.satori.shade.kind": "session",
            },
            "internal": True,
        }

    checks = 0

    async def assert_owned():
        nonlocal checks
        checks += 1
        if checks == 6:
            raise RuntimeError("controller lease lost")

    with pytest.raises(RuntimeError, match="controller lease lost"):
        await orchestrator.cleanup_orphan_networks(assert_owned=assert_owned)

    assert names[0] not in engine.networks
    assert names[1] in engine.networks


@pytest.mark.asyncio
async def test_runtime_provisioning_stops_after_controller_lease_loss():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    checks = 0

    async def assert_owned():
        nonlocal checks
        checks += 1
        if checks == 4:
            raise RuntimeError("controller lease lost")

    with pytest.raises(ShadeRuntimeError, match="network provisioning failed"):
        await orchestrator.start(
            "lease-lost-create", 1900.0, assert_owned=assert_owned
        )

    # The confirmed session network is left for the next leased janitor pass.
    assert len(engine.networks) == 1
    assert next(iter(engine.networks)).startswith("satori-shade-net-")
    assert engine.gateways == {}
    assert engine.browsers == {}


@pytest.mark.asyncio
async def test_runtime_identity_rotation_checks_lease_before_replacing_old_runtime():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    old = await orchestrator.start("old-identity", 1900.0)
    checks = 0

    async def assert_owned():
        nonlocal checks
        checks += 1
        if checks == 3:
            raise RuntimeError("controller lease lost")

    with pytest.raises(RuntimeError, match="controller lease lost"):
        await orchestrator.replace_identity(
            "old-identity", "new-identity", 1900.0, assert_owned=assert_owned
        )

    assert old.browser_name in engine.browsers
    assert old.gateway_name in engine.gateways



@pytest.mark.asyncio
async def test_runtime_rolls_back_if_capability_expires_during_readiness():
    now = [1000.0]

    class SlowBrowserEngine(FakeEngine):
        async def wait_browser_ready(self, name, *, assert_owned=None):
            await super().wait_browser_ready(name, assert_owned=assert_owned)
            now[0] = 1901.0

    engine = SlowBrowserEngine()
    orchestrator = make_orchestrator(engine, lambda: now[0])
    with pytest.raises(ShadeRuntimeError, match="expired during runtime provisioning"):
        await orchestrator.start("short-lived-capability", 1900.0)
    assert engine.browsers == {}
    assert engine.gateways == {}
    assert engine.networks == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("expiry", [float("nan"), float("inf"), float("-inf")])
async def test_runtime_rejects_non_finite_capability_expiry(expiry):
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    with pytest.raises(ShadeRuntimeError, match="already expired"):
        await orchestrator.start("invalid-expiry", expiry)
    assert engine.networks == {}


@pytest.mark.asyncio
async def test_runtime_rolls_back_and_preserves_cancellation_during_browser_readiness():
    import asyncio

    class CancelledBrowserEngine(FakeEngine):
        async def wait_browser_ready(self, name, *, assert_owned=None):
            raise asyncio.CancelledError

    engine = CancelledBrowserEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)

    with pytest.raises(asyncio.CancelledError):
        await orchestrator.start("cancelled-capability", 1900.0)

    assert engine.browsers == {}
    assert engine.gateways == {}
    assert engine.networks == {}



@pytest.mark.asyncio
async def test_runtime_cleanup_checks_lease_after_network_inventory_before_deleting():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("inventory-lease-capability", 1900.0)
    checks = 0

    async def lose_after_inventory():
        nonlocal checks
        checks += 1
        if checks == 2:
            raise ShadeRuntimeError("controller lease lost")

    with pytest.raises(ShadeRuntimeError, match="lease lost"):
        await orchestrator._remove(
            ManagedRuntime(
                runtime.session_digest, runtime.network_name,
                runtime.egress_network_name, runtime.gateway_name,
                runtime.browser_name, runtime.expires_at,
            ),
            assert_owned=lose_after_inventory,
        )

    assert engine.container_remove_requests == []
    assert engine.network_remove_requests == []


@pytest.mark.asyncio
async def test_inactive_cleanup_checks_lease_after_inventory_read():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    runtime = await orchestrator.start("inactive-inventory-capability", 1900.0)
    checks = 0

    async def lose_after_inventory():
        nonlocal checks
        checks += 1
        if checks == 2:
            raise ShadeRuntimeError("controller lease lost")

    with pytest.raises(ShadeRuntimeError, match="lease lost"):
        await orchestrator.cleanup_inactive(
            lambda _digest: False,
            assert_owned=lose_after_inventory,
        )

    assert runtime.browser_name in engine.browsers
    assert runtime.gateway_name in engine.gateways
