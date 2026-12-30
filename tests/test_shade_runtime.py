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
        self.browsers = {}
        self.started = []
        self.removed = []
        self.fail_browser = False

    async def create_network(self, name, subnet, labels):
        if subnet in {item["subnet"] for item in self.networks.values()}:
            raise RuntimeError("subnet conflict")
        self.networks[name] = {"subnet": subnet, "labels": labels}

    async def create_browser(
        self, name, image, network, labels, *, memory_bytes, nano_cpus, pids_limit
    ):
        if self.fail_browser:
            raise RuntimeError("image unavailable")
        assert image == "satori-shade-browser:test"
        assert network in self.networks
        assert memory_bytes == 1_073_741_824
        assert nano_cpus == 1_000_000_000
        assert pids_limit == 256
        self.browsers[name] = {
            "network": network,
            "labels": labels,
            "mounts": [],
            "ports": [],
        }

    async def start_browser(self, name):
        assert name in self.browsers
        self.started.append(name)

    async def remove_browser(self, name):
        self.browsers.pop(name, None)
        self.removed.append(("browser", name))

    async def remove_network(self, name):
        if any(item["network"] == name for item in self.browsers.values()):
            raise RuntimeError("network still in use")
        self.networks.pop(name, None)
        self.removed.append(("network", name))

    async def list_managed(self):
        result = []
        for name, browser in self.browsers.items():
            labels = browser["labels"]
            result.append(
                ManagedRuntime(
                    session_digest=labels["io.satori.shade.session"],
                    network_name=browser["network"],
                    browser_name=name,
                    expires_at=float(labels["io.satori.shade.expires-at"]),
                )
            )
        return result


@pytest.mark.asyncio
async def test_runtime_creates_one_private_network_and_one_browser():
    engine = FakeEngine()
    orchestrator = ShadeSessionOrchestrator(
        engine,
        browser_image="satori-shade-browser:test",
        clock=lambda: 1000.0,
    )

    runtime = await orchestrator.start("capability-a", 1900.0)

    assert runtime.subnet.endswith("/28")
    assert runtime.network_name in engine.networks
    assert runtime.browser_name in engine.browsers
    assert engine.browsers[runtime.browser_name]["network"] == runtime.network_name
    assert engine.browsers[runtime.browser_name]["mounts"] == []
    assert engine.browsers[runtime.browser_name]["ports"] == []
    assert engine.started == [runtime.browser_name]


@pytest.mark.asyncio
async def test_runtime_rejects_expired_capability_and_invalid_token():
    orchestrator = ShadeSessionOrchestrator(
        FakeEngine(),
        browser_image="satori-shade-browser:test",
        clock=lambda: 1000.0,
    )
    with pytest.raises(ShadeRuntimeError):
        await orchestrator.start("capability-a", 999.0)
    with pytest.raises(ShadeRuntimeError):
        await orchestrator.start("snowman-\u2603", 1900.0)


@pytest.mark.asyncio
async def test_runtime_capacity_is_enforced_before_provisioning():
    engine = FakeEngine()
    orchestrator = ShadeSessionOrchestrator(
        engine,
        browser_image="satori-shade-browser:test",
        max_sessions=1,
        clock=lambda: 1000.0,
    )
    await orchestrator.start("capability-a", 1900.0)
    with pytest.raises(ShadeRuntimeCapacityError):
        await orchestrator.start("capability-b", 1900.0)


@pytest.mark.asyncio
async def test_runtime_rolls_back_network_when_browser_creation_fails():
    engine = FakeEngine()
    engine.fail_browser = True
    orchestrator = ShadeSessionOrchestrator(
        engine,
        browser_image="satori-shade-browser:test",
        clock=lambda: 1000.0,
    )

    with pytest.raises(ShadeRuntimeError):
        await orchestrator.start("capability-a", 1900.0)
    assert engine.networks == {}
    assert engine.browsers == {}


@pytest.mark.asyncio
async def test_runtime_stop_removes_browser_before_network():
    engine = FakeEngine()
    orchestrator = ShadeSessionOrchestrator(
        engine,
        browser_image="satori-shade-browser:test",
        clock=lambda: 1000.0,
    )
    runtime = await orchestrator.start("capability-a", 1900.0)

    assert await orchestrator.stop("capability-a") is True
    assert engine.browsers == {}
    assert engine.networks == {}
    assert engine.removed == [
        ("browser", runtime.browser_name),
        ("network", runtime.network_name),
    ]
    assert await orchestrator.stop("capability-a") is False


@pytest.mark.asyncio
async def test_runtime_cleanup_removes_expired_sessions_only():
    engine = FakeEngine()
    orchestrator = ShadeSessionOrchestrator(
        engine,
        browser_image="satori-shade-browser:test",
        clock=lambda: 1000.0,
    )
    expired = await orchestrator.start("expired", 999.0 + 1.0)
    live = await orchestrator.start("live", 2000.0)
    assert expired.expires_at == 1000.0
    assert live.expires_at == 2000.0
    assert await orchestrator.cleanup_expired() == 1
    assert expired.browser_name not in engine.browsers
    assert live.browser_name in engine.browsers


@pytest.mark.asyncio
async def test_runtime_uses_distinct_subnets_for_distinct_capabilities():
    engine = FakeEngine()
    orchestrator = ShadeSessionOrchestrator(
        engine,
        browser_image="satori-shade-browser:test",
        clock=lambda: 1000.0,
    )
    first = await orchestrator.start("capability-a", 1900.0)
    second = await orchestrator.start("capability-b", 1900.0)
    assert first.subnet != second.subnet
