import asyncio
import json

import httpx
import pytest

from satory.imf_data import IMFDataClient, parse_imf_data_message
from satory.ingestion.models import SourceFetchError

MESSAGE = {
    "meta": {"prepared": "2026-12-30T00:00:00Z"},
    "data": {
        "dataSets": [{"series": {"0:0": {"observations": {"0": [3.7]}}}}],
        "structures": [{"dimensions": {"observation": [{"id": "TIME_PERIOD"}]}}],
    },
}


def test_parse_imf_sdmx_data_message_preserves_payload_and_metadata() -> None:
    raw = json.dumps(MESSAGE).encode()
    result = parse_imf_data_message(
        raw,
        agency="IMF.STA",
        dataflow_id="CPI",
        series_key="USA.CPI._T.IX.M",
    )
    assert result.dataflow_id == "CPI"
    assert result.series_key == "USA.CPI._T.IX.M"
    assert result.provider_metadata["prepared"] == "2026-12-30T00:00:00Z"
    assert result.data_message["data"]["dataSets"][0]["series"]
    assert result.raw_payload == raw


@pytest.mark.parametrize(
    "payload",
    [b"{", b"[]", b'{"data":{}}', b'{"data":{"dataSets":[],"structures":[]}}'],
)
def test_parse_imf_sdmx_data_message_rejects_incomplete_payload(payload: bytes) -> None:
    with pytest.raises(SourceFetchError):
        parse_imf_data_message(
            payload,
            agency="IMF.STA",
            dataflow_id="CPI",
            series_key="USA.CPI._T.IX.M",
        )


def test_imf_data_client_builds_sdmx_30_data_request() -> None:
    observed: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["accept"] = request.headers.get("accept", "")
        return httpx.Response(200, json=MESSAGE, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await IMFDataClient(client=client, pin_dns=False).fetch_data(
                "IMF.STA",
                "CPI",
                series_key="USA.CPI._T.IX.M",
                start_period="2010-A1",
                end_period="2020-A1",
            )

    result = asyncio.run(run())
    assert "/data/dataflow/IMF.STA/CPI/+/" in observed["url"]
    assert "c%5BTIME_PERIOD%5D=ge%3A2010-A1%2Ble%3A2020-A1" in observed["url"]
    assert observed["accept"] == "application/json"
    assert result.agency == "IMF.STA"


def test_imf_data_client_rejects_unsafe_selectors_before_request() -> None:
    async def run():
        transport = httpx.MockTransport(lambda request: httpx.Response(200))
        async with httpx.AsyncClient(transport=transport) as client:
            return await IMFDataClient(client=client, pin_dns=False).fetch_data(
                "IMF.STA/../../internal",
                "CPI",
                series_key="*",
            )

    with pytest.raises(ValueError, match="agency"):
        asyncio.run(run())


def test_imf_data_client_caps_response_and_rejects_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 30, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await IMFDataClient(
                client=client, pin_dns=False, max_response_bytes=10
            ).fetch_data("IMF.STA", "CPI", series_key="*")

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://example.com"}, request=request)

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await IMFDataClient(client=client, pin_dns=False).fetch_data(
                "IMF.STA", "CPI", series_key="*"
            )

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())


@pytest.mark.parametrize(
    "start_period,end_period",
    [
        ("2020", "2024"),
        ("2020-M1", "2020-M12"),
        ("2020-M01", "2020-M12"),
        ("2020-Q1", "2020-Q4"),
        ("2020-01-01", "2020-12-31"),
    ],
)
def test_imf_data_client_accepts_standard_sdmx_period_labels(start_period, end_period):
    async def run():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json=MESSAGE, request=request)
        )
        async with httpx.AsyncClient(transport=transport) as client:
            return await IMFDataClient(client=client, pin_dns=False).fetch_data(
                "IMF.STA",
                "CPI",
                series_key="*",
                start_period=start_period,
                end_period=end_period,
            )

    assert asyncio.run(run()).dataflow_id == "CPI"


def test_imf_data_client_compares_months_chronologically():
    async def run(start_period, end_period):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json=MESSAGE, request=request)
        )
        async with httpx.AsyncClient(transport=transport) as client:
            return await IMFDataClient(client=client, pin_dns=False).fetch_data(
                "IMF.STA",
                "CPI",
                series_key="*",
                start_period=start_period,
                end_period=end_period,
            )

    assert asyncio.run(run("2024-M2", "2024-M12")).dataflow_id == "CPI"
    with pytest.raises(ValueError, match="must not exceed"):
        asyncio.run(run("2024-M12", "2024-M2"))
