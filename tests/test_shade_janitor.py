import asyncio

import pytest

from satori.shade_janitor import ShadeRuntimeJanitor


class FakeOrchestrator:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []

    async def cleanup_expired(self):
        self.calls.append("expired")
        if self.fail:
            raise RuntimeError("docker unavailable")
        return 2

    async def cleanup_orphan_networks(self):
        self.calls.append("orphans")
        return 3


@pytest.mark.asyncio
async def test_janitor_runs_expired_and_orphan_cleanup():
    orchestrator = FakeOrchestrator()
    janitor = ShadeRuntimeJanitor(orchestrator, interval_seconds=10)

    result = await janitor.run_once()

    assert result.expired_runtimes_removed == 2
    assert result.orphan_networks_removed == 3
    assert orchestrator.calls == ["expired", "orphans"]
    assert janitor.last_pass_failed is False


@pytest.mark.asyncio
async def test_janitor_rejects_unbounded_poll_interval():
    with pytest.raises(ValueError):
        ShadeRuntimeJanitor(FakeOrchestrator(), interval_seconds=1)


@pytest.mark.asyncio
async def test_janitor_stops_cleanly_when_signalled():
    orchestrator = FakeOrchestrator()
    janitor = ShadeRuntimeJanitor(orchestrator, interval_seconds=10)
    stop = asyncio.Event()
    task = asyncio.create_task(janitor.run(stop))
    await asyncio.sleep(0)
    stop.set()
    await asyncio.wait_for(task, timeout=1)

    assert orchestrator.calls == ["expired", "orphans"]


@pytest.mark.asyncio
async def test_janitor_retries_after_transient_failure():
    orchestrator = FakeOrchestrator(fail=True)
    janitor = ShadeRuntimeJanitor(orchestrator, interval_seconds=10)

    with pytest.raises(RuntimeError):
        await janitor.run_once()

    assert janitor.last_pass_failed is False
