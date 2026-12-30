from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import secrets
from threading import Lock
from time import monotonic

from pydantic import SecretStr

from satory.ai_credentials import AICredentialInput


class GuestSessionCapacityError(RuntimeError):
    """The process-local guest credential store has reached its hard capacity."""


@dataclass(frozen=True, slots=True)
class _GuestCredential:
    provider_id: str
    api_key: SecretStr = field(repr=False)
    expires_at: float


class EphemeralGuestCredentialStore:
    """Bounded process-local storage for short-lived guest BYO credentials.

    Raw session tokens are returned once and only their SHA-256 digests are
    retained as lookup keys. Credentials are never persisted or logged.
    """

    def __init__(
        self,
        *,
        ttl_seconds: int = 900,
        max_sessions: int = 256,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if ttl_seconds < 60 or max_sessions < 1:
            raise ValueError("guest session limits are invalid")
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self._clock = clock
        self._sessions: dict[str, _GuestCredential] = {}
        self._lock = Lock()

    @staticmethod
    def _token_digest(token: str) -> str:
        return hashlib.sha256(token.encode("ascii")).hexdigest()

    def _purge_expired(self, now: float) -> None:
        expired = [
            digest
            for digest, session in self._sessions.items()
            if session.expires_at <= now
        ]
        for digest in expired:
            del self._sessions[digest]

    def create(self, provider_id: str, api_key: str | SecretStr) -> str:
        """Create a guest session and return its one-time opaque bearer token."""
        payload = AICredentialInput(provider_id=provider_id, api_key=api_key)
        now = self._clock()
        token = secrets.token_urlsafe(32)
        digest = self._token_digest(token)
        with self._lock:
            self._purge_expired(now)
            if len(self._sessions) >= self.max_sessions:
                raise GuestSessionCapacityError("guest credential capacity reached")
            self._sessions[digest] = _GuestCredential(
                provider_id=payload.provider_id,
                api_key=payload.api_key,
                expires_at=now + self.ttl_seconds,
            )
        return token

    def get(self, token: str, provider_id: str) -> SecretStr | None:
        """Return the matching secret only while the session remains valid."""
        if not token or not provider_id:
            return None
        try:
            digest = self._token_digest(token)
        except UnicodeEncodeError:
            return None
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            session = self._sessions.get(digest)
            if session is None or session.provider_id != provider_id:
                return None
            return session.api_key

    def revoke(self, token: str) -> bool:
        """Immediately remove a guest credential; repeated revocation is safe."""
        if not token:
            return False
        try:
            digest = self._token_digest(token)
        except UnicodeEncodeError:
            return False
        with self._lock:
            return self._sessions.pop(digest, None) is not None

    def purge_expired(self) -> int:
        """Remove expired entries and return the number removed."""
        now = self._clock()
        with self._lock:
            before = len(self._sessions)
            self._purge_expired(now)
            return before - len(self._sessions)

    @property
    def active_sessions(self) -> int:
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            return len(self._sessions)
