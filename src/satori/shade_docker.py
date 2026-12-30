"""Minimal asynchronous Docker Engine API adapter for Shade runtimes.

This adapter talks only to a local Unix socket. All container settings are
constructed here; callers cannot pass mounts, host ports, capabilities, commands,
environment variables, or arbitrary Docker options.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from satori.shade_runtime import ManagedRuntime, ShadeRuntimeError


class DockerEngineError(ShadeRuntimeError):
    """Docker Engine rejected or failed a controlled Shade operation."""


class ShadeDockerEngine:
    """Restricted Docker Engine client for per-session Shade containers."""

    def __init__(
        self,
        socket_path: str = "/var/run/docker.sock",
        *,
        api_version: str = "v1.45",
        timeout_seconds: float = 10.0,
    ) -> None:
        if not socket_path.startswith("/"):
            raise ValueError("Docker socket path must be absolute")
        if not api_version.startswith("v1."):
            raise ValueError("unsupported Docker Engine API version")
        self._client = httpx.AsyncClient(
            base_url=f"http://docker/{api_version}",
            transport=httpx.AsyncHTTPTransport(uds=socket_path),
            timeout=httpx.Timeout(timeout_seconds, connect=2.0),
            trust_env=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        expected: set[int],
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        try:
            response = await self._client.request(method, path, json=json)
        except httpx.HTTPError as exc:
            raise DockerEngineError("Docker Engine is unavailable") from exc
        if response.status_code not in expected:
            # Docker errors can include image, filesystem, and runtime details.
            # Do not propagate response bodies into API errors or logs.
            raise DockerEngineError(
                f"Docker Engine operation failed with HTTP {response.status_code}"
            )
        return response

    async def create_network(
        self, name: str, subnet: str, labels: dict[str, str]
    ) -> None:
        await self._request(
            "POST",
            "/networks/create",
            expected={201},
            json={
                "Name": name,
                "CheckDuplicate": True,
                "Driver": "bridge",
                "Internal": True,
                "Attachable": False,
                "EnableIPv6": False,
                "Labels": labels,
                "IPAM": {
                    "Driver": "default",
                    "Config": [{"Subnet": subnet}],
                },
                "Options": {
                    "com.docker.network.bridge.enable_ip_masquerade": "false",
                    "com.docker.network.bridge.enable_icc": "false",
                },
            },
        )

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
    ) -> None:
        await self._request(
            "POST",
            f"/containers/create?name={quote(name, safe='')}",
            expected={201},
            json={
                "Image": image,
                "Labels": labels,
                "HostConfig": {
                    "NetworkMode": network,
                    "ReadonlyRootfs": True,
                    "Privileged": False,
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "Memory": memory_bytes,
                    "NanoCpus": nano_cpus,
                    "PidsLimit": pids_limit,
                    "Init": True,
                    "RestartPolicy": {"Name": "no"},
                    "Tmpfs": {
                        "/tmp": "rw,noexec,nosuid,size=128m,mode=1777",
                        "/run": "rw,noexec,nosuid,size=32m,mode=0755",
                        "/home/shade": "rw,noexec,nosuid,size=128m,mode=0700",
                    },
                    "Binds": [],
                    "PortBindings": {},
                    "PublishAllPorts": False,
                    "ReadonlyPaths": ["/proc/bus", "/proc/fs", "/proc/irq", "/proc/sys"],
                    "MaskedPaths": ["/proc/kcore", "/proc/keys", "/proc/timer_list"],
                },
                "NetworkingConfig": {
                    "EndpointsConfig": {network: {"Aliases": ["shade-browser"]}}
                },
            },
        )

    async def start_browser(self, name: str) -> None:
        await self._request(
            "POST",
            f"/containers/{quote(name, safe='')}/start",
            expected={204, 304},
        )

    async def remove_browser(self, name: str) -> None:
        await self._request(
            "DELETE",
            f"/containers/{quote(name, safe='')}?force=true&v=false",
            expected={204, 404},
        )

    async def remove_network(self, name: str) -> None:
        await self._request(
            "DELETE",
            f"/networks/{quote(name, safe='')}",
            expected={204, 404},
        )

    async def list_managed(self) -> list[ManagedRuntime]:
        response = await self._request(
            "GET",
            "/containers/json?all=1&filters="
            + quote('{"label":["io.satori.shade.managed=true"]}', safe=""),
            expected={200},
        )
        try:
            rows = response.json()
        except ValueError as exc:
            raise DockerEngineError("Docker Engine returned invalid inventory") from exc
        if not isinstance(rows, list):
            raise DockerEngineError("Docker Engine returned invalid inventory")

        managed: list[ManagedRuntime] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            labels = row.get("Labels")
            names = row.get("Names")
            if not isinstance(labels, dict) or not isinstance(names, list):
                continue
            if labels.get("io.satori.shade.managed") != "true":
                continue
            digest = labels.get("io.satori.shade.session", "")
            expiry = labels.get("io.satori.shade.expires-at", "")
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                continue
            try:
                expires_at = float(int(expiry))
            except (TypeError, ValueError):
                continue
            name = str(names[0]).lstrip("/") if names else ""
            if not name.startswith("satori-shade-browser-"):
                continue
            suffix = name.removeprefix("satori-shade-browser-")
            if suffix != digest[:24]:
                continue
            managed.append(
                ManagedRuntime(
                    session_digest=digest,
                    network_name=f"satori-shade-net-{suffix}",
                    browser_name=name,
                    expires_at=expires_at,
                )
            )
        return managed
