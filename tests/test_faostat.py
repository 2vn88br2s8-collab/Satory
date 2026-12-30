import asyncio

import httpx
import pytest

import satory.faostat as faostat
import satory.ingestion.models as ingestion_models


CSV = b"Area Code,Area,Item Code,Item,Element Code,Element,Year,Unit,Value,Flag\n"
CSV += b"USA,United States,15,Wheat,5510,Production,2024,tonnes,123.5,A\n"


def test_parse_faostat_csv_preserves_domain_dimensions():
    columns, rows = faostat.parse_faostat_csv(CSV)
    assert "Area Code" in columns
    assert rows[0]["Area"] == "United States"
    assert rows[0]["Value"] == "123.5"


def test_parse_faostat_csv_rejects_duplicate_headers_and_row_overflow():
    with pytest.raises(ingestion_models.SourceFetchError, match="duplicate"):
        faostat.parse_faostat_csv(b"Area,Area\nUS,United States\n")
    with pytest.raises(ingestion_models.SourceFetchError, match="row limit"):
        faostat.parse_faostat_csv(CSV, max_rows=0)


def test_faostat_request_is_authenticated_and_dimension_bounded():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(200, content=CSV, headers={"content-type": "text/csv"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await faostat.FAOSTATDataClient(client=client, pin_dns=False).fetch_data(
                "QCL",
                bearer_token="opaque-test-token",
                area=("USA",),
                year=("2024",),
                item=("15",),
                element=("5510",),
            )

    result = asyncio.run(run())
    request = captured["request"]
    assert request.url.path == "/api/v1/en/data/QCL"
    assert request.url.params["output_type"] == "csv"
    assert request.url.params["area"] == "USA"
    assert request.headers["authorization"] == "Bearer opaque-test-token"
    assert result.domain_code == "QCL"
    assert len(result.observations) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"domain_code": "../data", "bearer_token": "token"},
        {"domain_code": "QCL", "bearer_token": ""},
        {"domain_code": "QCL", "bearer_token": "token", "year": ("20x4",)},
        {"domain_code": "QCL", "bearer_token": "token", "area": ("USA;DROP",)},
    ],
)
def test_faostat_rejects_invalid_domain_token_and_filters(kwargs):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=CSV)
        )) as client:
            return await faostat.FAOSTATDataClient(client=client, pin_dns=False).fetch_data(**kwargs)

    with pytest.raises(ValueError):
        asyncio.run(run())


def test_faostat_response_byte_cap_is_enforced():
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=CSV)
        )) as client:
            return await faostat.FAOSTATDataClient(
                client=client, pin_dns=False, max_response_bytes=8
            ).fetch_data("QCL", bearer_token="token")

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run())
