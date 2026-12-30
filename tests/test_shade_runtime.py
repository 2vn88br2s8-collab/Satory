from __future__ import annotations

import pytest

from satori.shade_runtime import (
    ManagedRuntime,
    ShadeRuntimeCapacityError,
    ShadeRuntimeError,
    ShadeSessionOrchestrator,
)


class FakeEngine:
    def __init__(self):
        self.networks = {}
        self.gateways = {}
        self.browsers = {}
        self.started = []
        self.removed = []
        self.fail_browser = False

    async def create_network(self, name, subnet, labels, *, internal):
        used = {item["subnet"] for item in self.networks.values() if item["subnet"]}
        if subnet and subnet in used:
            raise RuntimeError("subnet conflict")
        self.networks[name] = {"subnet": subnet, "labels": labels, "internal": internal}

    async def create_gateway(self, name, image, egress_network, subnet, labels, *,
                             memory_bytes, pids_limit, transport="direct", bridge_lines=()):
        assert image == "satori-shade-tor:test"
        assert egress_network in self.networks
        assert self.networks[egress_network]["internal"] is False
        assert memory_bytes == 536_870_912 and pids_limit == 128
        assert transport == "direct" and bridge_lines == ()
        self.gateways[name] = {"egress": egress_network, "subnet": subnet, "labels": labels}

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

    async def wait_gateway_ready(self, name):
        assert name in self.gateways
        self.started.append(("gateway-ready", name))

    async def start_browser(self, name):
        assert name in self.browsers
        self.started.append(("browser", name))

    async def remove_container(self, name):
        if name in self.browsers:
            self.browsers.pop(name)
            self.removed.append(("browser", name))
        elif name in self.gateways:
            self.gateways.pop(name)
            self.removed.append(("gateway", name))

    async def remove_network(self, name):
        if any(item["network"] == name for item in self.browsers.values()):
            raise RuntimeError("browser still attached")
        if any(item.get("session") == name for item in self.gateways.values()):
            raise RuntimeError("gateway still attached")
        self.networks.pop(name, None)
        self.removed.append(("network", name))

    async def list_managed(self):
        result = []
        for name, browser in self.browsers.items():
            labels = browser["labels"]
            suffix = name.removeprefix("satori-shade-browser-")
            result.append(ManagedRuntime(
                labels["io.satori.shade.session"], browser["network"],
                f"satori-shade-egress-{suffix}", f"satori-shade-tor-{suffix}",
                name, float(labels["io.satori.shade.expires-at"]),
            ))
        return result


def make_orchestrator(engine, clock):
    return ShadeSessionOrchestrator(
        engine, browser_image="satori-shade-browser:test",
        gateway_image="satori-shade-tor:test", clock=clock,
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
        ("browser", runtime.browser_name)
    ]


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
async def test_runtime_assigns_distinct_subnets_to_distinct_capabilities():
    engine = FakeEngine()
    orchestrator = make_orchestrator(engine, lambda: 1000.0)
    first = await orchestrator.start("capability-a", 1900.0)
    second = await orchestrator.start("capability-b", 1900.0)
    assert first.subnet != second.subnet
