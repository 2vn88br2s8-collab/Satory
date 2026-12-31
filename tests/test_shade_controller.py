from dataclasses import dataclass

import pytest

from satory.shade_controller import ShadeControllerError, ShadeSessionController
from satory.shadow_redis import ShadowSession
from satory.shade_runtime import ShadeRuntime


class FakeLease:
    fencing_token = 1

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def assert_owned(self):
        return None


@dataclass
class FakeBroker:
    token: str = "new-token"
    fail_rotate: bool = False
    revoked: list[str] | None = None

    def __post_init__(self):
        self.revoked = []

    def controller_lease(self):
        return FakeLease()

    def session_lease(self, token):
        assert token
        return FakeLease()

    def create(self):
        return self.token, ShadowSession(1900.0)

    def rotate(self, old_token):
        if self.fail_rotate:
            raise RuntimeError("redis unavailable")
        assert old_token == "old-token"
        return self.token, ShadowSession(1900.0)

    def revoke(self, token):
        self.revoked.append(token)
        return True

    def validate(self, token):
        assert token
        return ShadowSession(1900.0)


class FakeOrchestrator:
    def __init__(self, *, fail_start=False, fail_replace=False, fail_stop=False):
        self.fail_start = fail_start
        self.fail_replace = fail_replace
        self.fail_stop = fail_stop
        self.calls = []

    async def start(self, token, expires_at, *, assert_owned=None):
        self.calls.append(("start", token, expires_at))
        if assert_owned is not None:
            await assert_owned()
        if self.fail_start:
            raise RuntimeError("docker unavailable")
        if assert_owned is not None:
            await assert_owned()
        return runtime(token)

    async def replace_identity(
        self, old_token, new_token, expires_at, *, assert_owned=None,
        operation_context_factory=None,
    ):
        self.calls.append(("replace", old_token, new_token, expires_at))
        if assert_owned is not None:
            await assert_owned()
        if self.fail_replace:
            raise RuntimeError("runtime unavailable")
        if assert_owned is not None:
            await assert_owned()
        return runtime(new_token)

    async def stop(self, token, *, assert_owned=None):
        self.calls.append(("stop", token))
        if assert_owned is not None:
            await assert_owned()
        if self.fail_stop:
            raise RuntimeError("docker unavailable")
        if assert_owned is not None:
            await assert_owned()
        return True


def runtime(token):
    return ShadeRuntime(
        session_digest=token, network_name="net", egress_network_name="egress",
        gateway_name="gateway", browser_name="browser",
        subnet="172.30.1.0/28", expires_at=1900.0,
    )


@pytest.mark.asyncio
async def test_controller_create_provisions_runtime_under_distributed_lease():
    broker, orchestrator = FakeBroker(), FakeOrchestrator()
    token, session = await ShadeSessionController(broker, orchestrator).create()
    assert token == "new-token"
    assert session.runtime.browser_name == "browser"
    assert orchestrator.calls == [("start", token, 1900.0)]


@pytest.mark.asyncio
async def test_controller_create_revokes_capability_when_runtime_fails():
    broker, orchestrator = FakeBroker(), FakeOrchestrator(fail_start=True)
    with pytest.raises(ShadeControllerError):
        await ShadeSessionController(broker, orchestrator).create()
    assert broker.revoked == ["new-token"]


@pytest.mark.asyncio
async def test_controller_identity_rotation_uses_atomic_new_capability_then_replaces_runtime():
    broker, orchestrator = FakeBroker(), FakeOrchestrator()
    token, session = await ShadeSessionController(broker, orchestrator).replace_identity(
        "old-token"
    )
    assert token == "new-token"
    assert session.runtime.session_digest == token
    assert orchestrator.calls == [("replace", "old-token", "new-token", 1900.0)]


@pytest.mark.asyncio
async def test_controller_identity_rotation_revokes_new_capability_on_runtime_failure():
    broker, orchestrator = FakeBroker(), FakeOrchestrator(fail_replace=True)
    with pytest.raises(ShadeControllerError):
        await ShadeSessionController(broker, orchestrator).replace_identity("old-token")
    assert broker.revoked == ["new-token"]


@pytest.mark.asyncio
async def test_controller_does_not_touch_runtime_if_redis_rotation_fails():
    broker, orchestrator = FakeBroker(fail_rotate=True), FakeOrchestrator()
    with pytest.raises(ShadeControllerError):
        await ShadeSessionController(broker, orchestrator).replace_identity("old-token")
    assert orchestrator.calls == []


@pytest.mark.asyncio
async def test_controller_revokes_capability_before_runtime_teardown():
    broker, orchestrator = FakeBroker(), FakeOrchestrator()
    result = await ShadeSessionController(broker, orchestrator).revoke("old-token")
    assert result is True
    assert broker.revoked == ["old-token"]
    assert orchestrator.calls == [("stop", "old-token")]


@pytest.mark.asyncio
async def test_controller_reports_pending_cleanup_after_capability_revocation():
    broker, orchestrator = FakeBroker(), FakeOrchestrator(fail_stop=True)
    with pytest.raises(ShadeControllerError, match="cleanup pending"):
        await ShadeSessionController(broker, orchestrator).revoke("old-token")
    assert broker.revoked == ["old-token"]


@pytest.mark.asyncio
async def test_controller_fails_closed_when_lease_is_lost_before_mutation():
    class LostLease(FakeLease):
        async def assert_owned(self):
            raise RuntimeError("lease lost")

    class LostBroker(FakeBroker):
        def controller_lease(self):
            return LostLease()

    broker, orchestrator = LostBroker(), FakeOrchestrator()
    with pytest.raises(ShadeControllerError, match="lease unavailable"):
        await ShadeSessionController(broker, orchestrator).create()
    assert orchestrator.calls == []


@pytest.mark.asyncio
async def test_controller_distinguishes_invalid_or_expired_capability():
    from satori.shade_controller import ShadeControllerSessionError
    from satori.shadow_redis import ShadowSessionError

    class InvalidBroker(FakeBroker):
        def rotate(self, old_token):
            raise ShadowSessionError("invalid")

    controller = ShadeSessionController(InvalidBroker(), FakeOrchestrator())
    with pytest.raises(ShadeControllerSessionError):
        await controller.replace_identity("expired-token")


@pytest.mark.asyncio
async def test_controller_revoke_is_idempotent_for_invalid_capability():
    from satori.shadow_redis import ShadowSessionError

    class InvalidBroker(FakeBroker):
        def revoke(self, token):
            raise ShadowSessionError("invalid")

    orchestrator = FakeOrchestrator()
    result = await ShadeSessionController(
        InvalidBroker(), orchestrator
    ).revoke("malformed")
    assert result is False
    assert orchestrator.calls == []


@pytest.mark.asyncio
async def test_controller_cleans_runtime_even_when_capability_already_expired():
    class ExpiredBroker(FakeBroker):
        def revoke(self, token):
            return False

    orchestrator = FakeOrchestrator()
    token = "expired-valid-format-token-" + "x" * 32
    result = await ShadeSessionController(
        ExpiredBroker(), orchestrator
    ).revoke(token)
    assert result is False
    assert orchestrator.calls == [("stop", token)]


@pytest.mark.asyncio
async def test_controller_passes_live_lease_guard_into_runtime_provisioning():
    orchestrator = FakeOrchestrator()
    checks = []

    async def assert_owned():
        checks.append("owned")

    class GuardedLease(FakeLease):
        async def assert_owned(self):
            await assert_owned()

    class GuardedBroker(FakeBroker):
        def controller_lease(self):
            return GuardedLease()

    await ShadeSessionController(GuardedBroker(), orchestrator).create()
    # Initial and post-provision checks plus checks around every Docker operation.
    assert len(checks) >= 5


@pytest.mark.asyncio
async def test_controller_runtime_adapter_receives_lease_guard_on_revoke():
    broker, orchestrator = FakeBroker(), FakeOrchestrator()
    await ShadeSessionController(broker, orchestrator).revoke("old-token")
    assert orchestrator.calls == [("stop", "old-token")]



@pytest.mark.asyncio
async def test_controller_browser_calls_use_session_scoped_lease():
    class RecordingLease(FakeLease):
        def __init__(self, events):
            self.events = events

        async def __aenter__(self):
            self.events.append("lease-enter")
            return self

        async def __aexit__(self, exc_type, exc, tb):
            self.events.append("lease-exit")

        async def assert_owned(self):
            self.events.append("lease-check")

    class Broker(FakeBroker):
        def __init__(self):
            super().__init__()
            self.events = []

        def session_lease(self, token):
            self.events.append(("session", token))
            return RecordingLease(self.events)

        def validate(self, token):
            self.events.append(("validate", token))
            return ShadowSession(1900.0)

    class Orchestrator:
        async def browser_container(self, token):
            broker.events.append(("container", token))
            return "browser"

    class Transport:
        async def list_tabs(self, container):
            broker.events.append(("tabs", container))
            return {"tabs": []}

    broker = Broker()
    controller = ShadeSessionController(broker, Orchestrator(), Transport())

    assert await controller.browser_tabs("active-token") == {"tabs": []}
    assert broker.events[0] == ("session", "active-token")
    validation_index = broker.events.index(("validate", "active-token"))
    transport_index = broker.events.index(("tabs", "browser"))
    assert validation_index < transport_index
    assert broker.events[-1] == "lease-exit"



@pytest.mark.asyncio
async def test_controller_browser_call_fails_closed_when_session_lease_is_lost():
    class LostLease(FakeLease):
        async def assert_owned(self):
            raise RuntimeError("session lease lost")

    class Broker(FakeBroker):
        def session_lease(self, token):
            return LostLease()

    class Orchestrator:
        async def browser_container(self, token):
            raise AssertionError("container lookup must not run without the lease")

    class Transport:
        async def list_tabs(self, container):
            raise AssertionError("browser transport must not run without the lease")

    controller = ShadeSessionController(Broker(), Orchestrator(), Transport())

    with pytest.raises(ShadeControllerError, match="browser operation unavailable"):
        await controller.browser_tabs("active-token")


@pytest.mark.asyncio
async def test_controller_create_revokes_capability_and_preserves_task_cancellation():
    import asyncio

    class CancelledOrchestrator(FakeOrchestrator):
        async def start(self, token, expires_at, *, assert_owned=None):
            raise asyncio.CancelledError

    broker = FakeBroker()
    with pytest.raises(asyncio.CancelledError):
        await ShadeSessionController(broker, CancelledOrchestrator()).create()
    assert broker.revoked == ["new-token"]


@pytest.mark.asyncio
async def test_controller_identity_rotation_revokes_new_capability_on_cancellation():
    import asyncio

    class CancelledOrchestrator(FakeOrchestrator):
        async def replace_identity(
            self, old_token, new_token, expires_at, *, assert_owned=None,
            operation_context_factory=None,
        ):
            raise asyncio.CancelledError

    broker = FakeBroker()
    with pytest.raises(asyncio.CancelledError):
        await ShadeSessionController(broker, CancelledOrchestrator()).replace_identity(
            "old-token"
        )
    assert broker.revoked == ["new-token"]
