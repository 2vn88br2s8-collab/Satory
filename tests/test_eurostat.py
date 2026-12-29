import asyncio
from datetime import date
from decimal import Decimal

import httpx
import pytest

from satory.eurostat import (
    EurostatStatisticsClient,
    parse_eurostat_jsonstat,
)
from satory.ingestion.models import SourceFetchError

JSONSTAT = {
    "version": "2.0",
    "class": "dataset",
    "label": "GDP by country and time",
    "source": "ESTAT",
    "updated": "2026-12-29T11:00:00+0100",
    "id": ["freq", "unit", "geo", "time"],
    "size": [1, 1, 2, 2],
    "dimension": {
        "freq": {
            "label": "Frequency",
            "category": {"index": {"A": 0}, "label": {"A": "Annual"}},
        },
        "unit": {
            "label": "Unit",
            "category": {"index": {"MIO_EUR": 0}, "label": {"MIO_EUR": "Million euro"}},
        },
        "geo": {
            "label": "Geopolitical entity",
            "category": {
                "index": {"DE": 0, "FR": 1},
                "label": {"DE": "Germany", "FR": "France"},
            },
        },
        "time": {
            "label": "Time",
            "category": {
                "index": {"2023": 0, "2024": 1},
                "label": {"2023": "2023", "2024": "2024"},
            },
        },
    },
    "value": [100.5, 110.5, 200.5, 210.5],
    "status": ["", "p", "", ""],
}


def test_parse_dense_jsonstat_expands_all_dimensions() -> None:
    metadata, observations = parse_eurostat_jsonstat(
        JSONSTAT,
        dataset_code="nama_10_gdp",
    )
    assert metadata["source"] == "ESTAT"
    assert metadata["dimension_ids"] == ["freq", "unit", "geo", "time"]
    assert len(observations) == 4
    first = observations[0]
    assert first.indicator_code == "EUROSTAT:nama_10_gdp"
    assert first.country_code == "DE"
    assert first.country_name == "Germany"
    assert first.period_label == "2023"
    assert first.period_start == date(2023, 1, 1)
    assert first.period_end == date(2023, 12, 31)
    assert first.unit == "Million euro"
    assert first.value == Decimal("100.5")
    assert observations[1].status == "p"


def test_parse_sparse_jsonstat_preserves_status_and_null_value() -> None:
    payload = {
        **JSONSTAT,
        "value": {"0": 1.25},
        "status": {"3": "m"},
    }
    _, observations = parse_eurostat_jsonstat(payload, dataset_code="test_table")
    assert len(observations) == 2
    assert observations[0].value == Decimal("1.25")
    assert observations[1].value is None
    assert observations[1].status == "m"
    assert observations[1].country_code == "FR"


def test_jsonstat_rejects_cell_explosion_and_invalid_indexes() -> None:
    with pytest.raises(SourceFetchError, match="cell limit"):
        parse_eurostat_jsonstat(JSONSTAT, dataset_code="large", max_cells=2)
    invalid = {
        **JSONSTAT,
        "dimension": {
            **JSONSTAT["dimension"],
            "geo": {
                "label": "Geopolitical entity",
                "category": {"index": {"DE": 1, "FR": 2}, "label": {}},
            },
        },
    }
    with pytest.raises(SourceFetchError, match="contiguous"):
        parse_eurostat_jsonstat(invalid, dataset_code="invalid")
    with pytest.raises(SourceFetchError, match="dense value block"):
        parse_eurostat_jsonstat(
            {**JSONSTAT, "value": [1.0]},
            dataset_code="truncated",
        )


def test_eurostat_client_requests_official_jsonstat_api() -> None:
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["params"] = dict(request.url.params)
        observed["headers"] = dict(request.headers)
        return httpx.Response(200, json=JSONSTAT, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await EurostatStatisticsClient(
                client=client,
                pin_dns=False,
            ).fetch_dataset(
                "nama_10_gdp",
                filters={"geo": "DE,FR", "time": "2023:2024"},
            )

    result = asyncio.run(run())
    assert (
        "ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nama_10_gdp"
        in observed["url"]
    )
    assert observed["params"] == {
        "format": "JSON",
        "lang": "EN",
        "geo": "DE,FR",
        "time": "2023:2024",
    }
    assert "x-api-key" not in observed["headers"]
    assert len(result.observations) == 4
    assert result.provider_metadata["updated"] == "2026-12-29T11:00:00+0100"


def test_eurostat_client_rejects_invalid_dataset_and_filter_values() -> None:
    async def run(dataset_code: str, filters: dict[str, str]):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=JSONSTAT, request=request)
            )
        ) as client:
            return await EurostatStatisticsClient(
                client=client, pin_dns=False
            ).fetch_dataset(dataset_code, filters=filters)

    with pytest.raises(ValueError, match="dataset code"):
        asyncio.run(run("../private", {}))
    with pytest.raises(ValueError, match="filter value"):
        asyncio.run(run("nama_10_gdp", {"geo": "DE&evil=true"}))


def test_eurostat_client_caps_response_bytes_and_rejects_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 20, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await EurostatStatisticsClient(
                client=client, pin_dns=False, max_response_bytes=10
            ).fetch_dataset("nama_10_gdp")

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example"}, request=request)

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await EurostatStatisticsClient(
                client=client, pin_dns=False
            ).fetch_dataset("nama_10_gdp")

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())
