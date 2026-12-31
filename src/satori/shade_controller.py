"""Isolated Shade runtime controller; never import this module in the public API."""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from typing import Protocol

from satori.shade_docker_gateway import (
    shade_docker_fencing_context,
    shade_docker_session_context,
)
from satori.shade_runtime import ShadeRuntime, ShadeRuntimeError, ShadeSessionOrchestrator
from satori.shadow_redis import (
    RedisShadowSessionBroker,
    ShadowSession,
    ShadowSessionError,
)
from satori.shade_browser_transport import (
    ShadeBrowserTransportError,
    ShadeDockerBrowserTransport,
)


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
    def validate(self, token: str) -> ShadowSession: ...
    def controller_lease(self) -> _Lease: ...
    def session_lease(self, token: str) -> _Lease: ...


@dataclass(frozen=True, slots=True)
class ShadeControlledSession:
    expires_at: float
    runtime: ShadeRuntime


class ShadeSessionController:
    """Coordinates Redis capabilities and Docker runtimes in a private controller.

    Mutations are serialized by a process-pinned Redis controller lease and
    per-session leases. The Docker gateway validates both exact lease values for
    every Engine operation; retain one controller and one gateway replica until
    distributed failover and real-engine chaos tests are complete.
    """

    def __init__(
        self,
        broker: RedisShadowSessionBroker,
        orchestrator: ShadeSessionOrchestrator,
        browser_transport: ShadeDockerBrowserTransport | None = None,
    ) -> None:
        self._broker = broker
        self._orchestrator = orchestrator
        self._browser_transport = browser_transport
        self._lock = asyncio.Lock()

    async def create(self) -> tuple[str, ShadeControlledSession]:
        async with self._lock:
            try:
                async with self._broker.controller_lease() as lease:
                    await lease.assert_owned()
                    create_task = asyncio.create_task(asyncio.to_thread(self._broker.create))
                    try:
                        token, session = await asyncio.shield(create_task)
                    except asyncio.CancelledError:
                        # The worker thread is not cancellable. Wait for its result so
                        # an unreturned capability can be revoked before releasing lease.
                        try:
                            token, _ = await create_task
                            await lease.assert_owned()
                            await asyncio.to_thread(self._broker.revoke, token)
                        except Exception:
                            pass
                        raise
                    try:
                        async with self._broker.session_lease(token) as session_lease:
                            async def assert_owned() -> None:
                                await lease.assert_owned()
                                await session_lease.assert_owned()
                                await asyncio.to_thread(self._broker.validate, token)

                            await assert_owned()
                            with shade_docker_fencing_context(
                                lease,
                                session_lease,
                                hashlib.sha256(token.encode("ascii")).hexdigest(),
                            ):
                                runtime = await self._orchestrator.start(
                                    token, session.expires_at, assert_owned=assert_owned
                                )
                            await assert_owned()
                    except BaseException as exc:
                        # The token is never returned unless provisioning succeeds.
                        # Revoke only while this controller still owns the global lease.
                        try:
                            await lease.assert_owned()
                            await asyncio.to_thread(self._broker.revoke, token)
                        except Exception:
                            pass
                        if isinstance(exc, asyncio.CancelledError):
                            raise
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
                    # Wait for any in-flight browser operation on the old identity
                    # before rotating its capability or destroying its runtime.
                    async with self._broker.session_lease(old_token) as old_session_lease:
                        await lease.assert_owned()
                        await old_session_lease.assert_owned()
                        rotate_task = asyncio.create_task(
                            asyncio.to_thread(self._broker.rotate, old_token)
                        )
                        try:
                            new_token, session = await asyncio.shield(rotate_task)
                        except asyncio.CancelledError:
                            # Rotation may finish in its worker thread after this
                            # coroutine is cancelled. Revoke its new, unreturned token.
                            try:
                                new_token, _ = await rotate_task
                                await lease.assert_owned()
                                await asyncio.to_thread(self._broker.revoke, new_token)
                            except Exception:
                                pass
                            raise
                        except ShadowSessionError as exc:
                            raise ShadeControllerSessionError(
                                "Shade session is invalid or expired"
                            ) from exc
                        try:
                            async with self._broker.session_lease(new_token) as new_session_lease:
                                async def assert_owned() -> None:
                                    await lease.assert_owned()
                                    await old_session_lease.assert_owned()
                                    await new_session_lease.assert_owned()
                                    await asyncio.to_thread(self._broker.validate, new_token)

                                await assert_owned()
                                old_digest = hashlib.sha256(
                                    old_token.encode("ascii")
                                ).hexdigest()
                                new_digest = hashlib.sha256(
                                    new_token.encode("ascii")
                                ).hexdigest()

                                def operation_context(digest: str):
                                    if digest == old_digest:
                                        session_lease = old_session_lease
                                    elif digest == new_digest:
                                        session_lease = new_session_lease
                                    else:
                                        raise ValueError("unknown Shade identity digest")
                                    return shade_docker_fencing_context(
                                        lease, session_lease, digest
                                    )

                                runtime = await self._orchestrator.replace_identity(
                                    old_token, new_token, session.expires_at,
                                    assert_owned=assert_owned,
                                    operation_context_factory=operation_context,
                                )
                                await assert_owned()
                        except BaseException as exc:
                            try:
                                await lease.assert_owned()
                                await asyncio.to_thread(self._broker.revoke, new_token)
                            except Exception:
                                pass
                            if isinstance(exc, asyncio.CancelledError):
                                raise
                            raise ShadeControllerError(
                                "Shade identity replacement failed closed"
                            ) from exc
                        return new_token, ShadeControlledSession(session.expires_at, runtime)
            except ShadeControllerError:
                raise
            except Exception as exc:
                raise ShadeControllerError("Shade controller lease unavailable") from exc

    async def _browser(self, token: str) -> tuple[str, ShadeDockerBrowserTransport]:
        if self._browser_transport is None:
            raise ShadeControllerError("Shade browser transport is unavailable")
        try:
            await asyncio.to_thread(self._broker.validate, token)
        except ShadowSessionError as exc:
            raise ShadeControllerSessionError("Shade session is invalid or expired") from exc
        except Exception as exc:
            raise ShadeControllerError("Shade session validation is unavailable") from exc
        try:
            container = await self._orchestrator.browser_container(token)
        except ShadeRuntimeError as exc:
            raise ShadeControllerError("Shade browser runtime is unavailable") from exc
        return container, self._browser_transport

    async def _browser_call(self, token: str, operation):
        # Session-scoped leases serialize browser I/O with revoke and identity
        # rotation, while allowing unrelated sessions to browse concurrently.
        try:
            async with self._broker.controller_lease() as controller_lease:
                async with self._broker.session_lease(token) as lease:
                    await controller_lease.assert_owned()
                    await lease.assert_owned()
                    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
                    with shade_docker_fencing_context(controller_lease, lease, digest):
                        with shade_docker_session_context(controller_lease, lease, digest):
                            container, transport = await self._browser(token)
                            await lease.assert_owned()
                            result = await operation(container, transport)
                    await controller_lease.assert_owned()
                    await lease.assert_owned()
                    return result
        except ShadeControllerError:
            raise
        except ShadeBrowserTransportError as exc:
            raise ShadeControllerError("Shade browser operation failed") from exc
        except Exception as exc:
            raise ShadeControllerError("Shade browser operation unavailable") from exc

    async def browser_tabs(self, token: str) -> dict:
        return await self._browser_call(
            token, lambda container, transport: transport.list_tabs(container)
        )

    async def browser_create_tab(self, token: str) -> dict:
        return await self._browser_call(
            token, lambda container, transport: transport.create_tab(container)
        )

    async def browser_navigate(self, token: str, target_id: str, url: str) -> dict:
        return await self._browser_call(
            token, lambda container, transport: transport.navigate(container, target_id, url)
        )

    async def browser_screenshot(self, token: str, target_id: str) -> bytes:
        return await self._browser_call(
            token, lambda container, transport: transport.screenshot(container, target_id)
        )

    async def browser_input(self, token: str, target_id: str, action: dict) -> dict:
        return await self._browser_call(
            token, lambda container, transport: transport.send_input(container, target_id, action)
        )

    async def browser_close_tab(self, token: str, target_id: str) -> dict:
        return await self._browser_call(
            token, lambda container, transport: transport.close_tab(container, target_id)
        )

    async def revoke(self, token: str) -> bool:
        async with self._lock:
            try:
                async with self._broker.controller_lease() as lease:
                    await lease.assert_owned()
                    # Drain the session's in-flight browser request before revoking
                    # its capability and deleting the corresponding containers.
                    async with self._broker.session_lease(token) as session_lease:
                        async def assert_owned() -> None:
                            await lease.assert_owned()
                            await session_lease.assert_owned()

                        await assert_owned()
                        try:
                            revoked = await asyncio.to_thread(self._broker.revoke, token)
                        except ShadowSessionError:
                            return False
                        try:
                            await assert_owned()
                            with shade_docker_fencing_context(
                                lease, session_lease,
                                hashlib.sha256(token.encode("ascii")).hexdigest(),
                            ):
                                await self._orchestrator.stop(
                                    token, assert_owned=assert_owned
                                )
                            await assert_owned()
                        except Exception as exc:
                            raise ShadeControllerError(
                                "Shade capability revoked; runtime cleanup pending"
                            ) from exc
                        return revoked
            except ShadeControllerError:
                raise
            except Exception as exc:
                raise ShadeControllerError("Shade controller lease unavailable") from exc
