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

