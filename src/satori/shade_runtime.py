"""Disposable per-session Shade network and browser lifecycle orchestration.

The orchestrator is deliberately inert until an operator supplies a fixed browser
image and a Docker Engine client. It never accepts image names, commands, mounts,
ports, environment variables, or network settings from a browser request.
"""
from __future__ import annotations

import hashlib
import ipaddress
import time
from dataclasses import dataclass
from typing import Protocol


_MANAGED_LABEL = "io.satori.shade.managed"
_SESSION_LABEL = "io.satori.shade.session"
_EXPIRY_LABEL = "io.satori.shade.expires-at"
_NETWORK_LABEL = "io.satori.shade.network"
_BROWSER_LABEL = "io.satori.shade.browser"
_POOL = ipaddress.ip_network("172.30.0.0/16")
_SESSION_PREFIX = 28


class ShadeRuntimeError(RuntimeError):
    """Base error for a rejected or failed isolated runtime operation."""


class ShadeRuntimeCapacityError(ShadeRuntimeError):
    """Raised when no isolated session subnet or runtime slot is available."""


@dataclass(frozen=True, slots=True)
class ShadeRuntime:
    """Opaque runtime handles; never expose these values to a browser client."""

    session_digest: str
    network_name: str
    browser_name: str
    subnet: str
    expires_at: float


@dataclass(frozen=True, slots=True)
class ManagedRuntime:
    """Minimal metadata returned by a trusted Docker Engine inventory query."""

    session_digest: str
    network_name: str
    browser_name: str
    expires_at: float


class ShadeContainerEngine(Protocol):
    """Narrow Docker Engine surface required by the Shade orchestrator."""

    async def create_network(
        self, name: str, subnet: str, labels: dict[str, str]
    ) -> None: ...

    async def create_browser(
        self,
        name: str,
        image: str,
        network: str,
        labels: dict[str, str],
        *,
        memory_bytes: int,
        nano_cpus: int,
        pids_limit: int,
    ) -> None: ...

    async def start_browser(self, name: str) -> None: ...

    async def remove_browser(self, name: str) -> None: ...

    async def remove_network(self, name: str) -> None: ...

    async def list_managed(self) -> list[ManagedRuntime]: ...


class ShadeSessionOrchestrator:
    """Create one disposable network and one browser container per capability.

    Resource names are derived from a one-way digest of the capability. The
    capability itself is never passed to Docker or persisted by this class.
    """

    def __init__(
        self,
        engine: ShadeContainerEngine,
        *,
        browser_image: str,
        max_sessions: int = 64,
        memory_bytes: int = 1_073_741_824,
        nano_cpus: int = 1_000_000_000,
        pids_limit: int = 256,
        clock=time.time,
    ) -> None:
        if not browser_image or any(char.isspace() for char in browser_image):
            raise ValueError("a fixed Shade browser image reference is required")
        if not 1 <= max_sessions <= 4096:
            raise ValueError("Shade runtime capacity is outside the allowed range")
        if not 256 * 1024 * 1024 <= memory_bytes <= 4 * 1024**3:
            raise ValueError("Shade browser memory limit is outside the allowed range")
        if not 100_000_000 <= nano_cpus <= 4_000_000_000:
            raise ValueError("Shade browser CPU limit is outside the allowed range")
        if not 64 <= pids_limit <= 1024:
            raise ValueError("Shade browser process limit is outside the allowed range")
        self._engine = engine
        self._image = browser_image
        self._max_sessions = max_sessions
        self._memory_bytes = memory_bytes
        self._nano_cpus = nano_cpus
        self._pids_limit = pids_limit
        self._clock = clock

    @staticmethod
    def _digest(capability: str) -> str:
        if not isinstance(capability, str) or not capability or len(capability) > 256:
            raise ShadeRuntimeError("invalid Shade capability")
        try:
            raw = capability.encode("ascii", errors="strict")
        except UnicodeEncodeError as exc:
            raise ShadeRuntimeError("invalid Shade capability") from exc
        return hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _subnet(digest: str, attempt: int) -> str:
        subnet_count = _POOL.num_addresses // (2**_SESSION_PREFIX)
        slot = (int(digest[:16], 16) + attempt) % subnet_count
        network_address = int(_POOL.network_address) + slot * (2 ** (32 - _SESSION_PREFIX))
        return str(ipaddress.ip_network((network_address, _SESSION_PREFIX)))

    async def start(self, capability: str, expires_at: float) -> ShadeRuntime:
        """Provision the network first, then exactly one restricted browser."""
        digest = self._digest(capability)
        if expires_at <= self._clock():
            raise ShadeRuntimeError("Shade capability has already expired")

        active = await self._engine.list_managed()
        if any(item.session_digest == digest for item in active):
            raise ShadeRuntimeError("Shade runtime already exists")
        if len(active) >= self._max_sessions:
            raise ShadeRuntimeCapacityError("Shade runtime is at capacity")

        suffix = digest[:24]
        network_name = f"satori-shade-net-{suffix}"
        browser_name = f"satori-shade-browser-{suffix}"
        labels = {
            _MANAGED_LABEL: "true",
            _SESSION_LABEL: digest,
            _EXPIRY_LABEL: str(int(expires_at)),
        }

        last_error: Exception | None = None
        for attempt in range(64):
            subnet = self._subnet(digest, attempt)
            try:
                await self._engine.create_network(
                    network_name,
                    subnet,
                    {**labels, _NETWORK_LABEL: "true"},
                )
            except Exception as exc:
                last_error = exc
                continue

            try:
                await self._engine.create_browser(
                    browser_name,
                    self._image,
                    network_name,
                    {**labels, _BROWSER_LABEL: "true"},
                    memory_bytes=self._memory_bytes,
                    nano_cpus=self._nano_cpus,
                    pids_limit=self._pids_limit,
                )
                await self._engine.start_browser(browser_name)
            except Exception as exc:
                last_error = exc
                try:
                    await self._engine.remove_browser(browser_name)
                except Exception:
                    pass
                try:
                    await self._engine.remove_network(network_name)
                except Exception:
                    pass
                raise ShadeRuntimeError("Shade browser provisioning failed") from exc

            return ShadeRuntime(
                session_digest=digest,
                network_name=network_name,
                browser_name=browser_name,
                subnet=subnet,
                expires_at=expires_at,
            )

        raise ShadeRuntimeCapacityError(
            "no free isolated subnet was available for the Shade session"
        ) from last_error

    async def stop(self, capability: str) -> bool:
        """Remove browser first and its private network second."""
        digest = self._digest(capability)
        matches = [
            item for item in await self._engine.list_managed()
            if item.session_digest == digest
        ]
        if not matches:
            return False
        if len(matches) != 1:
            raise ShadeRuntimeError("ambiguous managed Shade runtime state")

        runtime = matches[0]
        if runtime.browser_name:
            await self._engine.remove_browser(runtime.browser_name)
        if runtime.network_name:
            await self._engine.remove_network(runtime.network_name)
        return True

    async def cleanup_expired(self) -> int:
        """Remove expired managed runtimes; safe to call from a janitor worker."""
        now = self._clock()
        expired = [
            item for item in await self._engine.list_managed()
            if item.expires_at <= now
        ]
        cleaned = 0
        for runtime in expired:
            if runtime.browser_name:
                await self._engine.remove_browser(runtime.browser_name)
            if runtime.network_name:
                await self._engine.remove_network(runtime.network_name)
            cleaned += 1
        return cleaned
