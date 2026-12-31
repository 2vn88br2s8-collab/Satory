"""Private Docker-exec transport to a session-local Shade browser agent.

The browser agent remains bound to container loopback. The controller uses the
Docker Engine API to execute a fixed HTTP relay inside the matching browser
container; no browser port is published or attached to the Tor egress network.
"""
from __future__ import annotations

import base64
import io
import json
import re
import tarfile
import uuid
from typing import Any
from urllib.parse import quote

import httpx

from satori.shade_docker_gateway import ShadeDockerGatewayClient


class ShadeBrowserTransportError(RuntimeError):
    """The isolated browser agent could not complete a bounded operation."""


def _decode_jpeg_screenshot(encoded: object) -> bytes:
    if not isinstance(encoded, str) or len(encoded) > 5_600_000:
        raise ShadeBrowserTransportError("browser screenshot is invalid")
    try:
        image = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ShadeBrowserTransportError("browser screenshot is invalid") from exc
    if len(image) > 4 * 1024 * 1024:
        raise ShadeBrowserTransportError("browser screenshot exceeds size limit")
    if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
        raise ShadeBrowserTransportError("browser screenshot is not a valid JPEG")
    return image


_RELAY = r"""
import base64,json,os,sys,urllib.error,urllib.request
method,path,request_name=sys.argv[1],sys.argv[2],sys.argv[3]
token=open('/run/shade/control.token',encoding='ascii').read().strip()
request_file='/run/shade/'+request_name
try:
 data=open(request_file,'rb').read() if request_name != '-' else None
finally:
 if request_name != '-':
  try: os.unlink(request_file)
  except OSError: pass
request=urllib.request.Request('http://127.0.0.1:8765'+path,data=data,method=method,
 headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
try:
 with urllib.request.urlopen(request,timeout=12) as response:
  body=response.read(5_500_001)
  if len(body)>5_500_000: raise RuntimeError('response too large')
  if response.headers.get_content_type()=='image/jpeg':
   print(json.dumps({'image':base64.b64encode(body).decode('ascii')}))
  else:
   sys.stdout.write(body.decode('utf-8'))
except urllib.error.HTTPError as error:
 print(json.dumps({'error':error.code}))
 sys.exit(20)
"""


class ShadeDockerBrowserTransport:
    """Relay a small allowlisted browser API through Docker exec, never TCP."""

    def __init__(
        self,
        socket_path: str = "/var/run/docker.sock",
        *,
        api_version: str = "v1.45",
        timeout_seconds: float = 18.0,
        max_output_bytes: int = 6_000_000,
        gateway_url: str | None = None,
        gateway_secret: str | None = None,
        gateway_ca_file: str | None = None,
        gateway_client_cert_file: str | None = None,
        gateway_client_key_file: str | None = None,
    ) -> None:
        if not socket_path.startswith("/") or not api_version.startswith("v1."):
            raise ValueError("invalid Docker transport configuration")
        if bool(gateway_url) != bool(gateway_secret):
            raise ValueError("Shade Docker gateway URL and secret must be configured together")
        if not 5 <= timeout_seconds <= 30 or not 1024 <= max_output_bytes <= 8_000_000:
            raise ValueError("browser transport limits are invalid")
        self._api_version = api_version
        self._max_output = max_output_bytes
        self._gateway = (
            ShadeDockerGatewayClient(
                gateway_url, gateway_secret, api_version=api_version,
                timeout_seconds=timeout_seconds,
                verify=gateway_ca_file or True,
                client_cert=(
                    (gateway_client_cert_file, gateway_client_key_file)
                    if gateway_client_cert_file and gateway_client_key_file else None
                ),
            )
            if gateway_url and gateway_secret else None
        )
        self._client = (
            None if self._gateway is not None else httpx.AsyncClient(
                base_url="http://docker/",
                transport=httpx.AsyncHTTPTransport(uds=socket_path),
                timeout=httpx.Timeout(timeout_seconds, connect=2.0),
                trust_env=False,
            )
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        if self._gateway is not None:
            await self._gateway.aclose()

    async def _request(self, method: str, path: str, *, expected: set[int],
                       json_body: dict[str, Any] | None = None) -> httpx.Response:
        if self._client is None:
            raise ShadeBrowserTransportError("Docker socket transport is disabled")
        try:
            async with self._client.stream(
                method, f"/{self._api_version}/{path.lstrip('/')}", json=json_body
            ) as streamed:
                if streamed.status_code not in expected:
                    raise ShadeBrowserTransportError(
                        "browser control transport rejected operation"
                    )
                # Enforce the cap while reading from Docker, before HTTPX can
                # buffer an attacker-sized exec stream in memory.
                body = bytearray()
                async for chunk in streamed.aiter_bytes():
                    if len(body) + len(chunk) > self._max_output + 65_536:
                        raise ShadeBrowserTransportError(
                            "browser control response exceeds size limit"
                        )
                    body.extend(chunk)
                return httpx.Response(
                    streamed.status_code,
                    headers=streamed.headers,
                    content=bytes(body),
                    request=streamed.request,
                )
        except httpx.HTTPError as exc:
            raise ShadeBrowserTransportError("browser control transport unavailable") from exc

    @staticmethod
    def _demux(data: bytes, limit: int) -> bytes:
        """Decode Docker's non-TTY stdout/stderr frames with strict bounds."""
        output = bytearray()
        offset = 0
        frames = 0
        if len(data) > limit + 65_536:
            raise ShadeBrowserTransportError("Docker exec stream exceeds size limit")
        while offset < len(data):
            if len(data) - offset < 8:
                raise ShadeBrowserTransportError("truncated Docker exec stream")
            stream_type = data[offset]
            if data[offset + 1:offset + 4] != b"\x00\x00\x00":
                raise ShadeBrowserTransportError("invalid Docker exec stream header")
            size = int.from_bytes(data[offset + 4:offset + 8], "big")
            offset += 8
            frames += 1
            if (
                frames > 4096
                or stream_type not in {1, 2}
                or size > limit
                or offset + size > len(data)
            ):
                raise ShadeBrowserTransportError("invalid Docker exec stream frame")
            if stream_type == 1:
                output.extend(data[offset:offset + size])
                if len(output) > limit:
                    raise ShadeBrowserTransportError("browser response exceeds size limit")
            offset += size
        return bytes(output)

    async def _cleanup_staged_request(self, container_id: str, request_name: str) -> None:
        """Best-effort removal when the in-container relay never reaches its unlink."""
        if self._client is None:
            return
        try:
            await self._client.request(
                "DELETE",
                (
                    f"/{self._api_version}/containers/{quote(container_id, safe='')}"
                    f"/archive?path={quote('/run/shade/' + request_name, safe='')}"
                ),
            )
        except httpx.HTTPError:
            # Container teardown or daemon disconnect makes the tmpfs disappear too.
            return

    async def _call(self, container_id: str, method: str, path: str,
                    payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._gateway is not None:
            try:
                return await self._gateway.browser_relay(
                    container_id, method, path, payload
                )
            except Exception as exc:
                raise ShadeBrowserTransportError(
                    "browser control gateway operation failed"
                ) from exc
        if not re.fullmatch(r"(?:[0-9a-f]{12,64}|satori-shade-browser-[0-9a-f]{24})", container_id):
            raise ValueError("invalid browser container identity")
        if method not in {"GET", "POST", "DELETE"}:
            raise ValueError("unsupported browser operation")
        if not re.fullmatch(
            r"/internal/v1/browser/(?:tabs|tabs/[0-9A-Fa-f-]{8,64}"
            r"(?:/navigate|/screenshot|/input)?)", path
        ):
            raise ValueError("browser endpoint is not allowlisted")
        body = b"" if payload is None else json.dumps(
            payload, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        if len(body) > 8192:
            raise ValueError("browser request exceeds size limit")
        request_name = "-"
        if payload is not None:
            request_name = "request-" + uuid.uuid4().hex + ".json"
            archive = io.BytesIO()
            info = tarfile.TarInfo(request_name)
            info.size = len(body)
            info.mode = 0o600
            info.uid = 10001
            info.gid = 10001
            with tarfile.open(fileobj=archive, mode="w") as bundle:
                bundle.addfile(info, io.BytesIO(body))
            try:
                response = await self._client.request(
                    "PUT",
                    (
                        f"/{self._api_version}/containers/"
                        f"{quote(container_id, safe='')}/archive?path=%2Frun%2Fshade"
                    ),
                    content=archive.getvalue(),
                    headers={"Content-Type": "application/x-tar"},
                )
            except httpx.HTTPError as exc:
                raise ShadeBrowserTransportError("browser request staging failed") from exc
            if response.status_code != 200:
                raise ShadeBrowserTransportError("browser request staging failed")
        try:
            created = await self._request(
                "POST",
                f"containers/{quote(container_id, safe='')}/exec",
                expected={201},
                json_body={
                    "AttachStdout": True, "AttachStderr": True, "Tty": False,
                    "Cmd": ["python", "-c", _RELAY, method, path, request_name],
                    "User": "10001:10001",
                },
            )
            try:
                created_body = created.json()
            except (ValueError, AttributeError) as exc:
                raise ShadeBrowserTransportError("Docker exec identity is invalid") from exc
            if not isinstance(created_body, dict):
                raise ShadeBrowserTransportError("Docker exec identity is invalid")
            exec_id = created_body.get("Id")
            if not isinstance(exec_id, str) or not re.fullmatch(r"[0-9a-f]{12,64}", exec_id):
                raise ShadeBrowserTransportError("Docker exec identity is invalid")
            started = await self._request(
                "POST", f"exec/{quote(exec_id, safe='')}/start",
                expected={200}, json_body={"Detach": False, "Tty": False},
            )
            output = self._demux(started.content, self._max_output)
            inspected = await self._request(
                "GET", f"exec/{quote(exec_id, safe='')}/json", expected={200}
            )
            try:
                state = inspected.json()
            except ValueError as exc:
                raise ShadeBrowserTransportError("Docker exec status is invalid") from exc
            if not isinstance(state, dict):
                raise ShadeBrowserTransportError("Docker exec status is invalid")
            if state.get("Running") or state.get("ExitCode") != 0:
                raise ShadeBrowserTransportError("browser agent operation failed")
            try:
                result = json.loads(output)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ShadeBrowserTransportError("browser agent returned invalid data") from exc
            if not isinstance(result, dict) or "error" in result:
                raise ShadeBrowserTransportError("browser agent rejected operation")
            return result
        finally:
            if request_name != "-":
                # The relay normally unlinks the file. Remove it from the controller
                # side too when exec creation/start fails before the relay can run.
                await self._cleanup_staged_request(container_id, request_name)

    async def list_tabs(self, container_id: str) -> dict[str, Any]:
        return await self._call(container_id, "GET", "/internal/v1/browser/tabs")

    async def create_tab(self, container_id: str) -> dict[str, Any]:
        return await self._call(container_id, "POST", "/internal/v1/browser/tabs", {})

    async def navigate(self, container_id: str, target_id: str, url: str) -> dict[str, Any]:
        return await self._call(
            container_id, "POST", f"/internal/v1/browser/tabs/{target_id}/navigate",
            {"url": url},
        )

    async def screenshot(self, container_id: str, target_id: str) -> bytes:
        result = await self._call(
            container_id, "GET", f"/internal/v1/browser/tabs/{target_id}/screenshot"
        )
        return _decode_jpeg_screenshot(result.get("image"))

    async def send_input(self, container_id: str, target_id: str,
                         action: dict[str, Any]) -> dict[str, Any]:
        return await self._call(
            container_id, "POST", f"/internal/v1/browser/tabs/{target_id}/input", action
        )

    async def close_tab(self, container_id: str, target_id: str) -> dict[str, Any]:
        return await self._call(
            container_id, "DELETE", f"/internal/v1/browser/tabs/{target_id}"
        )
