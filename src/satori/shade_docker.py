"""Asynchronous Docker Engine adapter for isolated Shade sessions."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import io
import math
import re
import secrets
import tarfile
import time
from typing import Any
from urllib.parse import quote

import httpx

from satori.shade_docker_gateway import ShadeDockerGatewayClient
from satori.shade_runtime import (
    ManagedNetwork,
    ManagedRuntime,
    ShadeRuntimeError,
    ShadeRuntimeLeaseError,
    ShadeSubnetConflictError,
)

_SESSION = "io.satori.shade.session"


class DockerEngineError(ShadeRuntimeError):
    """Docker Engine rejected or failed a controlled Shade operation."""


class ShadeDockerEngine:
    """Docker adapter with fixed container settings and a fenced gateway transport."""

    def __init__(
        self, socket_path: str = "/var/run/docker.sock", *,
        api_version: str = "v1.45", timeout_seconds: float = 10.0,
        gateway_url: str | None = None, gateway_secret: str | None = None,
        gateway_ca_file: str | None = None,
        gateway_client_cert_file: str | None = None,
        gateway_client_key_file: str | None = None,
    ) -> None:
        if not socket_path.startswith("/"):
            raise ValueError("Docker socket path must be absolute")
        if not api_version.startswith("v1."):
            raise ValueError("unsupported Docker Engine API version")
        if bool(gateway_url) != bool(gateway_secret):
            raise ValueError("Shade Docker gateway URL and secret must be configured together")
        if bool(gateway_client_cert_file) != bool(gateway_client_key_file):
            raise ValueError("Shade Docker gateway client certificate and key must be paired")
        if gateway_url and gateway_url.startswith("https://") and not gateway_ca_file:
            raise ValueError("HTTPS Shade Docker gateway requires a trusted CA file")
        self._api_version = api_version
        self._pending_secrets: dict[str, tuple[str, str, bytes, int, int, int]] = {}
        self._mutation_lock = asyncio.Lock()
        if gateway_url and gateway_secret:
            self._client = ShadeDockerGatewayClient(
                gateway_url, gateway_secret, api_version=api_version,
                timeout_seconds=timeout_seconds,
                verify=gateway_ca_file or True,
                client_cert=(
                    (gateway_client_cert_file, gateway_client_key_file)
                    if gateway_client_cert_file and gateway_client_key_file else None
                ),
            )
            self._via_gateway = True
        else:
            self._client = httpx.AsyncClient(
                base_url="http://docker/",
                transport=httpx.AsyncHTTPTransport(uds=socket_path),
                timeout=httpx.Timeout(timeout_seconds, connect=2.0),
                trust_env=False,
            )
            self._via_gateway = False

    async def aclose(self) -> None:
        async with self._mutation_lock:
            self._pending_secrets.clear()
            await self._client.aclose()

    async def ping(self) -> bool:
        """Check the unversioned Docker ping endpoint without exposing response details."""
        try:
            if self._via_gateway:
                return await self._client.ping()
            response = await self._client.request("GET", "/_ping")
        except httpx.HTTPError as exc:
            raise DockerEngineError("Docker Engine is unavailable") from exc
        if response.status_code != 200:
            raise DockerEngineError("Docker Engine readiness check failed")
        return response.text.strip().upper() == "OK"

    async def _request(self, method: str, path: str, *, expected: set[int],
                       json: dict[str, Any] | None = None) -> httpx.Response:
        try:
            versioned_path = f"/{self._api_version}/{path.lstrip('/')}"
            response = await self._client.request(method, versioned_path, json=json)
        except httpx.HTTPError as exc:
            raise DockerEngineError("Docker Engine is unavailable") from exc
        if response.status_code not in expected:
            raise DockerEngineError(
                f"Docker Engine operation failed with HTTP {response.status_code}"
            )
        return response

    async def _mutating_request(
        self,
        method: str,
        path: str,
        *,
        expected: set[int],
        json: dict[str, Any] | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Serialize and drain a Docker mutation before propagating cancellation.

        Docker may commit a mutation even when its response is lost. Letting the
        caller roll back while the request is still in flight can race that late
        commit. The gateway adapter additionally admits the request under both
        Redis lease domains and retains that admission until the response drains.
        Direct-socket mode remains a development/test fallback only.
        """
        versioned_path = f"/{self._api_version}/{path.lstrip('/')}"
        async with self._mutation_lock:
            request_task = asyncio.create_task(
                self._client.request(
                    method, versioned_path, json=json, content=content, headers=headers
                )
            )
            try:
                response = await asyncio.shield(request_task)
            except asyncio.CancelledError:
                try:
                    await request_task
                except BaseException:
                    # Preserve cancellation; the caller will reconcile ambiguous state.
                    pass
                raise
            except httpx.HTTPError as exc:
                raise DockerEngineError("Docker Engine is unavailable") from exc
            if self._via_gateway and response.status_code == 409:
                try:
                    detail = response.json().get("detail")
                except (AttributeError, ValueError):
                    detail = None
                if detail == "Fencing lease is stale":
                    raise ShadeRuntimeLeaseError(
                        "Shade Docker gateway rejected the fencing lease"
                    )
            if response.status_code not in expected:
                raise DockerEngineError(
                    f"Docker Engine operation failed with HTTP {response.status_code}"
                )
            return response

    @staticmethod
    def _container_id(response: httpx.Response) -> str:
        try:
            container_id = response.json().get("Id")
        except (AttributeError, ValueError) as exc:
            raise DockerEngineError("Docker Engine returned an invalid container identity") from exc
        if (
            not isinstance(container_id, str)
            or not re.fullmatch(r"[0-9a-f]{12,64}", container_id)
        ):
            raise DockerEngineError("Docker Engine returned an invalid container identity")
        return container_id

    async def _upload_secret_file(self, container_id: str, filename: str,
                                  secret: bytes, *, mode: int = 0o400,
                                  uid: int = 10001, gid: int = 10001) -> None:
        """Inject a one-shot secret into a container tmpfs, never its Env metadata."""
        expected_metadata = {
            "bridges": (0o444, 0, 0),
            "control.token": (0o400, 10001, 10001),
        }
        if (
            not isinstance(container_id, str)
            or not re.fullmatch(r"[0-9a-f]{12,64}", container_id)
            or not isinstance(filename, str)
            or filename not in expected_metadata
            or not isinstance(secret, bytes)
            or not secret
            or len(secret) > 16_384
            or (mode, uid, gid) != expected_metadata.get(filename)
        ):
            raise DockerEngineError("Shade ephemeral secret payload is invalid")
        archive = io.BytesIO()
        info = tarfile.TarInfo(filename)
        info.type = tarfile.REGTYPE
        info.size = len(secret)
        info.mode = mode
        info.uid = uid
        info.gid = gid
        info.mtime = 0
        info.uname = ""
        info.gname = ""
        info.linkname = ""
        info.pax_headers = {}
        with tarfile.open(fileobj=archive, mode="w", format=tarfile.USTAR_FORMAT) as bundle:
            bundle.addfile(info, io.BytesIO(secret))
        path = (
            f"/containers/{quote(container_id, safe='')}"
            "/archive?path=%2Frun%2Fshade"
        )
        try:
            await self._mutating_request(
                "PUT", path, expected={200}, content=archive.getvalue(),
                headers={"Content-Type": "application/x-tar"},
            )
        except DockerEngineError as exc:
            raise DockerEngineError("Shade secret injection failed") from exc

    async def create_network(self, name: str, subnet: str | None,
                             labels: dict[str, str], *, internal: bool) -> None:
        payload: dict[str, Any] = {
            "Name": name, "CheckDuplicate": True, "Driver": "bridge",
            "Internal": internal, "Attachable": False, "EnableIPv6": False,
            "Labels": labels,
        }
        if subnet:
            payload["IPAM"] = {"Driver": "default", "Config": [{"Subnet": subnet}]}
        response = await self._mutating_request(
            "POST", "/networks/create", expected={201, 409}, json=payload
        )
        if response.status_code == 409:
            try:
                detail = response.json().get("message", "")
            except (AttributeError, ValueError):
                detail = ""
            if isinstance(detail, str) and "pool overlaps" in detail.lower():
                raise ShadeSubnetConflictError(
                    "Shade session subnet overlaps an existing Docker network"
                )
            raise DockerEngineError("Docker network creation conflict")
        if response.status_code != 201:
            raise DockerEngineError(
                f"Docker Engine operation failed with HTTP {response.status_code}"
            )

    async def create_gateway(self, name: str, image: str, egress_network: str,
                             subnet: str, labels: dict[str, str], *,
                             memory_bytes: int, pids_limit: int, transport: str = "direct",
                             bridge_lines: tuple[str, ...] = ()) -> None:
        from satori.shade_tor_config import build_tor_transport_directives

        build_tor_transport_directives(transport, bridge_lines)
        gateway_env = [
            f"SHADE_SESSION_CIDR={subnet}",
            f"SHADE_TOR_TRANSPORT={transport}",
            "SHADE_BRIDGE_FILE=/run/shade/bridges",
        ]
        response = await self._mutating_request(
            "POST", f"/containers/create?name={quote(name, safe='')}", expected={201},
            json={
                "Image": image, "Env": gateway_env,
                "Labels": labels, "ExposedPorts": {"9050/tcp": {}},
                "HostConfig": {
                    "NetworkMode": egress_network, "ReadonlyRootfs": True,
                    "Privileged": False, "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "Memory": memory_bytes, "MemorySwap": memory_bytes,
                    "PidsLimit": pids_limit, "Init": True,
                    "RestartPolicy": {"Name": "no"},
                    "Tmpfs": {
                        "/tmp": "rw,noexec,nosuid,size=64m,mode=1777",
                        "/run/shade": "rw,noexec,nosuid,size=1m,mode=0755",
                    },
                    "Binds": [], "PortBindings": {}, "PublishAllPorts": False,
                },
            },
        )
        if bridge_lines:
            container_id = self._container_id(response)
            self._pending_secrets[name] = (
                container_id, "bridges",
                ("\n".join(bridge_lines) + "\n").encode("ascii"),
                0o444, 0, 0,
            )

    async def connect_gateway(self, name: str, session_network: str) -> None:
        await self._mutating_request(
            "POST", f"/networks/{quote(session_network, safe='')}/connect",
            expected={200},
            json={"Container": name, "EndpointConfig": {"Aliases": ["shade-tor"]}},
        )

    async def create_browser(self, name: str, image: str, network: str,
                             labels: dict[str, str], *, memory_bytes: int,
                             nano_cpus: int, pids_limit: int) -> None:
        digest = labels.get(_SESSION, "")
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise DockerEngineError("Shade browser session identity is invalid")
        # The control credential is independent of the session capability digest.
        # Docker labels are visible through Engine inventory and must never double
        # as the browser agent's authentication secret.
        control_token = secrets.token_hex(32)
        proxy = "socks5h://shade-tor:9050"
        response = await self._mutating_request(
            "POST", f"/containers/create?name={quote(name, safe='')}", expected={201},
            json={
                "Image": image,
                "Env": [
                    "SHADE_BROWSER_CONTROL_TOKEN_FILE=/run/shade/control.token",
                    f"HTTP_PROXY={proxy}", f"HTTPS_PROXY={proxy}", f"ALL_PROXY={proxy}",
                    f"http_proxy={proxy}", f"https_proxy={proxy}", f"all_proxy={proxy}",
                    "NO_PROXY=127.0.0.1,localhost,shade-tor",
                    "no_proxy=127.0.0.1,localhost,shade-tor",
                ],
                "Labels": labels,
                "HostConfig": {
                    "NetworkMode": network, "ReadonlyRootfs": True,
                    "Privileged": False, "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "Memory": memory_bytes, "MemorySwap": memory_bytes, "NanoCpus": nano_cpus,
                    "PidsLimit": pids_limit, "Init": True,
                    "RestartPolicy": {"Name": "no"},
                    "Tmpfs": {
                        "/tmp": "rw,noexec,nosuid,size=128m,mode=1777",
                        "/run": "rw,noexec,nosuid,size=32m,mode=0755",
                        "/run/shade": "rw,noexec,nosuid,size=1m,mode=0700,uid=10001,gid=10001",
                        "/home/shade": "rw,noexec,nosuid,size=128m,mode=0700,uid=10001,gid=10001",
                    },
                    "Binds": [], "PortBindings": {}, "PublishAllPorts": False,
                    "ReadonlyPaths": ["/proc/bus", "/proc/fs", "/proc/irq", "/proc/sys"],
                    "MaskedPaths": ["/proc/kcore", "/proc/keys", "/proc/timer_list"],
                },
            },
        )
        self._pending_secrets[name] = (
            self._container_id(response), "control.token", control_token.encode("ascii"),
            0o400, 10001, 10001,
        )

    async def start_gateway(self, name: str) -> None:
        try:
            await self._mutating_request(
                "POST", f"/containers/{quote(name, safe='')}/start", expected={204, 304}
            )
        except BaseException:
            self._pending_secrets.pop(name, None)
            raise
        pending = self._pending_secrets.pop(name, None)
        if pending is not None:
            container_id, filename, secret, mode, uid, gid = pending
            await self._upload_secret_file(
                container_id, filename, secret, mode=mode, uid=uid, gid=gid
            )

    async def wait_gateway_ready(
        self, name: str, *, timeout_seconds: float = 120.0,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if assert_owned is not None:
                await assert_owned()
            response = await self._request(
                "GET", f"/containers/{quote(name, safe='')}/json", expected={200}
            )
            try:
                state = response.json().get("State", {})
                health = state.get("Health", {}).get("Status")
            except (AttributeError, ValueError) as exc:
                raise DockerEngineError("Docker Engine returned invalid health state") from exc
            if state.get("Status") == "running" and health == "healthy":
                return
            if state.get("Status") in {"exited", "dead"} or health == "unhealthy":
                raise DockerEngineError("Shade Tor gateway failed its health check")
            await asyncio.sleep(1)
            if assert_owned is not None:
                await assert_owned()
        raise DockerEngineError("Shade Tor gateway readiness timed out")

    async def start_browser(self, name: str) -> None:
        try:
            await self._mutating_request(
                "POST", f"/containers/{quote(name, safe='')}/start", expected={204, 304}
            )
        except BaseException:
            self._pending_secrets.pop(name, None)
            raise
        pending = self._pending_secrets.pop(name, None)
        if pending is not None:
            container_id, filename, secret, mode, uid, gid = pending
            await self._upload_secret_file(
                container_id, filename, secret, mode=mode, uid=uid, gid=gid
            )

    async def wait_browser_ready(
        self, name: str, *, timeout_seconds: float = 120.0,
        assert_owned: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Wait until the injected control token is accepted and the agent is healthy."""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if assert_owned is not None:
                await assert_owned()
            response = await self._request(
                "GET", f"/containers/{quote(name, safe='')}/json", expected={200}
            )
            try:
                state = response.json().get("State", {})
                health = state.get("Health", {}).get("Status")
            except (AttributeError, ValueError) as exc:
                raise DockerEngineError("Docker Engine returned invalid health state") from exc
            if state.get("Status") == "running" and health == "healthy":
                return
            if state.get("Status") in {"exited", "dead"} or health == "unhealthy":
                raise DockerEngineError("Shade browser agent failed its health check")
            await asyncio.sleep(1)
            if assert_owned is not None:
                await assert_owned()
        raise DockerEngineError("Shade browser agent readiness timed out")

    async def remove_container(self, name: str) -> None:
        self._pending_secrets.pop(name, None)
        await self._mutating_request(
            "DELETE", f"/containers/{quote(name, safe='')}?force=true&v=false",
            expected={204, 404},
        )

    async def remove_network(self, name: str) -> None:
        await self._mutating_request(
            "DELETE", f"/networks/{quote(name, safe='')}", expected={204, 404}
        )

    async def list_managed(self) -> list[ManagedRuntime]:
        filters = quote('{"label":["io.satori.shade.managed=true"]}', safe="")
        response = await self._request(
            "GET", f"/containers/json?all=1&filters={filters}", expected={200}
        )
        try:
            rows = response.json()
        except ValueError as exc:
            raise DockerEngineError("Docker Engine returned invalid inventory") from exc
        if not isinstance(rows, list):
            raise DockerEngineError("Docker Engine returned invalid inventory")

        grouped: dict[str, dict[str, str | float | bool]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            labels, names = row.get("Labels"), row.get("Names")
            if not isinstance(labels, dict):
                continue
            if labels.get("io.satori.shade.managed") != "true":
                continue
            if (
                not isinstance(names, list)
                or len(names) != 1
                or not isinstance(names[0], str)
            ):
                continue
            digest = labels.get("io.satori.shade.session")
            expiry = labels.get("io.satori.shade.expires-at")
            kind = labels.get("io.satori.shade.kind")
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)
            ):
                continue
            if not isinstance(kind, str) or kind not in {"browser", "gateway"}:
                continue
            if (
                not isinstance(expiry, str)
                or not expiry.isdecimal()
                or not 1 <= len(expiry) <= 12
            ):
                continue
            expires_at = float(int(expiry))
            if not math.isfinite(expires_at) or expires_at <= 0:
                continue
            raw_name = names[0]
            if not raw_name.startswith("/") or raw_name.count("/") != 1:
                continue
            name = raw_name[1:]
            suffix = digest[:24]
            expected_prefix = (
                "satori-shade-browser-" if kind == "browser" else "satori-shade-tor-"
            )
            if name != expected_prefix + suffix:
                continue
            container_id = row.get("Id")
            if (
                not isinstance(container_id, str)
                or not re.fullmatch(r"[0-9a-f]{12,64}", container_id)
            ):
                # Ignore a malformed row without poisoning otherwise valid inventory.
                # Duplicate valid identities remain a hard failure below.
                continue
            item = grouped.get(digest)
            if item is None:
                item = {
                    "expires_at": expires_at,
                    "network_name": f"satori-shade-net-{suffix}",
                    "egress_network_name": f"satori-shade-egress-{suffix}",
                    "gateway_name": "",
                    "browser_name": "",
                    "gateway_running": False,
                    "browser_running": False,
                }
            elif item["expires_at"] != expires_at:
                raise DockerEngineError(
                    "Docker Engine inventory contains inconsistent managed container expiry"
                )
            identity_key = "gateway_name" if kind == "gateway" else "browser_name"
            if item[identity_key]:
                raise DockerEngineError(
                    "Docker Engine inventory contains a duplicate managed container identity"
                )
            grouped.setdefault(digest, item)
            item[identity_key] = name
            item["gateway_id" if kind == "gateway" else "browser_id"] = container_id
            state = row.get("State")
            status = row.get("Status")
            running = (
                state == "running"
                and isinstance(status, str)
                and status.startswith("Up ")
                and "(unhealthy)" not in status.lower()
            )
            item["gateway_running" if kind == "gateway" else "browser_running"] = running

        return [
            ManagedRuntime(
                session_digest=digest,
                network_name=str(item["network_name"]),
                egress_network_name=str(item["egress_network_name"]),
                gateway_name=str(item["gateway_name"]),
                browser_name=str(item["browser_name"]),
                expires_at=float(item["expires_at"]),
                browser_running=bool(item["browser_running"]),
                gateway_running=bool(item["gateway_running"]),
                gateway_id=str(item.get("gateway_id", "")),
                browser_id=str(item.get("browser_id", "")),
            )
            for digest, item in grouped.items()
        ]

    async def list_managed_networks(self) -> list[ManagedNetwork]:
        """Inventory only networks carrying the private Shade management labels."""
        filters = quote('{"label":["io.satori.shade.managed=true"]}', safe="")
        response = await self._request(
            "GET", f"/networks?filters={filters}", expected={200}
        )
        try:
            rows = response.json()
        except ValueError as exc:
            raise DockerEngineError("Docker Engine returned invalid network inventory") from exc
        if not isinstance(rows, list):
            raise DockerEngineError("Docker Engine returned invalid network inventory")

        managed: list[ManagedNetwork] = []
        identities: dict[str, tuple[float, set[str]]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            labels = row.get("Labels")
            if not isinstance(labels, dict):
                continue
            if labels.get("io.satori.shade.managed") != "true":
                continue
            digest = labels.get("io.satori.shade.session")
            kind = labels.get("io.satori.shade.kind")
            name = row.get("Name")
            expiry = labels.get("io.satori.shade.expires-at")
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)
            ):
                continue
            if not isinstance(kind, str) or kind not in {"session", "egress"}:
                continue
            if not isinstance(name, str):
                continue
            if (
                not isinstance(expiry, str)
                or not expiry.isdecimal()
                or not 1 <= len(expiry) <= 12
            ):
                continue
            suffix = digest[:24]
            expected = {
                "session": f"satori-shade-net-{suffix}",
                "egress": f"satori-shade-egress-{suffix}",
            }
            if name != expected[kind]:
                continue
            expires_at = float(int(expiry))
            if not math.isfinite(expires_at) or expires_at <= 0:
                continue
            network_id = row.get("Id")
            if (
                not isinstance(network_id, str)
                or not re.fullmatch(r"[0-9a-f]{12,64}", network_id)
            ):
                continue
            previous = identities.get(digest)
            if previous is not None:
                previous_expiry, previous_kinds = previous
                if previous_expiry != expires_at or kind in previous_kinds:
                    raise DockerEngineError(
                        "Docker Engine inventory contains duplicate or inconsistent "
                        "managed network identity"
                    )
                previous_kinds.add(kind)
            else:
                identities[digest] = (expires_at, {kind})
            managed.append(ManagedNetwork(digest, name, kind, expires_at, network_id))
        return managed
