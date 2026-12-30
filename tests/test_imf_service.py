import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from satory.imf_data import IMFDataResult
from satory.imf_service import IMFIngestionService
from satory.ingestion.repository import SourceEndpoint
from satory.statistics_repository import StatisticsPersistSummary


ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000130")
SOURCE_ID = UUID("00000000-0000-4000-8000-000000000120")
FETCH_RUN_ID = UUID("00000000-0000-4000-8000-000000000131")


def _message():
    return {
        "data": {
            "structures": [{
                "annotations": [
                    {"id": "imf-note", "title": "Official annotation"}
                ],
                "annotations": [0],
                "dimensions": {
                    "dataSet": [],
                    "series": [
                        {"id": "FREQ", "keyPosition": 0, "values": [{"id": "M"}]},
                        {"id": "REF_AREA", "keyPosition": 1, "values": [{"id": "US"}]},
                        {"id": "INDICATOR", "keyPosition": 2, "values": [{"id": "PCPI"}]},
                    ],
                    "observation": [
                        {"id": "TIME_PERIOD", "keyPosition": 3,
                         "values": [{"id": "2024-M01"}]},
                    ],
                },
                "measures": {"observation": [{"id": "OBS_VALUE"}]},
                "attributes": {
                    "dataSet": [],
                    "series": [],
                    "observation": [],
                },
            }],
            "dataSets": [{
                "series": {
                    "0:0:0": {"annotations": [0], "observations": {"0": [312.4, 0]}},
                }
            }],
        }
    }


class FakeIngestionRepository:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.finished = None
        self.failed = None

    def get_enabled_endpoint(self, endpoint_id):
        assert endpoint_id == ENDPOINT_ID
        return self.endpoint

    def start_fetch_run(self, endpoint):
        assert endpoint.endpoint_id == ENDPOINT_ID
        return FETCH_RUN_ID

    def finish_fetch_run(self, fetch_run_id, *, items_seen, items_saved):
        self.finished = (fetch_run_id, items_seen, items_saved)

    def fail_fetch_run(self, fetch_run_id, **kwargs):
        self.failed = (fetch_run_id, kwargs)


class FakeStatisticsRepository:
    def __init__(self):
        self.persisted = None

    def persist_undata_result(self, endpoint, fetch_run_id, result, *, storage_uri):
        self.persisted = (endpoint, fetch_run_id, result, storage_uri)
        return StatisticsPersistSummary(
            dataset_id=UUID("00000000-0000-4000-8000-000000000132"),
            dataset_version_id=UUID("00000000-0000-4000-8000-000000000133"),
            observations_saved=len(result.observations),
            duplicate_snapshot=False,
        )


class FakeObjectStore:
    def __init__(self):
        self.saved = None

    def put(self, key, payload):
        self.saved = (key, payload)
        return f"memory://{key}"


class FakeIMFClient:
    async def fetch_data(self, agency, dataflow_id, **kwargs):
        assert agency == "IMF.STA"
        assert dataflow_id == "IFS"
        return IMFDataResult(
            agency=agency,
            dataflow_id=dataflow_id,
            series_key="M.US.PCPI",
            provider_metadata={},
            data_message=_message(),
            raw_payload=b'{"synthetic":"imf"}',
            fetched_at=datetime.now(UTC),
        )


def _endpoint():
    return SourceEndpoint(
        endpoint_id=ENDPOINT_ID,
        source_id=SOURCE_ID,
        url="https://api.imf.org/external/sdmx/3.0",
        config={
            "agency": "IMF.STA",
            "dataflow_id": "IFS",
            "series_key": "M.US.PCPI",
        },
        max_retention_days=365,
        access_method="rest",
        format="imf_sdmx3_json",
        policy_version_id=UUID("00000000-0000-4000-8000-000000000123"),
    )


def test_imf_service_adapts_observations_to_shared_statistics_model():
    ingestion = FakeIngestionRepository(_endpoint())
    statistics = FakeStatisticsRepository()
    store = FakeObjectStore()
    service = IMFIngestionService(ingestion, statistics, store, FakeIMFClient())

    result = asyncio.run(service.fetch_endpoint(ENDPOINT_ID))

    assert result.observations_saved == 1
    persisted = statistics.persisted[2]
    observation = persisted.observations[0]
    assert observation.indicator_code == "PCPI"
    assert observation.country_code == "US"
    assert observation.period_start.isoformat() == "2024-01-01"
    assert observation.period_end.isoformat() == "2024-01-31"
    assert observation.value == Decimal("312.4")
    assert observation.attributes["IMF_MEASURE_CODE"] == "OBS_VALUE"
    annotations = json.loads(observation.attributes["IMF_ANNOTATIONS_JSON"])
    assert annotations["structure"][0]["id"] == "imf-note"
    assert annotations["series"][0]["id"] == "imf-note"
    assert annotations["observation"][0]["id"] == "imf-note"
    assert any(item.code == "TIME_PERIOD" for item in observation.dimensions)
    assert any(
        item.code == "IMF_MEASURE" and item.value == "OBS_VALUE"
        for item in observation.dimensions
    )
    assert ingestion.finished == (FETCH_RUN_ID, 1, 1)
    assert ingestion.failed is None
    assert store.saved[1] == b'{"synthetic":"imf"}'


@pytest.mark.parametrize("format_name", ["rss", "undata_sdmx_csv"])
def test_imf_service_rejects_non_imf_endpoint(format_name):
    endpoint = replace(_endpoint(), format=format_name)
    service = IMFIngestionService(
        FakeIngestionRepository(endpoint),
        FakeStatisticsRepository(),
        FakeObjectStore(),
        FakeIMFClient(),
    )

    with pytest.raises(ValueError, match="not an IMF"):
        asyncio.run(service.fetch_endpoint(ENDPOINT_ID))


@pytest.mark.parametrize(
    "label,start,end",
    [
        ("2024", "2024-01-01", "2024-12-31"),
        ("2024-A1", "2024-01-01", "2024-12-31"),
        ("2024-Q1", "2024-01-01", "2024-03-31"),
        ("2024-M1", "2024-01-01", "2024-01-31"),
        ("2024-M01", "2024-01-01", "2024-01-31"),
        ("2024-01", "2024-01-01", "2024-01-31"),
        ("2024-02-29", "2024-02-29", "2024-02-29"),
    ],
)
def test_imf_period_bounds_support_standard_sdmx_periods(label, start, end):
    from datetime import date

    from satory.imf_service import _imf_period_bounds

    assert _imf_period_bounds(label) == (
        date.fromisoformat(start),
        date.fromisoformat(end),
    )
