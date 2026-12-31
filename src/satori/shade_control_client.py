"""Authenticated HTTP client for the private Satori Shade controller.

Capabilities are sent only in JSON bodies. Redirects are disabled, TLS is
verified by httpx, and mutation requests are never automatically retried.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


class ShadeControlClientError(RuntimeError):
    """The private Shade control plane is unavailable or rejected an operation."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class ShadeControlSession:
    capability: str
    expires_at: float


class ShadeControlClient:
    def __init__(
        self,
        base_url: str,
        shared_secret: str,
        *,
        timeout_seconds: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
        ca_file: str | None = None,
        client_cert_file: str | None = None,
        client_key_file: str | None = None,
    ) -> None:
        parsed = urlsplit(base_url)
        local_http = parsed.scheme == "http" and parsed.hostname in {
            "localhost", "127.0.0.1", "::1", "shade-controller"
        }
        if (
            (parsed.scheme != "https" and not local_http)
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Shade controller URL must use HTTPS")
        if len(shared_secret) < 32:
            raise ValueError("Shade controller secret must contain at least 256 bits")
        if not 1 <= timeout_seconds <= 30:
            raise ValueError("Shade controller timeout is outside the allowed range")
        if bool(client_cert_file) != bool(client_key_file):
            raise ValueError("Shade controller client certificate and key must be paired")
        self._shared_secret = shared_secret
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=httpx.Timeout(timeout_seconds, connect=min(2.0, timeout_seconds)),
            follow_redirects=False,
            trust_env=False,
            verify=ca_file or True,
            cert=(client_cert_file, client_key_file) if client_cert_file else None,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        capability: str | None = None,
        payload: dict | None = None,
        expected_status: int | None = None,
    ) -> httpx.Response:
        body = dict(payload or {})
        if capability is not None:
            body["capability"] = capability
        try:
            response = await self._client.request(
                method,
                path,
                json=body if body else None,
                headers={"Authorization": "Bearer " + self._shared_secret},
            )
        except httpx.HTTPError as exc:
            raise ShadeControlClientError("Shade controller is unavailable") from exc
        if expected_status is None:
            expected_status = (
                201 if method == "POST" and path == "sessions"
                else 200 if method == "POST"
                else 204
            )
        if response.status_code != expected_status:
            raise ShadeControlClientError(
                "Shade controller rejected the operation",
                status_code=response.status_code,
            )
        return response

    @staticmethod
    def _session(response: httpx.Response) -> ShadeControlSession:
        try:
            payload = response.json()
            capability = payload["capability"]
            expires_at = float(payload["expires_at"])
        except (ValueError, TypeError, KeyError) as exc:
            raise ShadeControlClientError("Shade controller returned an invalid response") from exc
        allowed_chars = (
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
        )
        if (
            not isinstance(capability, str)
            or not 32 <= len(capability) <= 256
            or not math.isfinite(expires_at)
            or expires_at <= 0
            or any(char not in allowed_chars for char in capability)
        ):
            raise ShadeControlClientError("Shade controller returned an invalid response")
        return ShadeControlSession(capability, expires_at)

    @staticmethod
    def _target(target_id: str) -> str:
        import re

        if not re.fullmatch(r"[0-9A-Fa-f-]{8,64}", target_id):
            raise ValueError("invalid Shade browser target")
        return target_id

    async def _browser_request(
        self,
        path: str,
        capability: str,
        *,
        payload: dict | None = None,
        image: bool = False,
    ):
        response = await self._request(
            "POST",
            path,
            capability=capability,
            payload=payload,
            expected_status=200,
        )
        if image:
            if response.headers.get("content-type", "").split(";", 1)[0].lower() != "image/jpeg":
                raise ShadeControlClientError("Shade controller returned an invalid screenshot")
            if len(response.content) > 4 * 1024 * 1024:
                raise ShadeControlClientError("Shade screenshot exceeds size limit")
            return response.content
        try:
            result = response.json()
        except ValueError as exc:
            raise ShadeControlClientError("Shade controller returned invalid browser data") from exc
        if not isinstance(result, dict):
            raise ShadeControlClientError("Shade controller returned invalid browser data")
        return result

    async def ping(self) -> bool:
        """Check the private controller readiness endpoint without sending secrets."""
        try:
            response = await self._client.get("health/ready")
        except httpx.HTTPError as exc:
            raise ShadeControlClientError("Shade controller is unavailable") from exc
        if response.status_code != 200:
            raise ShadeControlClientError(
                "Shade controller is not ready", status_code=response.status_code
            )
        return True

    async def create(self) -> ShadeControlSession:
        response = await self._request("POST", "sessions")
        return self._session(response)

    async def replace_identity(self, capability: str) -> ShadeControlSession:
        response = await self._request(
            "POST", "sessions/identity", capability=capability
        )
        return self._session(response)

    async def revoke(self, capability: str) -> None:
        await self._request("DELETE", "sessions", capability=capability)

    async def browser_tabs(self, capability: str) -> dict:
        return await self._browser_request("browser/tabs", capability)

    async def browser_create_tab(self, capability: str) -> dict:
        return await self._browser_request("browser/tabs/create", capability)

    async def browser_navigate(self, capability: str, target_id: str, url: str) -> dict:
        return await self._browser_request(
            "browser/navigate", capability,
            payload={"target_id": self._target(target_id), "url": url},
        )

    async def browser_screenshot(self, capability: str, target_id: str) -> bytes:
        return await self._browser_request(
            "browser/screenshot", capability,
            payload={"target_id": self._target(target_id)}, image=True,
        )

    async def browser_input(self, capability: str, target_id: str, action: dict) -> dict:
        return await self._browser_request(
            "browser/input", capability,
            payload={"target_id": self._target(target_id), "action": action},
        )

    async def browser_close_tab(self, capability: str, target_id: str) -> dict:
        return await self._browser_request(
            "browser/tabs/close", capability,
            payload={"target_id": self._target(target_id)},
        )
