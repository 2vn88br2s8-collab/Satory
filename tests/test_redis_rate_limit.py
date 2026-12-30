from satory.redis_rate_limit import RedisSlidingWindowRateLimiter


class FakeRedis:
    def __init__(self, result=0):
        self.result = result
        self.calls = []

    def eval(self, *args):
        self.calls.append(args)
        return self.result


def test_redis_limiter_uses_atomic_script_and_hashed_subject(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(
        "redis.Redis.from_url", lambda *args, **kwargs: fake
    )
    limiter = RedisSlidingWindowRateLimiter(
        "redis://localhost:6379/0",
        limit=5,
        window_seconds=30,
        namespace="osm",
    )

    assert limiter.check("user-secret-id") is None
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert "redis.call('TIME')" in call[0]
    assert "local cutoff = now - window_ms" in call[0]
    assert call[1] == 1
    assert call[2].startswith("satory:rate:osm:")
    assert "user-secret-id" not in call[2]
    assert call[3] == 30_000
    assert call[4] == 5


def test_redis_limiter_returns_retry_after(monkeypatch):
    fake = FakeRedis(result=17)
    monkeypatch.setattr(
        "redis.Redis.from_url", lambda *args, **kwargs: fake
    )
    limiter = RedisSlidingWindowRateLimiter(
        "redis://localhost:6379/0", limit=1, window_seconds=60
    )

    assert limiter.check("user-1") == 17


def test_ping_checks_redis_connectivity(monkeypatch):
    fake = FakeRedis()
    fake.ping = lambda: True
    monkeypatch.setattr(
        "redis.Redis.from_url", lambda *args, **kwargs: fake
    )
    limiter = RedisSlidingWindowRateLimiter("redis://localhost:6379/0")

    assert limiter.ping() is True
