import asyncio
from uuid import UUID

import pytest

from satory.ingestion.worker import dispatch_source_endpoint

ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000129")


class RecordingService:
    def __init__(self) -> None:
        self.endpoint_ids: list[UUID] = []

    async def fetch_endpoint(self, endpoint_id: UUID) -> None:
        self.endpoint_ids.append(endpoint_id)


@pytest.mark.parametrize(
    "endpoint_format",
    [
        "eurostat_jsonstat",
        "fred_v2_release_json",
        "oecd_sdmx_csv",
        "undata_sdmx_csv",
        "worldbank_json",
        "ckan_catalog_json",
        "imf_sdmx3_json",
        "ilostat_sdmx_csv",
        "faostat_csv",
    ],
)
def test_dispatch_source_endpoint_routes_provider_formats(endpoint_format: str) -> None:
    services = {
        provider_format: RecordingService()
        for provider_format in (
            "eurostat_jsonstat",
            "fred_v2_release_json",
            "oecd_sdmx_csv",
            "undata_sdmx_csv",
            "worldbank_json",
            "ckan_catalog_json",
            "imf_sdmx3_json",
            "ilostat_sdmx_csv",
            "faostat_csv",
        )
    }
    fallback = RecordingService()

    asyncio.run(
        dispatch_source_endpoint(
            endpoint_format,
            ENDPOINT_ID,
            services=services,
            fallback_service=fallback,
        )
    )

    assert services[endpoint_format].endpoint_ids == [ENDPOINT_ID]
    assert all(
        not service.endpoint_ids
        for key, service in services.items()
        if key != endpoint_format
    )
    assert fallback.endpoint_ids == []


def test_dispatch_source_endpoint_preserves_generic_fallback() -> None:
    fallback = RecordingService()

    asyncio.run(
        dispatch_source_endpoint(
            "rss",
            ENDPOINT_ID,
            services={},
            fallback_service=fallback,
        )
    )

    assert fallback.endpoint_ids == [ENDPOINT_ID]
