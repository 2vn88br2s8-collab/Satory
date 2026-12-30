"""Anonymous, volatile Shadow session capability broker.

This process-local primitive deliberately stores no IP, user, device, destination,
or browsing data. It is not a production multi-worker session backend.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ShadowSession:
    """Non-identifying session metadata returned after capability validation."""

    expires_at: float


class ShadowSessionError(Exception):
    """Base error for rejected or unavailable Shadow session operations."""


class ShadowSessionCapacityError(ShadowSessionError):
    """Raised when the bounded in-memory session store is full."""


class ShadowSessionBroker:
    """Store only SHA-256 digests of random short-lived bearer capabilities."""

    def __init__(
        self,
        *,
        ttl_seconds: int = 900,
        max_sessions: int = 256,
        token_bytes: int = 32,
        clock=time.monotonic,
    ) -> None:
        if not 30 <= ttl_seconds <= 3600:
            raise ValueError("Shadow session TTL must be between 30 and 3600 seconds")
        if not 1 <= max_sessions <= 10_000:
            raise ValueError("Shadow session capacity is outside the allowed range")
        if not 32 <= token_bytes <= 64:
            raise ValueError("Shadow capability must contain at least 256 bits")
        self._ttl = ttl_seconds
        self._max_sessions = max_sessions
        self._token_bytes = token_bytes
        self._clock = clock
        self._sessions: dict[bytes, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _digest(token: str) -> bytes:
        if not isinstance(token, str) or not token or len(token) > 256:
            raise ShadowSessionError("Invalid Shadow session capability")
        try:
            encoded = token.encode("ascii", errors="strict")
        except UnicodeEncodeError as exc:
            raise ShadowSessionError("Invalid Shadow session capability") from exc
        return hashlib.sha256(encoded).digest()

    def _purge_expired(self, now: float) -> None:
        expired = [key for key, expiry in self._sessions.items() if expiry <= now]
        for key in expired:
            del self._sessions[key]

    def create(self) -> tuple[str, ShadowSession]:
        """Create a one-time-returned capability; retain only its digest."""
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            if len(self._sessions) >= self._max_sessions:
                raise ShadowSessionCapacityError("Shadow is temporarily at capacity")
            token = secrets.token_urlsafe(self._token_bytes)
            digest = self._digest(token)
            expiry = now + self._ttl
            self._sessions[digest] = expiry
        return token, ShadowSession(expires_at=expiry)

    def validate(self, token: str) -> ShadowSession:
        digest = self._digest(token)
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            expiry = self._sessions.get(digest)
            if expiry is None:
                raise ShadowSessionError("Shadow session is invalid or expired")
            return ShadowSession(expires_at=expiry)

    def revoke(self, token: str) -> bool:
        digest = self._digest(token)
        with self._lock:
            return self._sessions.pop(digest, None) is not None

    def active_count(self) -> int:
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            return len(self._sessions)
