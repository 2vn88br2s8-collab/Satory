import asyncio
import hashlib
import ipaddress
import socket
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpcore
import httpx
import trafilatura
from httpcore._backends.anyio import AnyIOBackend

from satori.ingestion.content_policy import is_approved_content_url, normalize_content_hosts


@dataclass(frozen=True, slots=True)
class ContentFetchPolicy:
    allow_full_text_storage: bool
    allowed_content_hosts: tuple[str, ...]
    robots_policy: str
    max_bytes: int = 2_000_000
    max_redirects: int = 3
    timeout_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class ExtractedArticle:
    canonical_url: str
    text: str
    content_type: str
    sha256: str
    fetched_at: str
    raw_html: bytes


async def resolve_public_host(hostname: str, port: int) -> tuple[str, ...]:
    """Resolve once and reject any non-public answer; callers pin sockets to this set."""
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(
        hostname,
        port,
        type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )
    addresses = tuple(dict.fromkeys(record[4][0].split("%", 1)[0] for record in records))
    if not addresses:
        raise ValueError("Article host did not resolve to an address")
    for address in addresses:
        if not ipaddress.ip_address(address).is_global:
            raise ValueError("Article host resolves to a non-public IP address")
    return addresses


class _PinnedNetworkBackend:
    """Connect only to prevalidated IPs; TLS still receives the original URL hostname."""

    def __init__(self, addresses: tuple[str, ...]) -> None:
        self._addresses = addresses
        self._backend = AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        errors = []
        for address in self._addresses:
            try:
                return await self._backend.connect_tcp(
                    address, port, timeout=timeout,
                    local_address=local_address, socket_options=socket_options,
                )
            except OSError as exc:
                errors.append(exc)
        raise errors[-1]

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise OSError("Unix sockets are not permitted for article retrieval")

    async def sleep(self, seconds):
        await self._backend.sleep(seconds)


class _PinnedResponseStream(httpx.AsyncByteStream):
    def __init__(self, stream, pool: httpcore.AsyncConnectionPool) -> None:
        self._stream = stream
        self._pool = pool

    async def __aiter__(self):
        async for chunk in self._stream:
            yield chunk

    async def aclose(self) -> None:
        try:
            await self._stream.aclose()
        finally:
            await self._pool.aclose()


class _PinnedHTTPTransport(httpx.AsyncBaseTransport):
    """One-request transport with no second DNS lookup and no proxy support."""

    def __init__(
        self, addresses: tuple[str, ...], *, ssl_context: ssl.SSLContext | None = None
    ) -> None:
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl_context,
            network_backend=_PinnedNetworkBackend(addresses),
            max_connections=1,
            max_keepalive_connections=0,
            retries=0,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        try:
            response = await self._pool.handle_async_request(core_request)
        except BaseException:
            await self._pool.aclose()
            raise
        return httpx.Response(
            status_code=response.status,
            headers=response.headers,
            stream=_PinnedResponseStream(response.stream, self._pool),
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()


class PolicyAwareArticleFetcher:
    """Opt-in fetcher with exact-host, redirect, robots, size, and DNS-pinning checks."""

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        resolver=resolve_public_host,
        user_agent: str = "SatoryResearchBot/0.1",
    ) -> None:
        self._client = client
        self._resolver = resolver
        self._user_agent = user_agent

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _validate_destination(self, url: str, hosts: tuple[str, ...]) -> tuple[str, ...]:
        if not is_approved_content_url(url, hosts):
            raise ValueError("Article URL is outside the approved HTTPS host policy")
        parsed = urlsplit(url)
        addresses = await self._resolver(parsed.hostname or "", parsed.port or 443)
        if self._client is None and not addresses:
            raise ValueError("Article host did not resolve to an address")
        return addresses or ()

    async def _request_bounded(
        self,
        url: str,
        hosts: tuple[str, ...],
        max_bytes: int,
        timeout_seconds: float,
        *,
        allow_404: bool = False,
    ) -> tuple[httpx.Response, bytes]:
        addresses = await self._validate_destination(url, hosts)
        owned_client = self._client is None
        if owned_client:
            client = httpx.AsyncClient(
                transport=_PinnedHTTPTransport(addresses),
                follow_redirects=False,
                trust_env=False,
                timeout=httpx.Timeout(timeout_seconds),
                headers={"User-Agent": self._user_agent},
            )
        else:
            client = self._client
        try:
            async with client.stream(
                "GET", url, follow_redirects=False, timeout=timeout_seconds
            ) as response:
                if response.is_redirect:
                    return response, b""
                if response.status_code == 404 and allow_404:
                    return response, b""
                if response.status_code >= 400:
                    raise ValueError(f"Article request failed with HTTP {response.status_code}")
                content_length = response.headers.get("content-length")
                if content_length:
                    try:
                        if int(content_length) > max_bytes:
                            raise ValueError("Article response exceeds the configured size limit")
                    except ValueError as exc:
                        if str(exc).startswith("Article response"):
                            raise
                        raise ValueError("Invalid article Content-Length") from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ValueError("Article response exceeds the configured size limit")
                return response, bytes(body)
        finally:
            if owned_client:
                await client.aclose()

    async def _robots_allowed(
        self,
        url: str,
        hosts: tuple[str, ...],
        policy: ContentFetchPolicy,
    ) -> bool:
        parsed = urlsplit(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        response, body = await self._request_bounded(
            robots_url,
            hosts,
            min(policy.max_bytes, 256_000),
            policy.timeout_seconds,
            allow_404=True,
        )
        if response.is_redirect:
            return False
        if response.status_code == 404:
            return True
        if response.status_code != 200:
            return False
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(body.decode("utf-8", errors="replace").splitlines())
        return parser.can_fetch(self._user_agent, url)

    async def fetch(self, url: str, policy: ContentFetchPolicy) -> ExtractedArticle:
        if not policy.allow_full_text_storage:
            raise PermissionError("Full-text storage is not approved for this source")
        hosts = normalize_content_hosts(list(policy.allowed_content_hosts))
        if not hosts:
            raise PermissionError("No approved article hosts are configured")
        if policy.robots_policy != "allow":
            raise PermissionError("Article retrieval requires an explicit robots allow policy")
        if policy.max_bytes < 1 or policy.max_redirects < 0 or policy.timeout_seconds <= 0:
            raise ValueError("Invalid article fetch limits")

        current_url = url
        for redirect_count in range(policy.max_redirects + 1):
            await self._validate_destination(current_url, hosts)
            if not await self._robots_allowed(current_url, hosts, policy):
                raise PermissionError("robots.txt does not permit article retrieval")
            response, body = await self._request_bounded(
                current_url, hosts, policy.max_bytes, policy.timeout_seconds
            )
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("Redirect response is missing a Location header")
                if redirect_count >= policy.max_redirects:
                    raise ValueError("Article exceeded the redirect limit")
                current_url = urljoin(current_url, location)
                await self._validate_destination(current_url, hosts)
                continue

            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            if content_type not in {"text/html", "application/xhtml+xml"}:
                raise ValueError("Approved article URL did not return HTML")
            html = body.decode(response.encoding or "utf-8", errors="replace")
            extracted = trafilatura.extract(
                html,
                url=current_url,
                output_format="txt",
                include_comments=False,
                include_tables=False,
            )
            if not extracted or not extracted.strip():
                raise ValueError("No article text could be extracted")
            return ExtractedArticle(
                canonical_url=current_url,
                text=extracted.strip(),
                content_type=content_type,
                sha256=hashlib.sha256(body).hexdigest(),
                fetched_at=datetime.now(UTC).isoformat(),
                raw_html=body,
            )
        raise ValueError("Article exceeded the redirect limit")
