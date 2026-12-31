"""Shared, volatile Redis-backed capabilities for anonymous Shadow sessions.

Only SHA-256 digests and expiry timestamps are stored. No identity, network,
device, destination, or browsing metadata is accepted by this interface.
"""
from __future__ import annotations

import hashlib
import secrets

from dataclasses import dataclass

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



@dataclass(frozen=True, slots=True)
class ShadowSession:
    """Non-identifying session expiry returned after capability validation."""

    expires_at: float


class ShadowSessionError(Exception):
    """Base error for rejected or unavailable Shadow session operations."""


class ShadowSessionCapacityError(ShadowSessionError):
    """Raised when the shared volatile session store is full."""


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

    def create(self) -> tuple[str, ShadowSession]:
        """Return a random capability once; retain only its digest in Redis."""
        for _ in range(3):
            token = secrets.token_urlsafe(self._token_bytes)
            expiry = int(
                self._client.eval(
                    _CREATE_SCRIPT,
                    1,
                    self._key,
                    self._ttl_ms,
                    self._max_sessions,
                    self._digest(token),
                )
            )
            if expiry == -1:
                raise ShadowSessionCapacityError("Shadow is temporarily at capacity")
            if expiry > 0:
                return token, ShadowSession(expires_at=expiry / 1000)
        raise ShadowSessionError("Unable to allocate a unique Shadow capability")

    def validate(self, token: str) -> ShadowSession:
        expiry = int(
            self._client.eval(
                _VALIDATE_SCRIPT, 1, self._key, self._digest(token)
            )
        )
        if expiry <= 0:
            raise ShadowSessionError("Shadow session is invalid or expired")
        return ShadowSession(expires_at=expiry / 1000)

    def revoke(self, token: str) -> bool:
        return bool(
            self._client.eval(
                _REVOKE_SCRIPT, 1, self._key, self._digest(token)
            )
        )

    def rotate(self, token: str) -> tuple[str, ShadowSession]:
        """Atomically replace one capability while preserving its original expiry."""
        old_digest = self._digest(token)
        for _ in range(3):
            new_token = secrets.token_urlsafe(self._token_bytes)
            expiry = int(
                self._client.eval(
                    _ROTATE_SCRIPT,
                    1,
                    self._key,
                    old_digest,
                    self._digest(new_token),
                )
            )
            if expiry == 0:
                raise ShadowSessionError("Shadow session is invalid or expired")
            if expiry > 0:
                return new_token, ShadowSession(expires_at=expiry / 1000)
        raise ShadowSessionError("Unable to allocate a unique replacement capability")

    def ping(self) -> bool:
        """Expose connectivity for readiness checks; never fall back locally."""
        return bool(self._client.ping())
