import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest

from satory.fred import (
    FREDClient,
    FREDObservation,
    FREDReleaseResult,
    FREDSeries,
    parse_fred_release_page,
)
from satory.fred_service import _to_statistics_result
from satory.ingestion.models import SourceFetchError

PAGE_ONE = {
    "has_more": "true",
    "next_cursor": "UNRATE,2024-01-01",
    "release": {
        "release_id": 52,
        "name": "Employment Situation",
        "url": "https://fred.stlouisfed.org/release?rid=52",
        "sources": [{"name": "BLS", "url": "https://www.bls.gov/"}],
    },
    "series": [
        {
            "series_id": "UNRATE",
            "title": "Unemployment Rate",
            "frequency": "Monthly",
            "units": "Percent",
            "seasonal_adjustment": "Seasonally Adjusted",
            "last_updated": "2026-12-01T12:00:00Z",
            "copyright_id": "public domain: citation requested",
            "notes": "Synthetic fixture",
            "observations": [{"date": "2024-01-01", "value": "3.7"}],
        }
    ],
}
PAGE_TWO = {
    "has_more": "false",
    "release": PAGE_ONE["release"],
    "series": [
        {
            **PAGE_ONE["series"][0],
            "observations": [{"date": "2024-02-01", "value": "."}],
        }
    ],
}


def test_parse_fred_release_page_preserves_series_and_missing_values() -> None:
    import json

    metadata, series = parse_fred_release_page(json.dumps(PAGE_ONE).encode())
    assert metadata["release_id"] == 52
    assert metadata["release_name"] == "Employment Situation"
    assert metadata["sources"][0]["name"] == "BLS"
    assert len(series) == 1
    assert series[0].series_id == "UNRATE"
    assert series[0].observations[0].value == Decimal("3.7")


def test_fred_client_uses_bearer_header_and_cursor_pagination() -> None:
    token = "a" * 32
    requests: list[dict[str, object]] = []
    responses = [PAGE_ONE, PAGE_TWO]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(
            {
                "url": str(request.url),
                "authorization": request.headers.get("authorization"),
                "params": dict(request.url.params),
            }
        )
        return httpx.Response(200, json=responses[len(requests) - 1], request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await FREDClient(
                token,
                client=client,
                pin_dns=False,
            ).fetch_release(52)

    result = asyncio.run(run())
    assert len(requests) == 2
    assert requests[0]["authorization"] == f"Bearer {token}"
    assert "api_key" not in requests[0]["url"]
    assert token not in requests[0]["url"]
    assert "next_cursor" not in requests[0]["params"]
    assert requests[1]["params"]["next_cursor"] == "UNRATE,2024-01-01"
    assert result.release_name == "Employment Situation"
    assert len(result.series) == 1
    assert [item.value for item in result.series[0].observations] == [
        Decimal("3.7"),
        None,
    ]
    assert len(result.raw_pages) == 2


def test_fred_client_rejects_missing_token_and_repeated_cursor() -> None:
    async def run_without_token():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=PAGE_ONE, request=request)
            )
        ) as client:
            return await FREDClient(
                None, client=client, pin_dns=False
            ).fetch_release(52)

    with pytest.raises(ValueError, match="SATORY_FRED_API_TOKEN"):
        asyncio.run(run_without_token())

    response = {
        **PAGE_ONE,
        "next_cursor": "same-cursor",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=response, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await FREDClient(
                "b" * 32,
                client=client,
                pin_dns=False,
            ).fetch_release(52)

    with pytest.raises(SourceFetchError, match="cursor repeated"):
        asyncio.run(run())


def test_fred_client_caps_page_bytes_and_rejects_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 20, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await FREDClient(
                "c" * 32,
                client=client,
                pin_dns=False,
                max_page_bytes=10,
            ).fetch_release(52)

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example"}, request=request)

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await FREDClient(
                "d" * 32,
                client=client,
                pin_dns=False,
            ).fetch_release(52)

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())


def test_fred_release_normalizes_to_canonical_statistics_dimensions() -> None:
    release = FREDReleaseResult(
        release_id=18,
        release_name="Employment Situation",
        release_url="https://fred.stlouisfed.org/release?rid=18",
        sources=({"name": "BLS", "url": "https://www.bls.gov/"},),
        series=(
            FREDSeries(
                series_id="UNRATE",
                title="Unemployment Rate",
                frequency="Monthly",
                units="Percent",
                seasonal_adjustment="Seasonally Adjusted",
                last_updated="2026-12-01T12:00:00Z",
                copyright_id="public domain: citation requested",
                notes="Source note",
                observations=(
                    FREDObservation(date(2024, 1, 1), Decimal("3.7")),
                    FREDObservation(date(2024, 2, 1), None),
                ),
            ),
        ),
        raw_pages=(b'{"page":1}', b'{"page":2}'),
        fetched_at=datetime(2026, 12, 29, tzinfo=UTC),
    )
    normalized = _to_statistics_result(release)
    assert normalized.provider_metadata["provider"] == "FRED"
    assert normalized.provider_metadata["release_name"] == "Employment Situation"
    assert len(normalized.observations) == 2
    january = normalized.observations[0]
    assert january.period_end == date(2024, 1, 31)
    assert january.value == Decimal("3.7")
    assert january.unit == "Percent"
    assert {item.code for item in january.dimensions} >= {
        "RELEASE_ID", "SERIES_ID", "FREQUENCY", "UNIT", "TIME_PERIOD"
    }
    february = normalized.observations[1]
    assert february.value is None
    assert february.status == "m"
    assert normalized.raw_payload == b'{"page":1}\n{"page":2}'
