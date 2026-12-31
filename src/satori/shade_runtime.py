"""Disposable per-session Shade network, Tor gateway, and browser orchestration."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hashlib
import ipaddress
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from satori.shade_docker_gateway import shade_docker_fencing_context
from satori.shade_tor_config import build_tor_transport_directives

_MANAGED = "io.satori.shade.managed"
_SESSION = "io.satori.shade.session"
_EXPIRY = "io.satori.shade.expires-at"
_POOL = ipaddress.ip_network("172.30.0.0/16")


@asynccontextmanager
async def _session_cleanup_guard(
    provider: Callable[[str], object] | None, digest: str,
    controller_lease: object | None = None,
):
    """Fence cleanup against browser calls using the same session lease."""
    if provider is None:
        yield
        return
    lease = provider(digest)
    async with lease:
        await lease.assert_owned()
        if controller_lease is None:
            yield
        else:
            with shade_docker_fencing_context(controller_lease, lease, digest):
                yield
        await lease.assert_owned()


class ShadeRuntimeError(RuntimeError):
    """Rejected or failed isolated runtime operation."""


class ShadeRuntimeCapacityError(ShadeRuntimeError):
    """No isolated session subnet or runtime slot is available."""


class ShadeRuntimeCleanupError(ShadeRuntimeError):
    """Docker cleanup failed while the caller still owned its fencing leases."""


class ShadeRuntimeLeaseError(ShadeRuntimeError):
    """The Docker gateway rejected a mutation because its fencing lease is invalid."""


class ShadeSubnetConflictError(ShadeRuntimeError):
    """Docker rejected a session subnet because it overlaps an existing pool."""


@dataclass(frozen=True, slots=True)
class ShadeRuntime:
    session_digest: str
    network_name: str
    egress_network_name: str
    gateway_name: str
    browser_name: str
    subnet: str
    expires_at: float


@dataclass(frozen=True, slots=True)
class ManagedRuntime:
    session_digest: str
    network_name: str
    egress_network_name: str
    gateway_name: str
    browser_name: str
    expires_at: float
    browser_running: bool = True
    gateway_running: bool = True
    gateway_id: str = ""
    browser_id: str = ""


@dataclass(frozen=True, slots=True)
class ManagedNetwork:
    session_digest: str
    name: str
    kind: str
    expires_at: float
    network_id: str = ""


class ShadeContainerEngine(Protocol):
    async def create_network(self, name: str, subnet: str | None,
                             labels: dict[str, str], *, internal: bool) -> None: ...
    async def create_gateway(self, name: str, image: str, egress_network: str,
                             subnet: str, labels: dict[str, str], *,
                             memory_bytes: int, pids_limit: int, transport: str,
                             bridge_lines: tuple[str, ...]) -> None: ...
    async def connect_gateway(self, name: str, session_network: str) -> None: ...
    async def create_browser(self, name: str, image: str, network: str,
                             labels: dict[str, str], *, memory_bytes: int,
                             nano_cpus: int, pids_limit: int) -> None: ...
    async def start_gateway(self, name: str) -> None: ...
    async def wait_gateway_ready(self, name: str) -> None: ...
    async def start_browser(self, name: str) -> None: ...
    async def wait_browser_ready(self, name: str) -> None: ...
    async def remove_container(self, name: str) -> None: ...
    async def remove_network(self, name: str) -> None: ...
    async def list_managed(self) -> list[ManagedRuntime]: ...
    async def list_managed_networks(self) -> list[ManagedNetwork]: ...


class ShadeSessionOrchestrator:
    """One private network, one Tor gateway, and one browser per capability."""

    def __init__(
        self, engine: ShadeContainerEngine, *, browser_image: str,
        gateway_image: str, max_sessions: int = 64,
        browser_memory_bytes: int = 1_073_741_824,
        browser_nano_cpus: int = 1_000_000_000,
        browser_pids_limit: int = 256,
        gateway_memory_bytes: int = 536_870_912,
        gateway_pids_limit: int = 128, tor_transport: str = "direct",
        tor_bridges: tuple[str, ...] = (), clock=time.time,
    ) -> None:
        for label, image in (("browser", browser_image), ("gateway", gateway_image)):
            if not image or any(char.isspace() for char in image):
                raise ValueError(f"a fixed Shade {label} image reference is required")
        if not 1 <= max_sessions <= 4096:
            raise ValueError("Shade runtime capacity is outside the allowed range")
        if not 256 * 1024**2 <= browser_memory_bytes <= 4 * 1024**3:
            raise ValueError("Shade browser memory limit is outside the allowed range")
        if not 100_000_000 <= browser_nano_cpus <= 4_000_000_000:
            raise ValueError("Shade browser CPU limit is outside the allowed range")
        if not 64 <= browser_pids_limit <= 1024:
            raise ValueError("Shade browser process limit is outside the allowed range")
        if not 128 * 1024**2 <= gateway_memory_bytes <= 2 * 1024**3:
            raise ValueError("Shade gateway memory limit is outside the allowed range")
        if not 32 <= gateway_pids_limit <= 512:
            raise ValueError("Shade gateway process limit is outside the allowed range")
        self._start_lock = asyncio.Lock()
        self._engine = engine
        self._browser_image = browser_image
        self._gateway_image = gateway_image
        self._max_sessions = max_sessions
        self._browser_memory = browser_memory_bytes
        self._browser_cpus = browser_nano_cpus
        self._browser_pids = browser_pids_limit
        self._gateway_memory = gateway_memory_bytes
        self._gateway_pids = gateway_pids_limit
        self._tor_transport = tor_transport
        self._tor_bridges = tuple(tor_bridges)
        build_tor_transport_directives(self._tor_transport, self._tor_bridges)
        self._clock = clock

    @staticmethod
    def _digest(capability: str) -> str:
        if not isinstance(capability, str) or not capability or len(capability) > 256:
            raise ShadeRuntimeError("invalid Shade capability")
        try:
            return hashlib.sha256(capability.encode("ascii", errors="strict")).hexdigest()
        except UnicodeEncodeError as exc:
            raise ShadeRuntimeError("invalid Shade capability") from exc

    @staticmethod
    def _subnet(digest: str, attempt: int) -> str:
        count = _POOL.num_addresses // 16
        slot = (int(digest[:16], 16) + attempt) % count
        address = int(_POOL.network_address) + slot * 16
        return str(ipaddress.ip_network((address, 28)))

    async def start(
        self,
        capability: str,
        expires_at: float,
        *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
    ) -> ShadeRuntime:
        """Serialize provisioning and stop issuing Docker mutations after lease loss."""
        async with self._start_lock:
            return await self._start_locked(
                capability, expires_at, assert_owned=assert_owned
            )

    async def _start_locked(
        self,
        capability: str,
        expires_at: float,
        *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
    ) -> ShadeRuntime:
        digest = self._digest(capability)
        if not math.isfinite(expires_at) or (
            assert_owned is None and expires_at <= self._clock()
        ):
            raise ShadeRuntimeError("Shade capability has already expired")
        if assert_owned is not None:
            await assert_owned()
        active = await self._engine.list_managed()
        if assert_owned is not None:
            await assert_owned()
        if any(item.session_digest == digest for item in active):
            raise ShadeRuntimeError("Shade runtime already exists")
        if len(active) >= self._max_sessions:
            raise ShadeRuntimeCapacityError("Shade runtime is at capacity")

        suffix = digest[:24]
        names = {
            "network": f"satori-shade-net-{suffix}",
            "egress": f"satori-shade-egress-{suffix}",
            "gateway": f"satori-shade-tor-{suffix}",
            "browser": f"satori-shade-browser-{suffix}",
        }
        labels = {
            _MANAGED: "true", _SESSION: digest, _EXPIRY: str(int(expires_at))
        }
        last_error: Exception | None = None
        for attempt in range(min(4096, max(64, self._max_sessions * 4))):
            subnet = self._subnet(digest, attempt)
            try:
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.create_network(
                    names["network"], subnet,
                    {**labels, "io.satori.shade.kind": "session"}, internal=True,
                )
                if assert_owned is not None:
                    await assert_owned()
            except ShadeSubnetConflictError as exc:
                last_error = exc
                continue
            except Exception as exc:
                # The create result is ambiguous: the daemon may have created a
                # network before the transport failed, or a name collision may
                # refer to a pre-existing resource. Never delete by name here;
                # the leased orphan-network janitor validates managed labels.
                raise ShadeRuntimeError("Shade session network provisioning failed") from exc

            # From this point the session network is ours. Cleanup is idempotent and
            # unconditional because a Docker response can be lost after resource creation.
            try:
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.create_network(
                    names["egress"], None,
                    {**labels, "io.satori.shade.kind": "egress"}, internal=False,
                )
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.create_gateway(
                    names["gateway"], self._gateway_image, names["egress"], subnet,
                    {**labels, "io.satori.shade.kind": "gateway"},
                    memory_bytes=self._gateway_memory, pids_limit=self._gateway_pids,
                    transport=self._tor_transport, bridge_lines=self._tor_bridges,
                )
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.connect_gateway(names["gateway"], names["network"])
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.start_gateway(names["gateway"])
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.wait_gateway_ready(names["gateway"], assert_owned=assert_owned)
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.create_browser(
                    names["browser"], self._browser_image, names["network"],
                    {**labels, "io.satori.shade.kind": "browser"},
                    memory_bytes=self._browser_memory,
                    nano_cpus=self._browser_cpus, pids_limit=self._browser_pids,
                )
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.start_browser(names["browser"])
                if assert_owned is not None:
                    await assert_owned()
                await self._engine.wait_browser_ready(names["browser"], assert_owned=assert_owned)
                if assert_owned is not None:
                    await assert_owned()
                if not math.isfinite(expires_at) or (
                    assert_owned is None and expires_at <= self._clock()
                ):
                    raise ShadeRuntimeError(
                        "Shade capability expired during runtime provisioning"
                    )
            except BaseException as exc:
                if assert_owned is not None:
                    try:
                        await assert_owned()
                    except Exception as lease_exc:
                        # A successor controller now owns reconciliation. Do not let
                        # this stale operation delete resources it may be adopting.
                        raise ShadeRuntimeError(
                            "Shade provisioning stopped after controller lease loss"
                        ) from lease_exc
                for key in ("browser", "gateway"):
                    if assert_owned is not None:
                        await assert_owned()
                    try:
                        await self._engine.remove_container(names[key])
                    except Exception:
                        pass
                    if assert_owned is not None:
                        await assert_owned()
                for key in ("egress", "network"):
                    if assert_owned is not None:
                        await assert_owned()
                    try:
                        await self._engine.remove_network(names[key])
                    except Exception:
                        pass
                    if assert_owned is not None:
                        await assert_owned()
                if isinstance(exc, (asyncio.CancelledError, ShadeRuntimeError)):
                    raise
                raise ShadeRuntimeError("Shade session provisioning failed") from exc

            return ShadeRuntime(
                digest, names["network"], names["egress"], names["gateway"],
                names["browser"], subnet, expires_at,
            )
        raise ShadeRuntimeCapacityError(
            "no free isolated subnet was available for the Shade session"
        ) from last_error

    async def _remove(
        self,
        runtime: ManagedRuntime,
        *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        failures = 0
        network_ids: dict[str, str] = {}
        list_networks = getattr(self._engine, "list_managed_networks", None)
        if callable(list_networks):
            if assert_owned is not None:
                await assert_owned()
            networks = await list_networks()
            if assert_owned is not None:
                await assert_owned()
            for network in networks:
                if network.session_digest == runtime.session_digest:
                    network_ids[network.kind] = network.network_id
        # Continue after individual failures: a failed browser stop must not prevent
        # attempting gateway teardown and network cleanup. A later janitor pass retries.
        for name in (runtime.browser_name, runtime.gateway_name):
            if name:
                if assert_owned is not None:
                    await assert_owned()
                try:
                    await self._engine.remove_container(
                        runtime.browser_id
                        if name == runtime.browser_name and runtime.browser_id
                        else runtime.gateway_id
                        if name == runtime.gateway_name and runtime.gateway_id
                        else name
                    )
                except ShadeRuntimeLeaseError:
                    raise
                except Exception:
                    failures += 1
                if assert_owned is not None:
                    await assert_owned()
        for kind, name in (
            ("session", runtime.network_name),
            ("egress", runtime.egress_network_name),
        ):
            if name:
                if assert_owned is not None:
                    await assert_owned()
                try:
                    await self._engine.remove_network(network_ids.get(kind) or name)
                except ShadeRuntimeLeaseError:
                    raise
                except Exception:
                    failures += 1
                if assert_owned is not None:
                    await assert_owned()
        if failures:
            raise ShadeRuntimeCleanupError("Shade runtime cleanup is incomplete")

    async def replace_identity(
        self,
        old_capability: str,
        new_capability: str,
        expires_at: float,
        *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
        operation_context_factory: Callable[[str], object] | None = None,
    ) -> ShadeRuntime:
        """Destroy the old browser/Tor gateway before creating a fresh identity.

        The caller must atomically rotate/revoke the Redis capability as part of
        the control-plane transaction. This method never receives or stores tokens.
        """
        old_digest = self._digest(old_capability)
        new_digest = self._digest(new_capability)
        if old_digest == new_digest:
            raise ShadeRuntimeError("new Shade identity must use a fresh capability")
        async with self._start_lock:
            if not math.isfinite(expires_at) or expires_at <= self._clock():
                raise ShadeRuntimeError("new Shade capability has already expired")
            if assert_owned is not None:
                await assert_owned()
            if operation_context_factory is None:
                active = await self._engine.list_managed()
            else:
                with operation_context_factory(old_digest):
                    active = await self._engine.list_managed()
            if assert_owned is not None:
                await assert_owned()
            if any(item.session_digest == new_digest for item in active):
                raise ShadeRuntimeError("new Shade capability already has a runtime")
            matches = [item for item in active if item.session_digest == old_digest]
            if len(matches) != 1:
                raise ShadeRuntimeError("old Shade runtime is missing or ambiguous")
            if operation_context_factory is None:
                await self._remove(matches[0], assert_owned=assert_owned)
            else:
                with operation_context_factory(old_digest):
                    await self._remove(matches[0], assert_owned=assert_owned)
            # A fresh gateway process creates an independent Tor client instance;
            # no old browser profile, cookie jar, cache or Tor state is reused.
            if operation_context_factory is None:
                return await self._start_locked(
                    new_capability, expires_at, assert_owned=assert_owned
                )
            with operation_context_factory(new_digest):
                return await self._start_locked(
                    new_capability, expires_at, assert_owned=assert_owned
                )

    async def browser_container(self, capability: str) -> str:
        """Resolve exactly one managed browser container for a capability."""
        digest = self._digest(capability)
        matches = [
            item for item in await self._engine.list_managed()
            if item.session_digest == digest and item.browser_name
        ]
        if len(matches) != 1:
            raise ShadeRuntimeError("Shade browser runtime is missing or ambiguous")
        return matches[0].browser_id or matches[0].browser_name

    async def stop(
        self,
        capability: str,
        *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
    ) -> bool:
        async with self._start_lock:
            digest = self._digest(capability)
            if assert_owned is not None:
                await assert_owned()
            matches = [
                item for item in await self._engine.list_managed()
                if item.session_digest == digest
            ]
            if assert_owned is not None:
                await assert_owned()
            if not matches:
                return False
            if len(matches) != 1:
                raise ShadeRuntimeError("ambiguous managed Shade runtime state")
            await self._remove(matches[0], assert_owned=assert_owned)
            return True

    async def cleanup_expired(
        self, is_digest_active: Callable[[str], bool] | None = None, *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
        session_lease_provider: Callable[[str], object] | None = None,
        controller_lease: object | None = None,
    ) -> int:
        """Remove expired runtimes using Redis server time when a validator is supplied."""
        async with self._start_lock:
            now = self._clock()
            if assert_owned is not None:
                await assert_owned()
            inventory = await self._engine.list_managed()
            if assert_owned is not None:
                await assert_owned()
            if is_digest_active is None:
                expired = [item for item in inventory if item.expires_at <= now]
            else:
                expired = []
                for item in inventory:
                    if assert_owned is not None:
                        await assert_owned()
                    active = await asyncio.to_thread(is_digest_active, item.session_digest)
                    if assert_owned is not None:
                        await assert_owned()
                    if not active:
                        expired.append(item)
            removed = 0
            failures = 0
            for runtime in expired:
                if assert_owned is not None:
                    await assert_owned()
                try:
                    async with _session_cleanup_guard(
                        session_lease_provider, runtime.session_digest, controller_lease
                    ):
                        if assert_owned is not None:
                            await assert_owned()
                        await self._remove(runtime, assert_owned=assert_owned)
                except ShadeRuntimeCleanupError:
                    failures += 1
                    continue
                removed += 1
            if failures:
                raise ShadeRuntimeError(
                    f"Shade expired-runtime cleanup incomplete for {failures} runtime(s)"
                )
            return removed

    async def cleanup_inactive(
        self,
        is_digest_active: Callable[[str], bool],
        *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
        session_lease_provider: Callable[[str], object] | None = None,
        controller_lease: object | None = None,
    ) -> int:
        """Remove managed runtimes whose volatile Redis capability no longer exists."""
        async with self._start_lock:
            removed = 0
            failures = 0
            if assert_owned is not None:
                await assert_owned()
            inventory = await self._engine.list_managed()
            if assert_owned is not None:
                await assert_owned()
            for runtime in inventory:
                if assert_owned is not None:
                    await assert_owned()
                active = await asyncio.to_thread(
                    is_digest_active, runtime.session_digest
                )
                if assert_owned is not None:
                    await assert_owned()
                if active:
                    continue
                if assert_owned is not None:
                    await assert_owned()
                try:
                    async with _session_cleanup_guard(
                        session_lease_provider, runtime.session_digest, controller_lease
                    ):
                        if assert_owned is not None:
                            await assert_owned()
                        await self._remove(runtime, assert_owned=assert_owned)
                except ShadeRuntimeCleanupError:
                    failures += 1
                    continue
                removed += 1
            if failures:
                raise ShadeRuntimeError(
                    f"Shade inactive-runtime cleanup incomplete for {failures} runtime(s)"
                )
            return removed

    async def cleanup_incomplete(
        self, *,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
        session_lease_provider: Callable[[str], object] | None = None,
        controller_lease: object | None = None,
    ) -> int:
        """Remove partially provisioned runtimes left by a controller crash.

        A complete session always has exactly one browser and one Tor gateway.
        The janitor holds the distributed controller lease before calling this,
        so no live provisioning operation can be mistaken for an orphan.
        """
        async with self._start_lock:
            if assert_owned is not None:
                await assert_owned()
            inventory = await self._engine.list_managed()
            if assert_owned is not None:
                await assert_owned()
            incomplete = [
                item for item in inventory
                if (
                    not item.browser_name
                    or not item.gateway_name
                    or not item.browser_running
                    or not item.gateway_running
                )
            ]
            removed = 0
            failures = 0
            for runtime in incomplete:
                if assert_owned is not None:
                    await assert_owned()
                try:
                    async with _session_cleanup_guard(
                        session_lease_provider, runtime.session_digest, controller_lease
                    ):
                        if assert_owned is not None:
                            await assert_owned()
                        await self._remove(runtime, assert_owned=assert_owned)
                except ShadeRuntimeCleanupError:
                    failures += 1
                    continue
                removed += 1
            if failures:
                raise ShadeRuntimeError(
                    f"Shade incomplete-runtime cleanup incomplete for {failures} runtime(s)"
                )
            return removed

    async def cleanup_orphan_networks(
        self, *, assert_owned: Callable[[], Awaitable[None]] | None = None,
        session_lease_provider: Callable[[str], object] | None = None,
        controller_lease: object | None = None,
    ) -> int:
        """Remove managed session networks left behind before any container existed."""
        async with self._start_lock:
            list_networks = getattr(self._engine, "list_managed_networks", None)
            if not callable(list_networks):
                return 0
            if assert_owned is not None:
                await assert_owned()
            active = {
                item.session_digest for item in await self._engine.list_managed()
            }
            if assert_owned is not None:
                await assert_owned()
            networks = await list_networks()
            if assert_owned is not None:
                await assert_owned()
            removed = 0
            failures = 0
            for network in networks:
                if network.session_digest in active:
                    continue
                if assert_owned is not None:
                    await assert_owned()
                async with _session_cleanup_guard(
                    session_lease_provider, network.session_digest, controller_lease
                ):
                    if assert_owned is not None:
                        await assert_owned()
                    try:
                        await self._engine.remove_network(
                            network.network_id or network.name
                        )
                    except ShadeRuntimeLeaseError:
                        raise
                    except Exception:
                        # Keep reconciling other resources, but report the incomplete
                        # pass so operators and the next retry can see the failure.
                        failures += 1
                        continue
                    if assert_owned is not None:
                        await assert_owned()
                removed += 1
            if failures:
                raise ShadeRuntimeError(
                    f"Shade orphan-network cleanup incomplete for {failures} network(s)"
                )
            return removed
