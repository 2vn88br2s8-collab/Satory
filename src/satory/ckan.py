"""Bounded CKAN Action API catalog discovery for reviewed public portals."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import SourceFetchError

CKAN_ALLOWED_HOSTS = frozenset(
    {
        "data.gov.uk",
        "open.canada.ca",
        "catalogue.data.govt.nz",
        "data.gov.au",
        "catalog.data.gov",
    }
)
MAX_PAGE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_ROWS = 100
MAX_PAGES = 5


@dataclass(frozen=True, slots=True)
class CKANPage:
    start: int
    packages: tuple[dict[str, object], ...]
    raw_payload: bytes


@dataclass(frozen=True, slots=True)
class CKANCatalogResult:
    query: str
    total_count: int
    pages: tuple[CKANPage, ...]
    has_more: bool
    fetched_at: datetime

    @property
    def packages(self) -> tuple[dict[str, object], ...]:
        return tuple(
            package
            for page in self.pages
            for package in page.packages
        )


class CKANCatalogClient:
    """Read-only CKAN package_search client for explicitly allowed public portals."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_page_bytes: int = MAX_PAGE_BYTES,
        max_total_bytes: int = MAX_TOTAL_BYTES,
        max_rows: int = MAX_ROWS,
        max_pages: int = MAX_PAGES,
    ) -> None:
        if min(max_page_bytes, max_total_bytes, max_rows, max_pages) < 1:
            raise ValueError("CKAN safety limits must be positive")
        if max_rows > MAX_ROWS or max_pages > MAX_PAGES:
            raise ValueError("CKAN row/page limits exceed the adapter safety maximum")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_page_bytes = max_page_bytes
        self._max_total_bytes = max_total_bytes
        self._max_rows = max_rows
        self._max_pages = max_pages

    @staticmethod
    def _validate_endpoint(endpoint_url: str) -> tuple[str, str]:
        parsed = urlsplit(endpoint_url)
        host = (parsed.hostname or "").lower()
        if (
            parsed.scheme != "https"
            or host not in CKAN_ALLOWED_HOSTS
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or not parsed.path.rstrip("/").endswith(
                ("/api/3/action/package_search", "/api/action/package_search")
            )
        ):
            raise ValueError("CKAN endpoint is not an approved HTTPS catalog API")
        return host, endpoint_url.rstrip("/")

    async def search(
        self,
        endpoint_url: str,
        *,
        query: str,
        rows: int = 50,
        max_pages: int | None = None,
    ) -> CKANCatalogResult:
        if not isinstance(query, str) or not query.strip() or len(query) > 512:
            raise ValueError("CKAN search query must be a non-empty string")
        if not 1 <= rows <= self._max_rows:
            raise ValueError("CKAN rows must be within the configured limit")
        page_limit = self._max_pages if max_pages is None else max_pages
        if not 1 <= page_limit <= self._max_pages:
            raise ValueError("CKAN page limit exceeds the configured maximum")
        host, url = self._validate_endpoint(endpoint_url)

        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(host, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "CKAN catalog host failed public DNS validation",
                        retryable=False,
                    ) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(45.0, connect=5.0),
                )
                owns_request_client = True
            if request_client is None:
                request_client = httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(45.0, connect=5.0),
                )
                owns_request_client = True

            pages: list[CKANPage] = []
            seen_ids: set[str] = set()
            total_bytes = 0
            total_count = 0
            last_start = 0
            last_page_count = 0
            for page_number in range(page_limit):
                start = page_number * rows
                async with request_client.stream(
                    "GET",
                    url,
                    params={
                        "q": query,
                        "rows": rows,
                        "start": start,
                        "sort": "metadata_modified desc",
                    },
                    headers={
                        "Accept": "application/json",
                        "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                    },
                    follow_redirects=False,
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise SourceFetchError(
                            "CKAN catalog redirects are disabled",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    try:
                        response.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        raise SourceFetchError(
                            f"CKAN catalog returned HTTP {response.status_code}",
                            status_code=response.status_code,
                            retryable=response.status_code in {408, 425, 429}
                            or response.status_code >= 500,
                        ) from exc
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > self._max_page_bytes:
                            raise SourceFetchError(
                                "CKAN catalog page exceeds the configured byte limit",
                                status_code=response.status_code,
                                retryable=False,
                            )
                        body.extend(chunk)
                total_bytes += len(body)
                if total_bytes > self._max_total_bytes:
                    raise SourceFetchError(
                        "CKAN catalog search exceeds the configured total byte limit",
                        retryable=False,
                    )
                try:
                    payload = json.loads(body)
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise SourceFetchError("CKAN catalog response is not valid JSON") from exc
                if not isinstance(payload, dict) or payload.get("success") is not True:
                    raise SourceFetchError("CKAN catalog search returned an unsuccessful response")
                result = payload.get("result")
                if not isinstance(result, dict):
                    raise SourceFetchError("CKAN catalog response has no result object")
                count = result.get("count")
                package_list = result.get("results")
                if not isinstance(count, int) or count < 0 or not isinstance(package_list, list):
                    raise SourceFetchError("CKAN catalog result has invalid count or results")
                total_count = count
                last_start = start
                last_page_count = len(package_list)
                packages: list[dict[str, object]] = []
                for package in package_list:
                    if not isinstance(package, dict):
                        raise SourceFetchError("CKAN package metadata must be an object")
                    package_id = package.get("id")
                    package_name = package.get("name")
                    if not isinstance(package_id, str) or not package_id:
                        raise SourceFetchError("CKAN package has no stable identifier")
                    if not isinstance(package_name, str) or not package_name:
                        raise SourceFetchError("CKAN package has no stable name")
                    if package_id in seen_ids:
                        continue
                    seen_ids.add(package_id)
                    packages.append(package)
                pages.append(
                    CKANPage(
                        start=start,
                        packages=tuple(packages),
                        raw_payload=bytes(body),
                    )
                )
                if start + len(package_list) >= total_count or not package_list:
                    break
            has_more = bool(pages and last_start + last_page_count < total_count)
            return CKANCatalogResult(
                query=query,
                total_count=total_count,
                pages=tuple(pages),
                has_more=has_more,
                fetched_at=datetime.now(UTC),
            )
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("CKAN catalog request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()
