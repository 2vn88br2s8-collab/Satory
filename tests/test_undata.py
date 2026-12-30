import asyncio
from datetime import date
from decimal import Decimal

import httpx
import pytest

from satory.ingestion.models import SourceFetchError
from satory.undata import UNDataClient, parse_undata_csv

CSV = (
    b"FREQ,REF_AREA,REF_AREA_NAME,INDICATOR,UNIT_MEASURE,TIME_PERIOD,"
    b"OBS_VALUE,OBS_STATUS,OBS_COMMENT\n"
    b"A,DE,Germany,SP.POP.TOTL,PS,2024,83400000,p,Provisional estimate\n"
    b"A,FR,France,SP.POP.TOTL,PS,2024,,m,Value not available\n"
)


def test_parse_undata_csv_preserves_dimensions_and_attributes() -> None:
    metadata, observations = parse_undata_csv(
        CSV,
        dataflow_id="UNSD,DF_TEST,1.0",
        series_key="A.DE+FR.SP.POP.TOTL.PS",
    )
    assert metadata["provider"] == "UNdata"
    assert len(observations) == 2
    first = observations[0]
    assert first.indicator_code == "SP.POP.TOTL"
    assert first.country_code == "DE"
    assert first.country_name == "Germany"
    assert first.period_label == "2024"
    assert first.period_start == date(2024, 1, 1)
    assert first.period_end == date(2024, 12, 31)
    assert first.value == Decimal("83400000")
    assert first.status == "p"
    assert {item.code for item in first.dimensions} >= {
        "FREQ", "REF_AREA", "INDICATOR", "UNIT_MEASURE", "TIME_PERIOD"
    }
    assert first.attributes["OBS_COMMENT"] == "Provisional estimate"


def test_undata_csv_preserves_status_only_missing_observations() -> None:
    _, observations = parse_undata_csv(
        CSV,
        dataflow_id="UNSD,DF_TEST,1.0",
        series_key="*",
    )
    missing = observations[1]
    assert missing.value is None
    assert missing.status == "m"
    assert missing.country_code == "FR"
    assert missing.attributes["OBS_COMMENT"] == "Value not available"


def test_undata_csv_rejects_invalid_values_and_row_overflow() -> None:
    invalid = b"REF_AREA,TIME_PERIOD,OBS_VALUE\nDE,2024,not-a-number\n"
    with pytest.raises(SourceFetchError, match="non-numeric"):
        parse_undata_csv(invalid, dataflow_id="DF_TEST", series_key="*")
    with pytest.raises(SourceFetchError, match="row limit"):
        parse_undata_csv(
            CSV,
            dataflow_id="DF_TEST",
            series_key="*",
            max_rows=1,
        )


def test_undata_client_requests_public_sdmx_csv() -> None:
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["params"] = dict(request.url.params)
        observed["accept"] = request.headers.get("accept")
        return httpx.Response(200, content=CSV, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await UNDataClient(
                client=client,
                pin_dns=False,
            ).fetch_dataflow(
                "UNSD,DF_TEST,1.0",
                series_key="A.DE+FR.SP.POP.TOTL.PS",
                start_period="2020",
                end_period="2024",
            )

    result = asyncio.run(run())
    assert (
        "data.un.org/legacy/ws/rest/data/UNSD,DF_TEST,1.0/A.DE+FR.SP.POP.TOTL.PS/"
        in observed["url"]
    )
    assert observed["params"] == {
        "format": "csv",
        "startPeriod": "2020",
        "endPeriod": "2024",
    }
    assert observed["accept"] == "text/csv"
    assert len(result.observations) == 2
    assert result.provider_metadata["returned_observations"] == 2


def test_undata_client_rejects_invalid_selectors() -> None:
    async def run(dataflow_id: str, series_key: str):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=CSV, request=request)
            )
        ) as client:
            return await UNDataClient(
                client=client, pin_dns=False
            ).fetch_dataflow(dataflow_id, series_key=series_key)

    with pytest.raises(ValueError, match="dataflow identifier"):
        asyncio.run(run("../private", "*"))
    with pytest.raises(ValueError, match="series key"):
        asyncio.run(run("DF_TEST", "../private"))


def test_undata_client_caps_response_and_rejects_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 20, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await UNDataClient(
                client=client, pin_dns=False, max_response_bytes=10
            ).fetch_dataflow("DF_TEST", series_key=".")

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example"}, request=request)

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await UNDataClient(
                client=client, pin_dns=False
            ).fetch_dataflow("DF_TEST", series_key=".")

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())
