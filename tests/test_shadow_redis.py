import asyncio
import threading
from hashlib import sha256

import pytest

from satory.shadow_redis import (
    RedisShadowSessionBroker,
    ShadowSessionCapacityError,
    ShadowSessionError,
)


class FakeRedis:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def eval(self, *args):
        self.calls.append(args)
        return self.results.pop(0)

    def ping(self):
        return True


def make_broker(monkeypatch, results):
    fake = FakeRedis(results)
    monkeypatch.setattr("redis.Redis.from_url", lambda *args, **kwargs: fake)
    broker = RedisShadowSessionBroker("redis://localhost:6379/0", namespace="test")
    return broker, fake


def test_redis_shadow_create_stores_only_digest_and_expiry(monkeypatch):
    broker, fake = make_broker(monkeypatch, [1_800_000_900_000])

    token, session = broker.create()

    call = fake.calls[0]
    assert call[1] == 1
    assert call[2] == "satory:shadow:test:sessions:v1"
    assert call[3] == 900_000
    assert call[4] == 10_000
    assert call[5] == sha256(token.encode("ascii")).hexdigest()
    assert token not in repr(call)
    assert session.expires_at == 1_800_000_900.0


def test_redis_shadow_validate_and_revoke_use_digest(monkeypatch):
    broker, fake = make_broker(monkeypatch, [1_800_000_900_000, 1])

    assert broker.validate("random-capability").expires_at == 1_800_000_900.0
    assert broker.revoke("random-capability") is True
    digest = sha256(b"random-capability").hexdigest()
    assert fake.calls[0][-1] == digest
    assert fake.calls[1][-1] == digest


def test_redis_shadow_capacity_fails_closed(monkeypatch):
    broker, _ = make_broker(monkeypatch, [-1])

    with pytest.raises(ShadowSessionCapacityError):
        broker.create()


def test_redis_shadow_rejects_malformed_capability(monkeypatch):
    broker, fake = make_broker(monkeypatch, [])

    for token in ("", "snowman-\u2603", "x" * 257):
        with pytest.raises(ShadowSessionError):
            broker.validate(token)
    assert fake.calls == []


def test_redis_shadow_rejects_unsafe_configuration(monkeypatch):
    monkeypatch.setattr("redis.Redis.from_url", lambda *args, **kwargs: FakeRedis([]))
    for kwargs in (
        {"ttl_seconds": 1},
        {"max_sessions": 0},
        {"token_bytes": 16},
        {"namespace": "bad:namespace"},
    ):
        with pytest.raises(ValueError):
            RedisShadowSessionBroker("redis://localhost:6379/0", **kwargs)


def test_redis_shadow_rotate_atomically_replaces_digest_and_preserves_expiry(monkeypatch):
    broker, fake = make_broker(monkeypatch, [1_800_000_900_000])

    new_token, session = broker.rotate("old-capability")

    call = fake.calls[0]
    assert call[1] == 1
    assert call[2] == "satory:shadow:test:sessions:v1"
    assert call[3] == sha256(b"old-capability").hexdigest()
    assert call[4] == sha256(new_token.encode("ascii")).hexdigest()
    assert new_token not in repr(call)
    assert session.expires_at == 1_800_000_900.0


def test_redis_shadow_rotate_rejects_expired_or_missing_capability(monkeypatch):
    broker, fake = make_broker(monkeypatch, [0])

    with pytest.raises(ShadowSessionError):
        broker.rotate("expired-capability")

    assert fake.calls[0][3] == sha256(b"expired-capability").hexdigest()


def test_redis_shadow_rotate_retries_digest_collision(monkeypatch):
    broker, fake = make_broker(monkeypatch, [-1, 1_800_000_900_000])

    new_token, session = broker.rotate("old-capability")

    assert len(fake.calls) == 2
    assert new_token
    assert session.expires_at == 1_800_000_900.0



class FakeLeaseRedis:
    def __init__(self, *, acquired=True):
        self.values = {}
        self.calls = []
        self.counter = 0
        self.acquired = acquired

    def eval(self, script, count, *args):
        self.calls.append(("eval", script, *args))
        if "redis.call('EXISTS'" in script:
            key, fence_key, active_key, token, ttl = args
            if not self.acquired or key in self.values or self.values.get(active_key, 0):
                return [0, 0]
            self.counter += 1
            self.values[fence_key] = self.counter
            self.values[key] = f"{token}:{self.counter}"
            return [1, self.counter]
        if "redis.call('ZADD'" in script:
            key, active_key, lease_value, operation_id, duration = args
            if self.values.get(key) != lease_value:
                return 0
            self.values.setdefault(active_key, set()).add(operation_id)
            return 1
        if "redis.call('ZREM'" in script:
            key, active_key, operation_id = args
            active = self.values.get(active_key, set())
            if operation_id not in active:
                return 0
            active.remove(operation_id)
            return 1
        key, lease_value, *rest = args
        if "PEXPIRE" in script:
            return int(self.values.get(key) == lease_value)
        if "PTTL" in script:
            return int(self.values.get(key) == lease_value)
        if "redis.call('DEL'" in script:
            if self.values.get(key) != lease_value:
                return 0
            del self.values[key]
            return 1
        return 0


@pytest.mark.asyncio
async def test_controller_lease_acquires_renews_checks_and_releases():
    from satory.shadow_redis import RedisShadeControllerLease

    client = FakeLeaseRedis()
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    async with lease:
        assert lease.fencing_token == 1
        await lease.assert_owned()
        assert client.values["shade:controller"] == lease._lease_value
    assert "shade:controller" not in client.values


@pytest.mark.asyncio
async def test_session_lease_waits_for_active_operation_to_drain():
    from satori.shadow_redis import RedisShadeControllerLease

    class BusyThenFreeRedis(FakeLeaseRedis):
        def __init__(self):
            super().__init__(acquired=False)
            self.attempts = 0

        def eval(self, script, count, *args):
            if "redis.call('EXISTS'" in script:
                self.attempts += 1
                if self.attempts >= 2:
                    self.acquired = True
            return super().eval(script, count, *args)

    client = BusyThenFreeRedis()
    lease = RedisShadeControllerLease(
        client, "shade:session", ttl_ms=30_000, acquire_timeout_ms=500
    )
    async with lease:
        assert lease.fencing_token == 1
    assert client.attempts >= 2


@pytest.mark.asyncio
async def test_session_lease_has_bounded_drain_wait():
    from satori.shadow_redis import (
        RedisShadeControllerLease,
        ShadeControllerLeaseError,
    )

    lease = RedisShadeControllerLease(
        FakeLeaseRedis(acquired=False), "shade:session",
        ttl_ms=30_000, acquire_timeout_ms=50,
    )
    with pytest.raises(ShadeControllerLeaseError, match="holds the lease"):
        await lease.__aenter__()


@pytest.mark.asyncio
async def test_controller_lease_rejects_second_controller():
    from satory.shadow_redis import (
        RedisShadeControllerLease,
        ShadeControllerLeaseError,
    )

    client = FakeLeaseRedis(acquired=False)
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    with pytest.raises(ShadeControllerLeaseError):
        await lease.__aenter__()


@pytest.mark.asyncio
async def test_controller_lease_detects_lost_ownership():
    from satory.shadow_redis import (
        RedisShadeControllerLease,
        ShadeControllerLeaseError,
    )

    client = FakeLeaseRedis()
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    async with lease:
        client.values["shade:controller"] = "another-owner"
        with pytest.raises(ShadeControllerLeaseError):
            await lease.assert_owned()


def test_redis_shadow_checks_runtime_digest_activity_without_raw_capability(monkeypatch):
    broker, fake = make_broker(monkeypatch, [1, 0])
    digest = sha256(b"opaque-capability").hexdigest()

    assert broker.is_digest_active(digest) is True
    assert broker.is_digest_active(digest) is False
    assert fake.calls[0][1] == 1
    assert fake.calls[0][2] == "satory:shadow:test:sessions:v1"
    assert fake.calls[0][3] == digest


def test_redis_shadow_rejects_malformed_runtime_digest(monkeypatch):
    broker, fake = make_broker(monkeypatch, [])

    with pytest.raises(ShadowSessionError):
        broker.is_digest_active("not-a-digest")

    assert fake.calls == []



def test_redis_shadow_session_lease_for_digest_validates_and_reuses_key(monkeypatch):
    broker, _fake = make_broker(monkeypatch, [])
    digest = sha256(b"opaque-session-capability").hexdigest()

    by_token = broker.session_lease("opaque-session-capability")
    by_digest = broker.session_lease_for_digest(digest)

    assert by_token._key == by_digest._key
    assert by_token._fence_key == by_digest._fence_key
    with pytest.raises(ShadowSessionError, match="Invalid Shade session digest"):
        broker.session_lease_for_digest("not-a-digest")


def test_redis_shadow_session_lease_is_scoped_to_capability_digest(monkeypatch):
    from satori.shadow_redis import RedisShadeControllerLease

    fake = FakeRedis([])
    monkeypatch.setattr("redis.Redis.from_url", lambda *args, **kwargs: fake)
    broker = RedisShadowSessionBroker("redis://localhost:6379/0", namespace="test")

    lease = broker.session_lease("opaque-session-capability")

    assert isinstance(lease, RedisShadeControllerLease)
    assert lease._key == (
        "satory:shadow:test:sessions:v1:session:"
        + sha256(b"opaque-session-capability").hexdigest()
    )
    # Session operations use an independent fencing domain.
    assert lease._fence_key == (
        "satory:shadow:test:sessions:v1:session:"
        + sha256(b"opaque-session-capability").hexdigest() + ":fence"
    )



@pytest.mark.asyncio
async def test_controller_lease_cancellation_during_atomic_acquisition():
    from satori.shadow_redis import RedisShadeControllerLease

    entered = threading.Event()
    resume = threading.Event()

    class BlockingRedis(FakeLeaseRedis):
        def eval(self, script, count, *args):
            if "redis.call('EXISTS'" in script:
                entered.set()
                assert resume.wait(timeout=2)
            return super().eval(script, count, *args)

    client = BlockingRedis()
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    task = asyncio.create_task(lease.__aenter__())

    assert await asyncio.to_thread(entered.wait, 1)
    task.cancel()
    resume.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert "shade:controller" not in client.values



@pytest.mark.asyncio
async def test_controller_lease_double_cancellation_still_waits_for_release():
    from satori.shadow_redis import RedisShadeControllerLease

    entered = threading.Event()
    resume = threading.Event()

    class BlockingReleaseRedis(FakeLeaseRedis):
        def eval(self, script, count, key, token, *args):
            if "redis.call('DEL'" in script:
                entered.set()
                assert resume.wait(timeout=2)
            return super().eval(script, count, key, token, *args)

    client = BlockingReleaseRedis()
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    await lease.__aenter__()
    task = asyncio.create_task(lease.__aexit__(None, None, None))
    assert await asyncio.to_thread(entered.wait, 1)
    task.cancel()
    task.cancel()
    resume.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert "shade:controller" not in client.values


@pytest.mark.asyncio
async def test_controller_lease_cancellation_during_release_waits_for_redis_cleanup():
    from satori.shadow_redis import RedisShadeControllerLease

    entered = threading.Event()
    resume = threading.Event()

    class BlockingReleaseRedis(FakeLeaseRedis):
        def eval(self, script, count, key, token, *args):
            if "redis.call('DEL'" in script:
                entered.set()
                assert resume.wait(timeout=2)
            return super().eval(script, count, key, token, *args)

    client = BlockingReleaseRedis()
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    await lease.__aenter__()

    task = asyncio.create_task(lease.__aexit__(None, None, None))
    assert await asyncio.to_thread(entered.wait, 1)
    task.cancel()
    resume.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert "shade:controller" not in client.values



@pytest.mark.asyncio
async def test_docker_operation_registration_is_bound_to_current_lease():
    from satori.shadow_redis import RedisShadeControllerLease

    client = FakeLeaseRedis()
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    await lease.__aenter__()
    operation_id = "operation_0123456789"
    assert await lease.begin_docker_operation(operation_id)
    assert operation_id in client.values["shade:controller:docker-active"]
    assert await lease.end_docker_operation(operation_id)
    assert not client.values["shade:controller:docker-active"]
    await lease.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_docker_operation_registration_rejects_stale_lease():
    from satori.shadow_redis import RedisShadeControllerLease

    client = FakeLeaseRedis()
    lease = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    await lease.__aenter__()
    client.values["shade:controller"] = "successor:2"
    assert not await lease.begin_docker_operation("operation_0123456789")
    await lease.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_successor_lease_waits_until_docker_operation_drains():
    from satori.shadow_redis import RedisShadeControllerLease

    client = FakeLeaseRedis()
    first = RedisShadeControllerLease(client, "shade:controller", ttl_ms=30_000)
    await first.__aenter__()
    operation_id = "operation_0123456789"
    assert await first.begin_docker_operation(operation_id)
    # Model an expired lease whose admitted Docker operation is still in flight.
    client.values.pop("shade:controller")
    second = RedisShadeControllerLease(
        client, "shade:controller", ttl_ms=30_000, acquire_timeout_ms=50
    )
    with pytest.raises(Exception, match="another Shade operation"):
        await second.__aenter__()
    assert await first.end_docker_operation(operation_id)
    # The old lease release is token-checked and cannot release the successor.
    await first.__aexit__(None, None, None)


def test_controller_lease_waits_for_bounded_prior_operation_drain(monkeypatch):
    broker, _fake = make_broker(monkeypatch, [])
    lease = broker.controller_lease()

    assert lease._acquire_timeout_ms == 130_000
    assert lease._key == "satory:shadow:default:sessions:v1:controller-lease"


def test_redis_docker_operation_registration_rejects_duplicate_and_preserves_latest_ttl():
    from satori.shadow_redis import _DOCKER_OPERATION_BEGIN_SCRIPT

    assert "if inserted ~= 1 then return 0 end" in _DOCKER_OPERATION_BEGIN_SCRIPT
    assert "ZREVRANGE" in _DOCKER_OPERATION_BEGIN_SCRIPT
    assert "tonumber(latest[2]) - now + 30000" in _DOCKER_OPERATION_BEGIN_SCRIPT
    assert "tonumber(ARGV[3]) + 30000" not in _DOCKER_OPERATION_BEGIN_SCRIPT
