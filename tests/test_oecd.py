import asyncio
from datetime import date
from decimal import Decimal

import httpx
import pytest

from satory.ingestion.models import SourceFetchError
from satory.oecd import OECDStatisticsClient


CSV = (
    b"FREQ,REF_AREA,REF_AREA_LABEL,MEASURE,MEASURE_LABEL,UNIT_MEASURE,"
    b"UNIT_MEASURE_LABEL,TIME_PERIOD,OBS_VALUE,OBS_STATUS\n"
    b"A,DE,Germany,GDP,Gross domestic product,MIO_EUR,Million euro,2024,4200.5,p\n"
    b"A,FR,France,GDP,Gross domestic product,MIO_EUR,Million euro,2024,,m\n"
)


def test_oecd_client_parses_labeled_sdmx_csv() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=CSV, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await OECDStatisticsClient(
                client=client, pin_dns=False
            ).fetch_dataset(
                "OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0",
                series_key="A.DE+FR..",
                start_period="2020",
                end_period="2024",
            )

    result = asyncio.run(run())
    assert result.provider_metadata["provider"] == "OECD"
    assert len(result.observations) == 2
    first = result.observations[0]
    assert first.indicator_code == "GDP"
    assert first.indicator_name == "Gross domestic product"
    assert first.country_code == "DE"
    assert first.country_name == "Germany"
    assert first.unit == "Million euro"
    assert first.period_start == date(2024, 1, 1)
    assert first.value == Decimal("4200.5")
    assert first.status == "p"
    assert next(item for item in first.dimensions if item.code == "REF_AREA").label == "Germany"
    missing = result.observations[1]
    assert missing.value is None
    assert missing.status == "m"


def test_oecd_client_builds_public_api_query_without_credentials() -> None:
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["headers"] = dict(request.headers)
        return httpx.Response(200, content=CSV, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await OECDStatisticsClient(
                client=client, pin_dns=False
            ).fetch_dataset(
                "OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0",
                series_key="A.DE+FR..",
            )

    asyncio.run(run())
    assert (
        "sdmx.oecd.org/public/rest/data/"
        "OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0/A.DE+FR.."
        in observed["url"]
    )
    assert "format=csvfilewithlabels" in observed["url"]
    assert "dimensionAtObservation=AllDimensions" in observed["url"]
    assert "x-api-key" not in observed["headers"]


def test_oecd_client_rejects_invalid_dataflow_key_and_period() -> None:
    async def run(dataflow_ref: str, series_key: str, start_period: str | None):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=CSV, request=request)
            )
        ) as client:
            return await OECDStatisticsClient(
                client=client, pin_dns=False
            ).fetch_dataset(
                dataflow_ref,
                series_key=series_key,
                start_period=start_period,
            )

    with pytest.raises(ValueError, match="agency,dataset,version"):
        asyncio.run(run("../bad", "all", None))
    with pytest.raises(ValueError, match="series key"):
        asyncio.run(run("OECD,DSD_TEST,1.0", "../bad", None))
    with pytest.raises(ValueError, match="period"):
        asyncio.run(run("OECD,DSD_TEST,1.0", "all", "20xx"))


def test_oecd_client_caps_response_and_rejects_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 20, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await OECDStatisticsClient(
                client=client, pin_dns=False, max_response_bytes=10
            ).fetch_dataset("OECD,DSD_TEST,1.0", series_key="all")

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example"}, request=request)

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await OECDStatisticsClient(
                client=client, pin_dns=False
            ).fetch_dataset("OECD,DSD_TEST,1.0", series_key="all")

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())
