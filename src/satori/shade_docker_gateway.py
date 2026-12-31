"""Private Docker Engine fencing gateway for Satori Shade.

The gateway is intended to become the only holder of docker.sock. It validates
both controller and session leases in Redis and keeps operation registrations
alive until the complete upstream response body has been consumed.
"""
from __future__ import annotations

import asyncio
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis

_OPERATION_BEGIN = """
local controller = redis.call('GET', KEYS[1])
local session = redis.call('GET', KEYS[2])
if not controller or controller ~= ARGV[1] then return 0 end
if not session or session ~= ARGV[2] then return 0 end
local now = redis.call('TIME')
local now_ms = now[1] * 1000 + math.floor(now[2] / 1000)
local expires = now_ms + tonumber(ARGV[4])
redis.call('ZADD', KEYS[3], expires, ARGV[3])
redis.call('PEXPIRE', KEYS[3], tonumber(ARGV[4]) + 30000)
redis.call('ZADD', KEYS[4], expires, ARGV[3])
redis.call('PEXPIRE', KEYS[4], tonumber(ARGV[4]) + 30000)
return 1
"""
_OPERATION_END = """
redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('ZREM', KEYS[2], ARGV[1])
return 1
"""

_ID = re.compile(r"^[0-9a-f]{12,64}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,160}:[0-9]{1,20}$")
_ALLOWED_QUERY = {"all", "filters", "limit", "since", "until", "size", "force", "v",
                  "path", "name", "detach", "tty", "stdout", "stderr", "stdin",
                  "stream", "logs", "follow", "tail", "timestamps", "details"}

class GatewayConfigError(RuntimeError):
    pass


def _safe_engine_target(method: str, raw_path: str) -> str:
    """Allow only the Docker API subset used by Shade; reject traversal/upgrades."""
    if method not in {"GET", "POST", "PUT", "DELETE"}:
        raise HTTPException(405, "Docker method is not allowed")
    parsed = urlsplit(raw_path)
    if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith("/"):
        raise HTTPException(400, "Invalid Docker target")
    path = unquote(parsed.path)
    if "\x00" in path or "\\" in path or any(part in {".", ".."} for part in path.split("/")):
        raise HTTPException(400, "Invalid Docker target")
    if path.startswith("/v1.") or path.startswith("/_"):
        raise HTTPException(403, "Unversioned or caller-versioned Docker routes are blocked")
    if re.search(r"/(exec|attach)(/|$)", path):
        # Hijacked Docker streams need a dedicated bidirectional stream bridge.
        raise HTTPException(501, "Docker hijacked streams are not supported by this gateway")
    if path == "/networks/create":
        allowed = method == "POST"
    elif path == "/networks":
        allowed = method == "GET"
    elif re.fullmatch(\n        r"/networks/(?:[0-9a-f]{12,64}|satori-shade-(?:net|egress)-[0-9a-f]{24})", path\n    ):
        allowed = method in {"GET", "DELETE"}
    elif re.fullmatch(\n        r"/networks/(?:[0-9a-f]{12,64}|satori-shade-(?:net|egress)-[0-9a-f]{24})/connect", path\n    ):
        allowed = method == "POST"
    elif path == "/containers/create":
        allowed = method == "POST"
    elif path in {"/containers/json", "/networks"}:
        allowed = method == "GET"
    elif re.fullmatch(\n        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})/json", path\n    ):
        allowed = method == "GET"
    elif re.fullmatch(\n        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})/(start|stop|kill)",\n        path,\n    ):
        allowed = method == "POST"
    elif re.fullmatch(\n        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})/archive",\n        path,\n    ):
        allowed = method in {"GET", "PUT"}
    elif re.fullmatch(\n        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})", path\n    ):
        allowed = method in {"GET", "DELETE"}
    else:
        allowed = False
    if not allowed:
        raise HTTPException(403, "Docker route is outside the Shade allowlist")
    from urllib.parse import parse_qsl, urlencode
    pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=False)
    if any(key not in _ALLOWED_QUERY for key, _ in pairs):
        raise HTTPException(400, "Docker query parameter is not allowed")
    if len(pairs) > 16:
        raise HTTPException(400, "Too many Docker query parameters")
    return path + (("?" + urlencode(pairs, doseq=True)) if pairs else "")


def create_shade_docker_gateway_app(
    redis_url: str,
    *,
    namespace: str = "default",
    socket_path: str = "/var/run/docker.sock",
    api_version: str = "v1.45",
    max_request_bytes: int = 2 * 1024 * 1024,
    max_response_bytes: int = 16 * 1024 * 1024,
    max_operation_seconds: int = 120,
) -> FastAPI:
    """Create the isolated gateway. Never mount this app into the public API."""
    if not redis_url or not namespace or not re.fullmatch(r"[a-z0-9_-]{1,48}", namespace):
        raise GatewayConfigError("gateway Redis configuration is invalid")
    if not socket_path.startswith("/") or not re.fullmatch(r"v1\.\d+", api_version):
        raise GatewayConfigError("gateway Docker configuration is invalid")
    if not 1 <= max_operation_seconds <= 120:
        raise GatewayConfigError("gateway operation deadline is invalid")

    redis = Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2,
                           socket_timeout=2)
    client = httpx.AsyncClient(
        base_url="http://docker/",
        transport=httpx.AsyncHTTPTransport(uds=socket_path),
        timeout=httpx.Timeout(max_operation_seconds, connect=2.0),
        trust_env=False,
        follow_redirects=False,
    )
    key_root = f"satory:shadow:{namespace}:sessions:v1"
    controller_key = key_root + ":controller-lease"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            await client.aclose()
            await redis.aclose()

    app = FastAPI(title="Satori Shade Docker Fencing Gateway", docs_url=None,
                  redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.get("/health/live", include_in_schema=False)
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready() -> dict[str, str]:
        try:
            await redis.ping()
            response = await client.get("/_ping")
            if response.status_code != 200 or response.text.strip().upper() != "OK":
                raise RuntimeError("Docker ping failed")
        except Exception as exc:
            raise HTTPException(503, "gateway dependency unavailable") from exc
        return {"status": "ready"}

    @app.api_route("/v1/engine", methods=["GET", "POST", "PUT", "DELETE"])
    async def forward(
        request: Request,
        x_shade_controller_lease: str = Header(..., alias="X-Shade-Controller-Lease"),
        x_shade_session_lease: str = Header(..., alias="X-Shade-Session-Lease"),
        x_shade_session_digest: str = Header(..., alias="X-Shade-Session-Digest"),
    ):
        if (\n            not _TOKEN.fullmatch(x_shade_controller_lease)\n            or not _TOKEN.fullmatch(x_shade_session_lease)\n        ):
            raise HTTPException(403, "Invalid fencing lease")
        if not _DIGEST.fullmatch(x_shade_session_digest):
            raise HTTPException(403, "Invalid session identity")
        target_header = request.headers.get("x-shade-docker-target", "")\n        if len(target_header) > 2048:\n            raise HTTPException(400, "Docker target is too long")\n        target = _safe_engine_target(request.method, target_header)
        body = await request.body()
        if len(body) > max_request_bytes:
            raise HTTPException(413, "Docker request body too large")
        if (\n            request.headers.get("upgrade")\n            or request.headers.get("connection", "").lower() == "upgrade"\n        ):
            raise HTTPException(501, "Docker protocol upgrades are not supported")
        session_key = f"{key_root}:session:{x_shade_session_digest}"
        operation_id = secrets.token_urlsafe(24)
        active_ms = (max_operation_seconds + 5) * 1000
        try:
            admitted = await redis.eval(
                _OPERATION_BEGIN, 4, controller_key, session_key,
                controller_key + ":docker-active", session_key + ":docker-active",
                x_shade_controller_lease, x_shade_session_lease, operation_id, active_ms,
            )
        except Exception as exc:
            raise HTTPException(503, "Fencing authority unavailable") from exc
        if not admitted:
            raise HTTPException(409, "Fencing lease is stale")

        upstream_headers = {}
        content_type = request.headers.get("content-type")
        if content_type:
            upstream_headers["content-type"] = content_type
        query_target = f"/{api_version}/{target.lstrip('/')}"
        try:
            upstream_request = client.build_request(
                request.method, query_target, content=body or None, headers=upstream_headers
            )
            upstream = await asyncio.wait_for(
                client.send(upstream_request, stream=True), timeout=max_operation_seconds
            )
            if 300 <= upstream.status_code < 400:
                await upstream.aclose()
                raise HTTPException(502, "Docker redirect rejected")
            content_length = upstream.headers.get("content-length")
            if content_length and int(content_length) > max_response_bytes:
                await upstream.aclose()
                raise HTTPException(502, "Docker response too large")
        except HTTPException:
            try:
                await redis.eval(_OPERATION_END, 2, controller_key + ":docker-active",
                                 session_key + ":docker-active", operation_id)
            finally:
                raise
        except Exception as exc:
            await redis.eval(_OPERATION_END, 2, controller_key + ":docker-active",
                             session_key + ":docker-active", operation_id)
            raise HTTPException(502, "Docker Engine request failed") from exc

        async def stream() -> AsyncIterator[bytes]:
            total = 0
            deadline = time.monotonic() + max_operation_seconds
            try:
                async for chunk in upstream.aiter_bytes():
                    if time.monotonic() > deadline:
                        raise RuntimeError("Docker response deadline exceeded")
                    total += len(chunk)
                    if total > max_response_bytes:
                        raise RuntimeError("Docker response exceeded configured limit")
                    yield chunk
            finally:
                await upstream.aclose()
                await redis.eval(_OPERATION_END, 2, controller_key + ":docker-active",
                                 session_key + ":docker-active", operation_id)

        response_headers = {}
        for name in ("content-type", "docker-experimental", "api-version"):
            if name in upstream.headers:
                response_headers[name] = upstream.headers[name]
        return StreamingResponse(stream(), status_code=upstream.status_code,
                                 headers=response_headers)

    return app


def main() -> None:
    import os
    import uvicorn
    app = create_shade_docker_gateway_app(
        os.environ["SATORI_SHADE_REDIS_URL"],
        namespace=os.getenv("SATORI_SHADE_NAMESPACE", "default"),
        socket_path=os.getenv("SATORI_SHADE_DOCKER_SOCKET", "/var/run/docker.sock"),
        api_version=os.getenv("SATORI_SHADE_DOCKER_API_VERSION", "v1.45"),
        max_operation_seconds=int(os.getenv("SATORI_SHADE_DOCKER_MAX_OPERATION_SECONDS", "120")),
    )
    uvicorn.run(app, host=os.getenv("SATORI_SHADE_GATEWAY_HOST", "0.0.0.0"),
                port=int(os.getenv("SATORI_SHADE_GATEWAY_PORT", "8765")),
                proxy_headers=False, server_header=False, date_header=False)


if __name__ == "__main__":
    main()
