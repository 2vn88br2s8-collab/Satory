import hashlib  # noqa: I001
import uuid


_CHECK_SCRIPT = """
local key = KEYS[1]
local redis_time = redis.call('TIME')
local now = tonumber(redis_time[1]) * 1000 + math.floor(tonumber(redis_time[2]) / 1000)
local window_ms = tonumber(ARGV[1])
local cutoff = now - window_ms
local limit = tonumber(ARGV[2])
local member = ARGV[3]
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry_ms = math.max(1, tonumber(oldest[2]) + window_ms - now)
  return math.ceil(retry_ms / 1000)
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window_ms)
return 0
"""


class RedisSlidingWindowRateLimiter:
    """Atomic per-subject sliding window shared by all API replicas."""

    def __init__(
        self,
        redis_url: str,
        *,
        limit: int = 60,
        window_seconds: float = 60.0,
        namespace: str = "default",
    ) -> None:
        from redis import Redis

        if not redis_url or limit < 1 or window_seconds <= 0:
            raise ValueError("Redis URL and positive rate-limit settings are required")
        self.limit = limit
        self.window_seconds = window_seconds
        if not namespace or any(
            char not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for char in namespace
        ):
            raise ValueError("rate-limit namespace is invalid")
        self.namespace = namespace
        self._window_ms = max(1, int(window_seconds * 1000))
        self._client = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )

    def check(self, subject: str) -> int | None:
        key = (
            f"satory:rate:{self.namespace}:"
            + hashlib.sha256(subject.encode("utf-8")).hexdigest()
        )
        retry_after = int(
            self._client.eval(
                _CHECK_SCRIPT,
                1,
                key,
                self._window_ms,
                self.limit,
                uuid.uuid4().hex,
            )
        )
        return retry_after or None

    def ping(self) -> bool:
        """Check connectivity for API readiness probes."""
        return bool(self._client.ping())
