"""Shared, volatile Redis-backed capabilities for anonymous Shade sessions.

Only SHA-256 digests and expiry timestamps are stored. No identity, network,
device, destination, or browsing metadata is accepted by this interface.
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any

_CREATE_SCRIPT = """
local key = KEYS[1]
local parts = redis.call('TIME')
local now = tonumber(parts[1]) * 1000 + math.floor(tonumber(parts[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, '-inf', now)
if redis.call('ZCARD', key) >= tonumber(ARGV[2]) then
  return -1
end
local expiry = now + tonumber(ARGV[1])
if redis.call('ZADD', key, 'NX', expiry, ARGV[3]) == 0 then
  return -2
end
redis.call('PEXPIRE', key, tonumber(ARGV[1]))
return expiry
"""

_VALIDATE_SCRIPT = """
local key = KEYS[1]
local expiry = redis.call('ZSCORE', key, ARGV[1])
if not expiry then
  return 0
end
local parts = redis.call('TIME')
local now = tonumber(parts[1]) * 1000 + math.floor(tonumber(parts[2]) / 1000)
if tonumber(expiry) <= now then
  redis.call('ZREM', key, ARGV[1])
  return 0
end
return expiry
"""

_REVOKE_SCRIPT = """
return redis.call('ZREM', KEYS[1], ARGV[1])
"""

_IS_ACTIVE_DIGEST_SCRIPT = """
local key = KEYS[1]
local expiry = redis.call('ZSCORE', key, ARGV[1])
if not expiry then
  return 0
end
local parts = redis.call('TIME')
local now = tonumber(parts[1]) * 1000 + math.floor(tonumber(parts[2]) / 1000)
if tonumber(expiry) <= now then
  redis.call('ZREM', key, ARGV[1])
  return 0
end
return 1
"""

_ROTATE_SCRIPT = """
local key = KEYS[1]
local old_digest = ARGV[1]
local new_digest = ARGV[2]
local expiry = redis.call('ZSCORE', key, old_digest)
if not expiry then
  return 0
end
local parts = redis.call('TIME')
local now = tonumber(parts[1]) * 1000 + math.floor(tonumber(parts[2]) / 1000)
if tonumber(expiry) <= now then
  redis.call('ZREM', key, old_digest)
  return 0
end
if redis.call('ZSCORE', key, new_digest) then
  return -1
end
redis.call('ZADD', key, 'NX', expiry, new_digest)
redis.call('ZREM', key, old_digest)
return expiry
"""

_LEASE_ACQUIRE_SCRIPT = """
-- A successor may not acquire a lease while a Docker request admitted under
-- the previous lease is still active. Expired operation records are pruned;
-- the gateway enforces a shorter hard request deadline than this grace window.
local lease_clock = redis.call('TIME')
local lease_now = tonumber(lease_clock[1]) * 1000 + math.floor(tonumber(lease_clock[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', lease_now)
if redis.call('EXISTS', KEYS[1]) == 1 or redis.call('ZCARD', KEYS[3]) > 0 then
  return {0, 0}
end
local epoch = redis.call('INCR', KEYS[2])
local value = ARGV[1] .. ':' .. tostring(epoch)
redis.call('SET', KEYS[1], value, 'PX', tonumber(ARGV[2]))
return {1, epoch}
"""

_LEASE_RENEW_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
return redis.call('PEXPIRE', KEYS[1], ARGV[2])
"""

_LEASE_RELEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
return redis.call('DEL', KEYS[1])
"""

_LEASE_OWNED_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
local ttl = redis.call('PTTL', KEYS[1])
if ttl < tonumber(ARGV[2]) then
  return 0
end
return 1
"""

_DOCKER_OPERATION_BEGIN_SCRIPT = """
-- Admission is atomic with lease ownership validation. The sorted-set entry
-- pins this fencing domain until the complete upstream Docker response drains.
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
local parts = redis.call('TIME')
local now = tonumber(parts[1]) * 1000 + math.floor(tonumber(parts[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', now)
local inserted = redis.call('ZADD', KEYS[2], 'NX', now + tonumber(ARGV[3]), ARGV[2])
if inserted ~= 1 then return 0 end
local latest = redis.call('ZREVRANGE', KEYS[2], 0, 0, 'WITHSCORES')
local ttl = tonumber(latest[2]) - now + 30000
if ttl > 0 then redis.call('PEXPIRE', KEYS[2], ttl) end
return 1
"""

_DOCKER_OPERATION_END_SCRIPT = """
return redis.call('ZREM', KEYS[2], ARGV[1])
"""


@dataclass(frozen=True, slots=True)
class ShadowSession:
    """Non-identifying session expiry returned after capability validation."""

    expires_at: float


class ShadowSessionError(Exception):
    """Base error for rejected or unavailable Shadow session operations."""


class ShadowSessionCapacityError(ShadowSessionError):
    """Raised when the shared volatile session store is full."""


class ShadeControllerLeaseError(ShadowSessionError):
    """The exclusive distributed Shade controller lease is unavailable or lost."""


class RedisShadeControllerLease:
    """Renewable exclusive controller lease with a monotonic fencing generation.

    The generation is exposed for audit/diagnostics. The isolated Docker gateway
    validates the exact lease value and pins active operations in Redis before
    forwarding; keep one controller and gateway replica until failover chaos tests
    prove the distributed boundary under Redis and daemon faults.
    """

    def __init__(
        self, client: Any, key: str, *, ttl_ms: int = 30_000,
        fence_key: str | None = None, acquire_timeout_ms: int = 0,
    ) -> None:
        if not 30_000 <= ttl_ms <= 900_000:
            raise ValueError("Shade controller lease TTL is outside the allowed range")
        if not 0 <= acquire_timeout_ms <= 180_000:
            raise ValueError("Shade lease acquisition wait is outside the allowed range")
        self._client = client
        self._key = key
        self._fence_key = fence_key or key + ":fence"
        self._ttl_ms = ttl_ms
        self._acquire_timeout_ms = acquire_timeout_ms
        self._token = secrets.token_urlsafe(32)
        self.fencing_token: int | None = None
        self._lease_value: str | None = None
        self._heartbeat: asyncio.Task[None] | None = None
        self._lost = asyncio.Event()

    @staticmethod
    async def _drain_task(task: asyncio.Task[Any]) -> bool:
        """Wait for a cleanup worker even if the caller is cancelled repeatedly."""
        interrupted = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                interrupted = True
        task.result()
        return interrupted

    async def _release_owned(self) -> None:
        """Release only this lease token, including during interrupted acquisition."""
        if self._lease_value is not None:
            await asyncio.to_thread(
                self._client.eval, _LEASE_RELEASE_SCRIPT, 1,
                self._key, self._lease_value,
            )

    @property
    def lease_value(self) -> str | None:
        """Exact Redis lease value used for per-operation fencing admission."""
        return self._lease_value

    @property
    def lease_key(self) -> str:
        """Redis key for this fencing domain; never expose the capability itself."""
        return self._key

    async def __aenter__(self) -> "RedisShadeControllerLease":
        # Lease ownership and epoch allocation are one Redis operation. A stalled
        # caller cannot obtain a newer epoch after its lease has expired.
        deadline = asyncio.get_running_loop().time() + self._acquire_timeout_ms / 1000
        while True:
            acquire_task = asyncio.create_task(asyncio.to_thread(
                self._client.eval,
                _LEASE_ACQUIRE_SCRIPT,
                3,
                self._key,
                self._fence_key,
                self._key + ":docker-active",
                self._token,
                self._ttl_ms,
            ))
            try:
                result = await asyncio.shield(acquire_task)
            except asyncio.CancelledError:
                try:
                    result = await acquire_task
                    if result and int(result[0]):
                        self.fencing_token = int(result[1])
                        self._lease_value = f"{self._token}:{self.fencing_token}"
                        release_task = asyncio.create_task(self._release_owned())
                        try:
                            await self._drain_task(release_task)
                        except Exception:
                            pass
                except Exception:
                    # Redis TTL bounds any cleanup failure after cancellation.
                    pass
                raise
            if result and int(result[0]):
                break
            if asyncio.get_running_loop().time() >= deadline:
                raise ShadeControllerLeaseError("another Shade operation holds the lease")
            await asyncio.sleep(min(0.05, max(0, deadline - asyncio.get_running_loop().time())))
        self.fencing_token = int(result[1])
        self._lease_value = f"{self._token}:{self.fencing_token}"
        self._heartbeat = asyncio.create_task(self._renew_loop())
        return self

    async def _renew_loop(self) -> None:
        interval = min(8.0, self._ttl_ms / 3000)
        while True:
            await asyncio.sleep(interval)
            try:
                renewed = await asyncio.to_thread(
                    self._client.eval,
                    _LEASE_RENEW_SCRIPT,
                    1,
                    self._key,
                    self._lease_value,
                    self._ttl_ms,
                )
            except Exception:
                # A transient Redis outage must not permanently kill renewal.
                # Keep retrying; assert_owned rejects work if the lease actually
                # expires or Redis remains unavailable.
                await asyncio.sleep(min(2.0, max(0.25, interval / 5)))
                continue
            if not renewed:
                self._lost.set()
                return

    async def assert_owned(self) -> None:
        if self._lost.is_set():
            raise ShadeControllerLeaseError("Shade controller lease was lost")
        owned = await asyncio.to_thread(
            self._client.eval, _LEASE_OWNED_SCRIPT, 1,
            self._key, self._lease_value, 5_000,
        )
        if not owned:
            self._lost.set()
            raise ShadeControllerLeaseError("Shade controller lease was lost")

    async def begin_docker_operation(
        self, operation_id: str, *, max_duration_ms: int = 120_000
    ) -> bool:
        """Atomically admit one bounded Docker request under this exact lease.

        The gateway's equivalent Lua admission path registers both controller and
        session domains and releases only after the response/exec stream drains.
        This helper remains available for in-process adapters and tests.
        """
        if (
            not isinstance(operation_id, str)
            or not 16 <= len(operation_id) <= 128
            or any(
                ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
                for ch in operation_id
            )
        ):
            raise ValueError("invalid Docker operation identity")
        if not 1_000 <= max_duration_ms <= 300_000:
            raise ValueError("Docker operation duration is outside the allowed range")
        if self._lost.is_set() or self._lease_value is None:
            return False
        admitted = await asyncio.to_thread(
            self._client.eval,
            _DOCKER_OPERATION_BEGIN_SCRIPT,
            2,
            self._key,
            self._key + ":docker-active",
            self._lease_value,
            operation_id,
            max_duration_ms,
        )
        return bool(admitted)

    async def end_docker_operation(self, operation_id: str) -> bool:
        """Release a gateway operation registration after its full response drains."""
        if (
            not isinstance(operation_id, str)
            or not 16 <= len(operation_id) <= 128
            or any(
                ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
                for ch in operation_id
            )
        ):
            raise ValueError("invalid Docker operation identity")
        released = await asyncio.to_thread(
            self._client.eval,
            _DOCKER_OPERATION_END_SCRIPT,
            2,
            self._key,
            self._key + ":docker-active",
            operation_id,
        )
        return bool(released)

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        try:
            if self._heartbeat is not None:
                self._heartbeat.cancel()
                try:
                    await self._heartbeat
                except asyncio.CancelledError:
                    pass
        finally:
            # A cancelled Redis worker thread can still finish its mutation.
            # Shield release and wait for its result before propagating cancellation.
            release_task = asyncio.create_task(asyncio.to_thread(
                self._client.eval, _LEASE_RELEASE_SCRIPT, 1,
                self._key, self._lease_value,
            ))
            interrupted = await self._drain_task(release_task)
            if interrupted:
                raise asyncio.CancelledError


class PinnedShadeControllerLease:
    """Non-owning view of the controller process's lifetime lease."""

    def __init__(self, lease: RedisShadeControllerLease) -> None:
        self._lease = lease

    @property
    def lease_value(self) -> str | None:
        return self._lease.lease_value

    @property
    def lease_key(self) -> str:
        return self._lease.lease_key

    @property
    def fencing_token(self) -> int | None:
        return self._lease.fencing_token

    async def __aenter__(self) -> "PinnedShadeControllerLease":
        await self._lease.assert_owned()
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    async def assert_owned(self) -> None:
        await self._lease.assert_owned()


class RedisShadowSessionBroker:
    """Cross-worker session broker backed only by expiring Redis memory."""

    def __init__(
        self,
        redis_url: str,
        *,
        ttl_seconds: int = 900,
        max_sessions: int = 10_000,
        token_bytes: int = 32,
        namespace: str = "default",
    ) -> None:
        from redis import Redis

        if not redis_url:
            raise ValueError("Redis URL is required for shared Shadow sessions")
        if not 30 <= ttl_seconds <= 3600:
            raise ValueError("Shadow session TTL must be between 30 and 3600 seconds")
        if not 1 <= max_sessions <= 100_000:
            raise ValueError("Shadow session capacity is outside the allowed range")
        if not 32 <= token_bytes <= 64:
            raise ValueError("Shadow capability must contain at least 256 bits")
        if not namespace or any(
            char not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for char in namespace
        ):
            raise ValueError("Shadow session namespace is invalid")
        self._ttl_ms = ttl_seconds * 1000
        self._max_sessions = max_sessions
        self._token_bytes = token_bytes
        self._key = f"satory:shadow:{namespace}:sessions:v1"
        self._pinned_controller_lease: PinnedShadeControllerLease | None = None
        self._client = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )

    @staticmethod
    def _digest(token: str) -> str:
        if not isinstance(token, str) or not token or len(token) > 256:
            raise ShadowSessionError("Invalid Shadow session capability")
        try:
            encoded = token.encode("ascii", errors="strict")
        except UnicodeEncodeError as exc:
            raise ShadowSessionError("Invalid Shadow session capability") from exc
        return hashlib.sha256(encoded).hexdigest()

    def controller_lease(self) -> RedisShadeControllerLease | PinnedShadeControllerLease:
        """Return the process-pinned lease when running under the single controller."""
        if self._pinned_controller_lease is not None:
            return self._pinned_controller_lease
        return RedisShadeControllerLease(
            self._client,
            self._key + ":controller-lease",
            acquire_timeout_ms=130_000,
        )

    def pin_controller_lease(self, lease: RedisShadeControllerLease) -> None:
        """Pin one already-acquired lease for this controller process lifetime."""
        if self._pinned_controller_lease is not None:
            raise ShadeControllerLeaseError("Shade controller lease is already pinned")
        if lease.lease_key != self._key + ":controller-lease" or not lease.lease_value:
            raise ShadeControllerLeaseError("Shade controller lease cannot be pinned")
        self._pinned_controller_lease = PinnedShadeControllerLease(lease)

    def unpin_controller_lease(self, lease: RedisShadeControllerLease) -> None:
        """Stop returning the non-owning view before releasing the process lease."""
        if (
            self._pinned_controller_lease is not None
            and self._pinned_controller_lease._lease is lease
        ):
            self._pinned_controller_lease = None

    def session_lease(self, token: str) -> RedisShadeControllerLease:
        """Serialize operations for one capability without blocking other sessions."""
        digest = self._digest(token)
        return self.session_lease_for_digest(digest)

    def session_lease_for_digest(self, digest: str) -> RedisShadeControllerLease:
        """Return the same per-session lease using an already stored digest."""
        if (
            not isinstance(digest, str) or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            raise ShadowSessionError("Invalid Shade session digest")
        return RedisShadeControllerLease(
            self._client,
            f"{self._key}:session:{digest}",
            fence_key=f"{self._key}:session:{digest}:fence",
            acquire_timeout_ms=35_000,
        )

    def create(self) -> tuple[str, ShadowSession]:
        """Return a random capability once; retain only its digest in Redis."""
        for _ in range(3):
            token = secrets.token_urlsafe(self._token_bytes)
            expiry = int(
                self._client.eval(
                    _CREATE_SCRIPT, 1, self._key, self._ttl_ms,
                    self._max_sessions, self._digest(token),
                )
            )
            if expiry == -1:
                raise ShadowSessionCapacityError("Shadow is temporarily at capacity")
            if expiry > 0:
                return token, ShadowSession(expires_at=expiry / 1000)
        raise ShadowSessionError("Unable to allocate a unique Shadow capability")

    def validate(self, token: str) -> ShadowSession:
        expiry = int(
            self._client.eval(_VALIDATE_SCRIPT, 1, self._key, self._digest(token))
        )
        if expiry <= 0:
            raise ShadowSessionError("Shadow session is invalid or expired")
        return ShadowSession(expires_at=expiry / 1000)

    def revoke(self, token: str) -> bool:
        return bool(self._client.eval(_REVOKE_SCRIPT, 1, self._key, self._digest(token)))

    def rotate(self, token: str) -> tuple[str, ShadowSession]:
        """Atomically replace one capability while preserving its original expiry."""
        old_digest = self._digest(token)
        for _ in range(3):
            new_token = secrets.token_urlsafe(self._token_bytes)
            expiry = int(
                self._client.eval(
                    _ROTATE_SCRIPT, 1, self._key, old_digest, self._digest(new_token)
                )
            )
            if expiry == 0:
                raise ShadowSessionError("Shadow session is invalid or expired")
            if expiry > 0:
                return new_token, ShadowSession(expires_at=expiry / 1000)
        raise ShadowSessionError("Unable to allocate a unique replacement capability")

    def is_digest_active(self, digest: str) -> bool:
        """Check runtime ownership using only a Docker-stored SHA-256 digest."""
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            raise ShadowSessionError("Invalid Shade session digest")
        return bool(
            self._client.eval(_IS_ACTIVE_DIGEST_SCRIPT, 1, self._key, digest)
        )

    def ping(self) -> bool:
        """Expose connectivity for readiness checks; never fall back locally."""
        return bool(self._client.ping())

    def close(self) -> None:
        """Close the underlying Redis connection pool during process shutdown."""
        self._client.close()
