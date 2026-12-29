import asyncio
import json
from datetime import date
from decimal import Decimal

import httpx
import pytest

from satory.ingestion.models import SourceFetchError
from satory.statistics import (
    WorldBankIndicatorsClient,
    _period_bounds,
    parse_world_bank_page,
)


def _record(
    *,
    country: str = "US",
    iso3: str = "USA",
    year: str = "2024",
    value: int | None = 100,
) -> dict:
    return {
        "indicator": {"id": "SP.POP.TOTL", "value": "Population, total"},
        "country": {"id": country, "value": "United States"},
        "countryiso3code": iso3,
        "date": year,
        "value": value,
        "unit": "",
        "obs_status": "",
        "decimal": 0,
        "footnote": None,
    }


def test_parse_world_bank_page_preserves_indicator_country_and_value() -> None:
    pagination, observations = parse_world_bank_page(
        [
            {
                "page": 1,
                "pages": 1,
                "per_page": "50",
                "total": 1,
                "lastupdated": "2026-12-01",
            },
            [_record()],
        ]
    )
    assert pagination == {"page": 1, "pages": 1, "per_page": 50, "total": 1}
    assert len(observations) == 1
    observation = observations[0]
    assert observation.country_code == "US"
    assert observation.country_iso3 == "USA"
    assert observation.indicator_code == "SP.POP.TOTL"
    assert observation.period_start == date(2024, 1, 1)
    assert observation.period_end == date(2024, 12, 31)
    assert observation.value == Decimal("100")


def test_period_bounds_supports_annual_quarterly_and_monthly_values() -> None:
    assert _period_bounds("2024") == (date(2024, 1, 1), date(2024, 12, 31))
    assert _period_bounds("2024Q2") == (date(2024, 4, 1), date(2024, 6, 30))
    assert _period_bounds("2024M02") == (date(2024, 2, 1), date(2024, 2, 29))


def test_parser_preserves_null_observations_and_forecast_status() -> None:
    record = _record(value=None)
    record["obs_status"] = "F"
    _, observations = parse_world_bank_page(
        [{"page": 1, "pages": 1, "per_page": 50, "total": 1}, [record]]
    )
    assert observations[0].value is None
    assert observations[0].observation_status == "F"


def test_world_bank_client_fetches_all_pages_and_keeps_raw_payloads() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        page = int(request.url.params["page"])
        record = _record(year=str(2023 + page), value=page * 10)
        body = [
            {
                "page": page,
                "pages": 2,
                "per_page": 1,
                "total": 2,
                "lastupdated": "2026-12-01",
            },
            [record],
        ]
        return httpx.Response(200, json=body, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WorldBankIndicatorsClient(
                client=client,
                pin_dns=False,
                per_page=1,
                max_pages=2,
            ).fetch_indicator(
                country="all",
                indicators="SP.POP.TOTL",
                date_range="2023:2024",
            )

    result = asyncio.run(run())
    assert len(requests) == 2
    assert requests[0].url.host == "api.worldbank.org"
    assert requests[0].url.params["format"] == "json"
    assert requests[0].url.params["date"] == "2023:2024"
    assert "api_key" not in requests[0].url.params
    assert len(result.observations) == 2
    assert result.observations[0].value == Decimal("10")
    assert result.observations[1].value == Decimal("20")
    assert len(result.raw_pages) == 2
    assert result.provider_metadata["lastupdated"] == "2026-12-01"


def test_world_bank_client_rejects_path_injection_and_invalid_date() -> None:
    async def run(country: str, date_range: str | None):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=[], request=request)
            )
        ) as client:
            return await WorldBankIndicatorsClient(
                client=client, pin_dns=False
            ).fetch_indicator(
                country=country,
                indicators="SP.POP.TOTL",
                date_range=date_range,
            )

    with pytest.raises(ValueError, match="country selector"):
        asyncio.run(run("../private", None))
    with pytest.raises(ValueError, match="date range"):
        asyncio.run(run("all", "2024:latest"))


def test_world_bank_client_rejects_oversized_extraction() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"page": 1, "pages": 2, "per_page": 1, "total": 2},
                [_record()],
            ],
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WorldBankIndicatorsClient(
                client=client,
                pin_dns=False,
                per_page=1,
                max_pages=2,
                max_total_response_bytes=1,
            ).fetch_indicator(country="all", indicators="SP.POP.TOTL")

    with pytest.raises(SourceFetchError, match="total byte limit"):
        asyncio.run(run())


def test_world_bank_client_retries_rate_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WorldBankIndicatorsClient(
                client=client, pin_dns=False
            ).fetch_indicator(country="all", indicators="SP.POP.TOTL")

    with pytest.raises(SourceFetchError) as exc:
        asyncio.run(run())
    assert exc.value.status_code == 429
    assert exc.value.retryable
