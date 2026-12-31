"""Isolated Shade runtime controller; never import this module in the public API."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from satori.shadow_redis import (
    RedisShadowSessionBroker,
    ShadowSession,
)
from satori.shade_runtime import ShadeRuntime, ShadeSessionOrchestrator


class ShadeControllerError(RuntimeError):
    """A session capability and its disposable runtime could not be synchronized."""


class ShadeControllerSessionError(ShadeControllerError):
    """The supplied anonymous session capability is invalid or expired."""


class _Lease(Protocol):
    fencing_token: int | None

    async def __aenter__(self) -> "_Lease": ...
    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None: ...
    async def assert_owned(self) -> None: ...


class _SessionBroker(Protocol):
    def create(self) -> tuple[str, ShadowSession]: ...
    def rotate(self, token: str) -> tuple[str, ShadowSession]: ...
    def revoke(self, token: str) -> bool: ...
    def controller_lease(self) -> _Lease: ...


@dataclass(frozen=True, slots=True)
class ShadeControlledSession:
    expires_at: float
    runtime: ShadeRuntime


class ShadeSessionController:
    """Coordinates Redis capabilities and Docker runtimes in a private controller.

    Mutations are serialized across controller replicas by a renewable Redis lease.
    The lease generation is monotonic; Docker does not yet validate it per Engine
    call, so production must retain a single controller replica until that final
    fencing boundary is implemented.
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
            try:
                async with self._broker.controller_lease() as lease:
                    await lease.assert_owned()
                    token, session = await asyncio.to_thread(self._broker.create)
                    try:
                        await lease.assert_owned()
                        runtime = await self._orchestrator.start(token, session.expires_at)
                        await lease.assert_owned()
                    except Exception as exc:
                        await asyncio.to_thread(self._broker.revoke, token)
                        raise ShadeControllerError(
                            "Shade runtime could not be provisioned"
                        ) from exc
                    return token, ShadeControlledSession(session.expires_at, runtime)
            except ShadeControllerError:
                raise
            except Exception as exc:
                raise ShadeControllerError("Shade controller lease unavailable") from exc

    async def replace_identity(self, old_token: str) -> tuple[str, ShadeControlledSession]:
        """Rotate the cookie capability and replace all browser/Tor volatile state."""
        async with self._lock:
            try:
                async with self._broker.controller_lease() as lease:
                    await lease.assert_owned()
                    try:
                        new_token, session = await asyncio.to_thread(
                            self._broker.rotate, old_token
                        )
                    except Exception as exc:
                        from satori.shadow_redis import ShadowSessionError

                        if isinstance(exc, ShadowSessionError):
                            raise ShadeControllerSessionError(
                                "Shade session is invalid or expired"
                            ) from exc
                        raise
                    try:
                        await lease.assert_owned()
                        runtime = await self._orchestrator.replace_identity(
                            old_token, new_token, session.expires_at
                        )
                        await lease.assert_owned()
                    except Exception as exc:
                        try:
                            await asyncio.to_thread(self._broker.revoke, new_token)
                        except Exception:
                            pass
                        raise ShadeControllerError(
                            "Shade identity replacement failed closed"
                        ) from exc
                    return new_token, ShadeControlledSession(session.expires_at, runtime)
            except ShadeControllerError:
                raise
            except Exception as exc:
                raise ShadeControllerError("Shade controller lease unavailable") from exc

    async def revoke(self, token: str) -> bool:
        async with self._lock:
            try:
                async with self._broker.controller_lease() as lease:
                    await lease.assert_owned()
                    revoked = await asyncio.to_thread(self._broker.revoke, token)
                    if not revoked:
                        return False
                    try:
                        await lease.assert_owned()
                        await self._orchestrator.stop(token)
                        await lease.assert_owned()
                    except Exception as exc:
                        raise ShadeControllerError(
                            "Shade capability revoked; runtime cleanup pending"
                        ) from exc
                    return True
            except ShadeControllerError:
                raise
            except Exception as exc:
                raise ShadeControllerError("Shade controller lease unavailable") from exc
