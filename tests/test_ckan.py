import asyncio
import json

import httpx
import pytest

from satory.ckan import CKANCatalogClient
from satory.ingestion.models import SourceFetchError


def _package(package_id: str, name: str) -> dict[str, object]:
    return {
        "id": package_id,
        "name": name,
        "title": name.replace("-", " ").title(),
        "notes": f"Metadata for {name}",
        "license_id": "ogl",
        "license_title": "Open Government Licence",
        "metadata_created": "2026-01-01T00:00:00Z",
        "metadata_modified": "2026-12-01T00:00:00Z",
        "organization": {"name": "statistics-office", "title": "National Statistics Office"},
        "resources": [
            {
                "id": f"{package_id}-resource",
                "format": "CSV",
                "url": f"https://data.gov.uk/resources/{package_id}.csv",
            }
        ],
        "tags": [{"name": "statistics"}],
        "groups": [],
    }


def test_ckan_client_paginates_and_preserves_package_metadata() -> None:
    requests: list[dict[str, object]] = []
    responses = [
        {
            "success": True,
            "result": {"count": 2, "results": [_package("id-1", "population")]},
        },
        {
            "success": True,
            "result": {"count": 2, "results": [_package("id-2", "gdp")]},
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(
            {
                "url": str(request.url),
                "params": dict(request.url.params),
                "headers": dict(request.headers),
            }
        )
        return httpx.Response(
            200,
            content=json.dumps(responses[len(requests) - 1]).encode(),
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await CKANCatalogClient(
                client=client,
                pin_dns=False,
            ).search(
                "https://data.gov.uk/api/3/action/package_search",
                query="statistics",
                rows=1,
                max_pages=2,
            )

    result = asyncio.run(run())
    assert len(requests) == 2
    assert requests[0]["params"]["start"] == "0"
    assert requests[1]["params"]["start"] == "1"
    assert requests[0]["params"]["q"] == "statistics"
    assert "x-api-key" not in requests[0]["headers"]
    assert result.total_count == 2
    assert len(result.packages) == 2
    assert result.packages[0]["license_title"] == "Open Government Licence"
    assert result.packages[0]["resources"][0]["format"] == "CSV"
    assert not result.has_more


def test_ckan_client_accepts_canada_portal_path() -> None:
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        return httpx.Response(
            200,
            json={"success": True, "result": {"count": 0, "results": []}},
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await CKANCatalogClient(
                client=client,
                pin_dns=False,
            ).search(
                "https://open.canada.ca/data/en/api/3/action/package_search",
                query="census",
            )

    result = asyncio.run(run())
    assert "open.canada.ca/data/en/api/3/action/package_search" in observed["url"]
    assert result.packages == ()


def test_ckan_client_marks_truncated_catalog_search() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {"count": 3, "results": [_package("id-1", "population")]},
            },
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await CKANCatalogClient(
                client=client,
                pin_dns=False,
                max_pages=1,
            ).search(
                "https://data.gov.uk/api/3/action/package_search",
                query="statistics",
                rows=1,
            )

    result = asyncio.run(run())
    assert result.has_more
    assert len(result.packages) == 1


def test_ckan_client_rejects_unapproved_hosts_and_unsuccessful_results() -> None:
    async def run_bad_host():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={}, request=request)
            )
        ) as client:
            return await CKANCatalogClient(
                client=client, pin_dns=False
            ).search("https://evil.example/api/3/action/package_search", query="stats")

    with pytest.raises(ValueError, match="approved HTTPS"):
        asyncio.run(run_bad_host())

    async def run_unsuccessful():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, json={"success": False, "error": {}}, request=request
                )
            )
        ) as client:
            return await CKANCatalogClient(
                client=client, pin_dns=False
            ).search(
                "https://data.gov.uk/api/3/action/package_search",
                query="stats",
            )

    with pytest.raises(SourceFetchError, match="unsuccessful"):
        asyncio.run(run_unsuccessful())


def test_ckan_client_caps_responses_and_rejects_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 20, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await CKANCatalogClient(
                client=client,
                pin_dns=False,
                max_page_bytes=10,
            ).search(
                "https://data.gov.uk/api/3/action/package_search",
                query="stats",
            )

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example"}, request=request)

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await CKANCatalogClient(
                client=client, pin_dns=False
            ).search(
                "https://data.gov.uk/api/3/action/package_search",
                query="stats",
            )

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://data.gov.uk/api/3/action/package_search",
        "https://open.canada.ca/data/en/api/3/action/package_search",
        "https://catalogue.data.govt.nz/api/3/action/package_search",
        "https://data.gov.au/data/api/3/action/package_search",
        "https://catalog.data.gov/api/3/action/package_search",
    ],
)
def test_ckan_client_accepts_curated_national_catalog_hosts(endpoint: str) -> None:
    host, normalized = CKANCatalogClient._validate_endpoint(endpoint)
    assert host in {
        "data.gov.uk",
        "open.canada.ca",
        "catalogue.data.govt.nz",
        "data.gov.au",
        "catalog.data.gov",
    }
    assert normalized == endpoint


def test_ckan_client_rejects_credentials_query_and_unapproved_path() -> None:
    for endpoint in (
        "https://user:password@data.gov.uk/api/3/action/package_search",
        "https://data.gov.uk/api/3/action/package_search?redirect=https://evil.example",
        "https://data.gov.uk/api/3/action/package_create",
    ):
        with pytest.raises(ValueError, match="approved HTTPS"):
            CKANCatalogClient._validate_endpoint(endpoint)
