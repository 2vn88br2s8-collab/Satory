import asyncio

import pytest

from satori.shade_janitor import ShadeRuntimeJanitor


class FakeLease:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def assert_owned(self):
        return None


def lease_provider():
    return FakeLease()


class FakeOrchestrator:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []
        self.session_lease_provider = None
        self.controller_lease = None

    async def cleanup_incomplete(
        self, *, assert_owned=None, session_lease_provider=None, controller_lease=None
    ):
        self.session_lease_provider = session_lease_provider
        self.controller_lease = controller_lease
        if assert_owned is not None:
            await assert_owned()
        self.calls.append("incomplete")
        return 1

    async def cleanup_expired(
        self, is_digest_active=None, *, assert_owned=None, session_lease_provider=None,
        controller_lease=None
    ):
        self.session_lease_provider = session_lease_provider
        if assert_owned is not None:
            await assert_owned()
        self.calls.append("expired")
        if self.fail:
            raise RuntimeError("docker unavailable")
        return 2

    async def cleanup_inactive(
        self, is_digest_active, *, assert_owned=None, session_lease_provider=None,
        controller_lease=None
    ):
        self.session_lease_provider = session_lease_provider
        if assert_owned is not None:
            await assert_owned()
        self.calls.append("inactive")
        return 1

    async def cleanup_orphan_networks(
        self, *, assert_owned=None, session_lease_provider=None, controller_lease=None
    ):
        if assert_owned is not None:
            await assert_owned()
        self.calls.append("orphans")
        return 3


def is_digest_active(_digest):
    return True


@pytest.mark.asyncio
async def test_janitor_reconciles_expired_inactive_and_orphan_resources_under_lease():
    orchestrator = FakeOrchestrator()
    janitor = ShadeRuntimeJanitor(
        orchestrator, lease_provider, is_digest_active, interval_seconds=10
    )

    result = await janitor.run_once()

    assert result.incomplete_runtimes_removed == 1
    assert result.expired_runtimes_removed == 2
    assert result.inactive_runtimes_removed == 1
    assert result.orphan_networks_removed == 3
    assert orchestrator.calls == ["incomplete", "expired", "inactive", "orphans"]
    assert janitor.last_pass_failed is False
    assert orchestrator.controller_lease is not None


@pytest.mark.asyncio
async def test_janitor_passes_session_lease_provider_to_runtime_cleanup():
    orchestrator = FakeOrchestrator()
    janitor = ShadeRuntimeJanitor(
        orchestrator, lease_provider, is_digest_active,
        session_lease_provider=lambda _digest: FakeLease(),
        interval_seconds=10,
    )

    await janitor.run_once()

    assert orchestrator.session_lease_provider is not None
    assert orchestrator.session_lease_provider("a" * 64).__class__ is FakeLease


@pytest.mark.asyncio
async def test_janitor_requires_distributed_lease_provider():
    with pytest.raises(ValueError):
        ShadeRuntimeJanitor(
            FakeOrchestrator(), None, is_digest_active, interval_seconds=10
        )


@pytest.mark.asyncio
async def test_janitor_rejects_unbounded_poll_interval():
    with pytest.raises(ValueError):
        ShadeRuntimeJanitor(
            FakeOrchestrator(), lease_provider, is_digest_active, interval_seconds=1
        )


@pytest.mark.asyncio
async def test_janitor_stops_cleanly_when_signalled():
    orchestrator = FakeOrchestrator()
    janitor = ShadeRuntimeJanitor(
        orchestrator, lease_provider, is_digest_active, interval_seconds=10
    )
    stop = asyncio.Event()
    task = asyncio.create_task(janitor.run(stop))
    await asyncio.sleep(0)
    stop.set()
    await asyncio.wait_for(task, timeout=1)

    assert orchestrator.calls == ["incomplete", "expired", "inactive", "orphans"]


@pytest.mark.asyncio
async def test_janitor_records_transient_failure_for_retry():
    orchestrator = FakeOrchestrator(fail=True)
    janitor = ShadeRuntimeJanitor(
        orchestrator, lease_provider, is_digest_active, interval_seconds=10
    )

    with pytest.raises(RuntimeError):
        await janitor.run_once()

    assert janitor.last_pass_failed is True


@pytest.mark.asyncio
async def test_janitor_marks_cancelled_cleanup_pass_as_failed():
    started = asyncio.Event()

    class BlockingOrchestrator(FakeOrchestrator):
        async def cleanup_incomplete(
            self, *, assert_owned=None, session_lease_provider=None, controller_lease=None
        ):
            started.set()
            await asyncio.Event().wait()

    janitor = ShadeRuntimeJanitor(
        BlockingOrchestrator(), lease_provider, is_digest_active, interval_seconds=10
    )
    task = asyncio.create_task(janitor.run_once())
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert janitor.last_pass_failed is True


@pytest.mark.asyncio
async def test_janitor_clears_failed_flag_after_successful_retry():
    orchestrator = FakeOrchestrator(fail=True)
    janitor = ShadeRuntimeJanitor(
        orchestrator, lease_provider, is_digest_active, interval_seconds=10
    )

    with pytest.raises(RuntimeError, match="docker unavailable"):
        await janitor.run_once()
    assert janitor.last_pass_failed is True

    orchestrator.fail = False
    result = await janitor.run_once()

    assert result.expired_runtimes_removed == 2
    assert janitor.last_pass_failed is False


@pytest.mark.asyncio
async def test_janitor_requires_redis_digest_validator():
    with pytest.raises(ValueError):
        ShadeRuntimeJanitor(FakeOrchestrator(), lease_provider, None)



@pytest.mark.asyncio
async def test_janitor_checks_lease_before_mutating_incomplete_runtime_state():
    class LostLease(FakeLease):
        async def assert_owned(self):
            raise RuntimeError("lease lost")

    orchestrator = FakeOrchestrator()
    janitor = ShadeRuntimeJanitor(
        orchestrator, LostLease, is_digest_active, interval_seconds=10
    )

    with pytest.raises(RuntimeError, match="lease lost"):
        await janitor.run_once()

    assert orchestrator.calls == []
    assert janitor.last_pass_failed is True


@pytest.mark.asyncio
async def test_session_cleanup_guard_binds_exact_controller_and_session_leases():
    from satori.shade_docker_gateway import _FENCING_CONTEXT
    from satori.shade_runtime import _session_cleanup_guard

    class FencedLease(FakeLease):
        def __init__(self, value):
            self.lease_value = value

    controller = FencedLease("controller-capability:17")
    session = FencedLease("session-capability:29")
    digest = "d" * 64

    async with _session_cleanup_guard(
        lambda _digest: session, digest, controller
    ):
        assert _FENCING_CONTEXT.get() == (
            "controller-capability:17",
            "session-capability:29",
            digest,
        )

    assert _FENCING_CONTEXT.get() is None


@pytest.mark.asyncio
async def test_janitor_uses_fenced_system_session_for_global_inventory_reads():
    from satori.shade_docker_gateway import _FENCING_CONTEXT

    class FencedLease(FakeLease):
        def __init__(self, value):
            self.lease_value = value

    class ObservingOrchestrator(FakeOrchestrator):
        def __init__(self):
            super().__init__()
            self.inventory_context = None

        async def cleanup_incomplete(
            self, *, assert_owned=None, session_lease_provider=None, controller_lease=None
        ):
            self.inventory_context = _FENCING_CONTEXT.get()
            return await super().cleanup_incomplete(
                assert_owned=assert_owned,
                session_lease_provider=session_lease_provider,
                controller_lease=controller_lease,
            )

    orchestrator = ObservingOrchestrator()
    janitor = ShadeRuntimeJanitor(
        orchestrator,
        lambda: FencedLease("controller-epoch:7"),
        is_digest_active,
        session_lease_provider=lambda digest: FencedLease("inventory-lease:3"),
        interval_seconds=10,
    )

    await janitor.run_once()

    assert orchestrator.inventory_context == (
        "controller-epoch:7",
        "inventory-lease:3",
        "0" * 64,
    )
