"""Bounded recovery loop for expired Shade runtimes and orphan networks."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from satori.shade_runtime import ShadeSessionOrchestrator


@dataclass(frozen=True, slots=True)
class ShadeJanitorPass:
    expired_runtimes_removed: int
    orphan_networks_removed: int


class ShadeRuntimeJanitor:
    """Runs best-effort cleanup passes without exposing session or destination data."""

    def __init__(
        self, orchestrator: ShadeSessionOrchestrator, *, interval_seconds: float = 60.0
    ) -> None:
        if not 10 <= interval_seconds <= 3600:
            raise ValueError("Shade janitor interval must be between 10 and 3600 seconds")
        self._orchestrator = orchestrator
        self._interval = interval_seconds
        self.last_pass: ShadeJanitorPass | None = None
        self.last_pass_failed = False

    async def run_once(self) -> ShadeJanitorPass:
        try:
            expired = await self._orchestrator.cleanup_expired()
            orphans = await self._orchestrator.cleanup_orphan_networks()
        except Exception:
            self.last_pass_failed = True
            raise
        result = ShadeJanitorPass(expired, orphans)
        self.last_pass = result
        self.last_pass_failed = False
        return result

    async def run(self, stop_event: asyncio.Event) -> None:
        """Run until stopped; transient Docker failures are retried next interval."""
        while not stop_event.is_set():
            try:
                await self.run_once()
            except Exception:
                self.last_pass_failed = True
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self._interval)
            except TimeoutError:
                continue
