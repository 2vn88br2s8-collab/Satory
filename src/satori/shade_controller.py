"""Isolated Shade runtime controller; never import this module in the public API."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from satori.shadow_redis import RedisShadowSessionBroker, ShadowSession
from satori.shade_runtime import ShadeRuntime, ShadeSessionOrchestrator


class ShadeControllerError(RuntimeError):
    """A session capability and its disposable runtime could not be synchronized."""


class _SessionBroker(Protocol):
    def create(self) -> tuple[str, ShadowSession]: ...
    def rotate(self, token: str) -> tuple[str, ShadowSession]: ...
    def revoke(self, token: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class ShadeControlledSession:
    expires_at: float
    runtime: ShadeRuntime


class ShadeSessionController:
    """Coordinates Redis capabilities and Docker runtimes in a private controller.

    This controller belongs in a separately deployed, narrowly privileged process.
    The public API must communicate with it over an authenticated control channel;
    it must never receive the Docker socket or import this controller directly.
    """

    def __init__(
        self,
        broker: RedisShadowSessionBroker,
        orchestrator: ShadeSessionOrchestrator,
    ) -> None:
        self._broker = broker
        self._orchestrator = orchestrator
        self._lock = asyncio.Lock()

    async def create(self) -> tuple[str, ShadeControlledSession]:
        async with self._lock:
            token, session = await asyncio.to_thread(self._broker.create)
            try:
                runtime = await self._orchestrator.start(token, session.expires_at)
            except Exception as exc:
                await asyncio.to_thread(self._broker.revoke, token)
                raise ShadeControllerError("Shade runtime could not be provisioned") from exc
            return token, ShadeControlledSession(session.expires_at, runtime)

    async def replace_identity(self, old_token: str) -> tuple[str, ShadeControlledSession]:
        """Rotate the cookie capability and replace all browser/Tor volatile state."""
        async with self._lock:
            try:
                new_token, session = await asyncio.to_thread(self._broker.rotate, old_token)
            except Exception as exc:
                raise ShadeControllerError("Shade capability could not be rotated") from exc
            try:
                runtime = await self._orchestrator.replace_identity(
                    old_token, new_token, session.expires_at
                )
            except Exception as exc:
                # Old capability was atomically revoked by Redis. Revoke the new one
                # too; any partial containers are left for the expiry janitor to reap.
                try:
                    await asyncio.to_thread(self._broker.revoke, new_token)
                except Exception:
                    pass
                raise ShadeControllerError("Shade identity replacement failed closed") from exc
            return new_token, ShadeControlledSession(session.expires_at, runtime)

    async def revoke(self, token: str) -> bool:
        async with self._lock:
            try:
                revoked = await asyncio.to_thread(self._broker.revoke, token)
            except Exception as exc:
                raise ShadeControllerError("Shade capability revocation failed") from exc
            if not revoked:
                return False
            try:
                await self._orchestrator.stop(token)
            except Exception as exc:
                # Capability is already revoked; runtime inventory/expiry cleanup
                # must remove any resources that could not be stopped immediately.
                raise ShadeControllerError("Shade capability revoked; runtime cleanup pending") from exc
            return True
