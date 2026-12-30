import asyncio

import httpx
import pytest

from satory.ilostat import ILOSTATDataClient, parse_ilostat_csv
from satory.ingestion.models import SourceFetchError


def test_parse_ilostat_csv_preserves_dimensions_and_empty_values() -> None:
    columns, rows = parse_ilostat_csv(
        b"REF_AREA,TIME_PERIOD,OBS_VALUE,UNIT_MEASURE\n"
        b"UK,2024,5.2,PC\n"
        b"US,2023,,PC\n",
        max_observations=3,
    )
    assert columns == ("REF_AREA", "TIME_PERIOD", "OBS_VALUE", "UNIT_MEASURE")
    assert rows == (
        {"REF_AREA": "UK", "TIME_PERIOD": "2024", "OBS_VALUE": "5.2", "UNIT_MEASURE": "PC"},
        {"REF_AREA": "US", "TIME_PERIOD": "2023", "OBS_VALUE": "", "UNIT_MEASURE": "PC"},
    )


def test_parse_ilostat_csv_rejects_duplicate_columns_and_excess_rows() -> None:
    with pytest.raises(SourceFetchError, match="duplicate columns"):
        parse_ilostat_csv(b"REF_AREA,REF_AREA\nUK,GB\n", max_observations=2)
    with pytest.raises(SourceFetchError, match="observation limit"):
        parse_ilostat_csv(b"A\n1\n2\n", max_observations=1)


def test_ilostat_client_builds_bounded_query_and_parses_csv() -> None:
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["accept"] = request.headers["accept"]
        return httpx.Response(
            200,
            headers={"content-type": "text/csv"},
            content=b"REF_AREA,TIME_PERIOD,OBS_VALUE\nUS,2024,4.5\n",
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await ILOSTATDataClient(
                client=client,
                pin_dns=False,
                max_observations=25,
            ).fetch_data(
                "ILO,DF_EMP_TEMP_SEX_AGE_NB",
                series_key="A.US..SEX_T.M",
                provider_ref="ILO",
                start_period="2020",
                end_period="2024",
            )

    result = asyncio.run(run())
    assert "/data/ILO,DF_EMP_TEMP_SEX_AGE_NB/A.US..SEX_T.M/ILO" in observed["url"]
    assert "format=csv" in observed["url"]
    assert "firstNObservations=25" in observed["url"]
    assert "startPeriod=2020" in observed["url"]
    assert observed["accept"] == "text/csv"
    assert result.observations[0]["OBS_VALUE"] == "4.5"


def test_ilostat_client_rejects_injection_and_invalid_periods() -> None:
    async def run(flow: str, start: str | None = None, end: str | None = None):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=b"A\n1\n", request=request)
            )
        ) as client:
            return await ILOSTATDataClient(client=client, pin_dns=False).fetch_data(
                flow,
                start_period=start,
                end_period=end,
            )

    with pytest.raises(ValueError, match="flow reference"):
        asyncio.run(run("../admin"))
    with pytest.raises(ValueError, match="start period"):
        asyncio.run(run("ILO,DF_TEST", "latest"))
    with pytest.raises(ValueError, match="must not exceed"):
        asyncio.run(run("ILO,DF_TEST", "2024", "2020"))


def test_ilostat_client_caps_payload_and_disables_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"A\n" + b"x" * 32, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await ILOSTATDataClient(
                client=client, pin_dns=False, max_response_bytes=16
            ).fetch_data("ILO,DF_TEST")

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "https://example.com"},
            request=request,
        )

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await ILOSTATDataClient(client=client, pin_dns=False).fetch_data(
                "ILO,DF_TEST"
            )

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())
