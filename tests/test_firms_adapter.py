import asyncio

import httpx
import pytest

from satory.ingestion.firms import FirmsCSVAdapter
from satory.ingestion.geojson import MultiSourceAdapter
from satory.ingestion.models import SourceFetchError

BASE_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
CSV = (
    b"latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,"
    b"satellite,instrument,confidence,version,bright_ti5,frp,daynight\n"
    b"47.1234,32.5678,321.4,0.4,0.3,2026-12-29,1532,"
    b"N,VIIRS,n,2.0NRT,289.2,12.7,D\n"
)


def test_firms_adapter_fetches_with_backend_key_and_normalizes_csv() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == (
            "/api/area/csv/test-map-key/VIIRS_NOAA20_NRT/world/1"
        )
        assert request.url.query == b""
        assert request.headers["accept"] == "text/csv"
        assert "Satory/" in request.headers["user-agent"]
        return httpx.Response(
            200,
            content=CSV,
            headers={"Content-Type": "text/csv", "ETag": '"firms-v1"'},
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = MultiSourceAdapter(client, firms_map_key="test-map-key", pin_dns=False)
            return await adapter.fetch(
                BASE_URL,
                access_method="rest",
                feed_format="firms_csv",
                config={
                    "product": "VIIRS_NOAA20_NRT",
                    "area": "world",
                    "days": 1,
                    "max_rows": 100,
                },
            )

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert result.etag == '"firms-v1"'
    assert len(result.items) == 1
    item = result.items[0]
    assert item.metadata["brightness"] == 321.4
    assert item.metadata["brightness_t31"] == 289.2
    assert item.metadata["frp_mw"] == 12.7
    assert item.metadata["detection_interpretation"] == (
        "satellite_thermal_anomaly_not_confirmed_fire"
    )


def test_firms_adapter_requires_backend_key_before_network_request() -> None:
    async def run():
        async with httpx.AsyncClient() as client:
            return await FirmsCSVAdapter(client, map_key=None).fetch(BASE_URL)

    with pytest.raises(SourceFetchError, match="SATORY_FIRMS_MAP_KEY"):
        asyncio.run(run())


def test_firms_adapter_rejects_invalid_area_before_network_request() -> None:
    async def run():
        async with httpx.AsyncClient() as client:
            adapter = FirmsCSVAdapter(client, map_key="test", pin_dns=False)
            await adapter.fetch(BASE_URL, config={"area": "-200,-90,180,90"})

    with pytest.raises(SourceFetchError, match="bounds are invalid"):
        asyncio.run(run())


def test_firms_adapter_handles_not_modified_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(304, headers={"ETag": '"same"'}, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = FirmsCSVAdapter(client, map_key="test", pin_dns=False)
            return await adapter.fetch(BASE_URL, etag='"old"')

    result = asyncio.run(run())
    assert result.status == "not_modified"
    assert result.items == ()
    assert result.raw_payload is None
    assert result.etag == '"same"'


def test_firms_adapter_rejects_unreviewed_product() -> None:
    async def run():
        async with httpx.AsyncClient() as client:
            adapter = FirmsCSVAdapter(client, map_key="test", pin_dns=False)
            await adapter.fetch(BASE_URL, config={"product": "UNRECOGNIZED"})

    with pytest.raises(SourceFetchError, match="Unsupported NASA FIRMS product"):
        asyncio.run(run())


def test_firms_adapter_does_not_leak_key_in_transport_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection failed", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = FirmsCSVAdapter(client, map_key="secret-map-key", pin_dns=False)
            await adapter.fetch(BASE_URL)

    with pytest.raises(SourceFetchError) as error:
        asyncio.run(run())
    assert "secret-map-key" not in str(error.value)
    assert error.value.__cause__ is None
