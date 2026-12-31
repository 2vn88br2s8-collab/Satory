"""Bounded recovery loop for expired Shade runtimes and orphan networks."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from typing import Protocol

from satori.shade_docker_gateway import shade_docker_fencing_context
from satori.shade_runtime import ShadeSessionOrchestrator


class _Lease(Protocol):
    async def __aenter__(self) -> "_Lease": ...
    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None: ...
    async def assert_owned(self) -> None: ...


@asynccontextmanager
async def _inventory_lease(provider):
    if provider is None:
        yield None
        return
    async with provider("0" * 64) as lease:
        yield lease


@dataclass(frozen=True, slots=True)
class ShadeJanitorPass:
    incomplete_runtimes_removed: int
    expired_runtimes_removed: int
    inactive_runtimes_removed: int
    orphan_networks_removed: int


class ShadeRuntimeJanitor:
    """Runs best-effort cleanup under the same distributed lease as the controller."""

    def __init__(
        self,
        orchestrator: ShadeSessionOrchestrator,
        lease_provider: Callable[[], _Lease],
        is_digest_active: Callable[[str], bool],
        *,
        session_lease_provider: Callable[[str], _Lease] | None = None,
        interval_seconds: float = 60.0,
    ) -> None:
        if not callable(lease_provider):
            raise ValueError("Shade janitor requires a distributed lease provider")
        if not callable(is_digest_active):
            raise ValueError("Shade janitor requires a Redis capability validator")
        if not 10 <= interval_seconds <= 3600:
            raise ValueError("Shade janitor interval must be between 10 and 3600 seconds")
        self._orchestrator = orchestrator
        self._lease_provider = lease_provider
        self._is_digest_active = is_digest_active
        self._session_lease_provider = session_lease_provider
        self._interval = interval_seconds
        self.last_pass: ShadeJanitorPass | None = None
        self.last_pass_failed = False

    async def run_once(self) -> ShadeJanitorPass:
        try:
            async with self._lease_provider() as lease:
                await lease.assert_owned()
                async with _inventory_lease(self._session_lease_provider) as inventory_lease:
                    context = (
                        shade_docker_fencing_context(
                            lease, inventory_lease, "0" * 64
                        )
                        if inventory_lease is not None else nullcontext()
                    )
                    with context:
                        incomplete = await self._orchestrator.cleanup_incomplete(
                            assert_owned=lease.assert_owned,
                            session_lease_provider=self._session_lease_provider,
                            controller_lease=lease,
                        )
                        await lease.assert_owned()
                        expired = await self._orchestrator.cleanup_expired(
                            self._is_digest_active,
                            assert_owned=lease.assert_owned,
                            session_lease_provider=self._session_lease_provider,
                            controller_lease=lease,
                        )
                        await lease.assert_owned()
                        inactive = await self._orchestrator.cleanup_inactive(
                            self._is_digest_active,
                            assert_owned=lease.assert_owned,
                            session_lease_provider=self._session_lease_provider,
                            controller_lease=lease,
                        )
                        await lease.assert_owned()
                        orphans = await self._orchestrator.cleanup_orphan_networks(
                            assert_owned=lease.assert_owned,
                            session_lease_provider=self._session_lease_provider,
                            controller_lease=lease,
                        )
                        await lease.assert_owned()
        except asyncio.CancelledError:
            # Cancellation can interrupt a Docker cleanup after some resources
            # have already been removed. Preserve the failed-pass signal while
            # allowing the caller/process shutdown to propagate cancellation.
            self.last_pass_failed = True
            raise
        except Exception:
            self.last_pass_failed = True
            raise
        result = ShadeJanitorPass(incomplete, expired, inactive, orphans)
        self.last_pass = result
        self.last_pass_failed = False
        return result

    async def run(self, stop_event: asyncio.Event) -> None:
        """Run until stopped; transient Docker/Redis failures are retried next interval."""
        while not stop_event.is_set():
            try:
                await self.run_once()
            except Exception:
                self.last_pass_failed = True
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self._interval)
            except TimeoutError:
                continue
