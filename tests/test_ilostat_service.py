import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from satory.ilostat import ILOSTATResult
from satory.ilostat_service import ILOSTATIngestionService, _period_bounds, normalize_ilostat_result
from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import SourceEndpoint
from satory.statistics_repository import StatisticsPersistSummary

ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000230")
SOURCE_ID = UUID("00000000-0000-4000-8000-000000000231")
FETCH_RUN_ID = UUID("00000000-0000-4000-8000-000000000232")


def _result(rows=None):
    return ILOSTATResult(
        flow_ref="DF_LFS",
        series_key="A.US.SEX_T.AGE_YTHADULT.FREQ_A",
        provider_ref="ILO",
        columns=(
            "REF_AREA", "REF_AREA_LABEL", "TIME_PERIOD", "FREQ",
            "INDICATOR", "INDICATOR_LABEL", "SEX", "AGE",
            "UNIT_MEASURE", "UNIT_MEASURE_LABEL", "OBS_VALUE", "OBS_STATUS",
        ),
        observations=tuple(rows or [{
            "REF_AREA": "USA",
            "REF_AREA_LABEL": "United States",
            "TIME_PERIOD": "2024",
            "FREQ": "A",
            "INDICATOR": "UNE_DEAP_SEX_AGE_RT",
            "INDICATOR_LABEL": "Unemployment rate",
            "SEX": "T",
            "AGE": "YTHADULT",
            "UNIT_MEASURE": "PC",
            "UNIT_MEASURE_LABEL": "Percent",
            "OBS_VALUE": "4.25",
            "OBS_STATUS": "P",
        }]),
        raw_payload=b"REF_AREA,OBS_VALUE\nUSA,4.25\n",
        fetched_at=datetime(2026, 12, 30, tzinfo=UTC),
    )


def test_normalizer_maps_values_units_period_and_all_dimensions():
    result = normalize_ilostat_result(_result())
    item = result.observations[0]
    assert result.dataflow_id == "DF_LFS"
    assert result.provider_metadata["provider"] == "ILOSTAT"
    assert item.indicator_code == "UNE_DEAP_SEX_AGE_RT"
    assert item.value == Decimal("4.25")
    assert item.period_start.isoformat() == "2024-01-01"
    assert item.period_end.isoformat() == "2024-12-31"
    assert item.unit == "Percent"
    assert item.status == "P"
    assert {d.code: d.value for d in item.dimensions} == {
        "REF_AREA": "USA", "TIME_PERIOD": "2024", "FREQ": "A",
        "INDICATOR": "UNE_DEAP_SEX_AGE_RT", "SEX": "T", "AGE": "YTHADULT",
        "UNIT_MEASURE": "PC",
    }
    assert item.attributes["ILOSTAT_REF_AREA"] == "USA"
    assert item.attributes["ILOSTAT_PROVIDER_REF"] == "ILO"


@pytest.mark.parametrize(
    "label,start,end",
    [
        ("2024", "2024-01-01", "2024-12-31"),
        ("2024-Q2", "2024-04-01", "2024-06-30"),
        ("2024-S1", "2024-01-01", "2024-06-30"),
        ("2024-S2", "2024-07-01", "2024-12-31"),
        ("2024-02", "2024-02-01", "2024-02-29"),
        ("2024-W01", "2024-01-01", "2024-01-07"),
        ("2024-03-15", "2024-03-15", "2024-03-15"),
    ],
)
def test_ilostat_period_bounds(label, start, end):
    actual = _period_bounds(label)
    assert actual[0].isoformat() == start
    assert actual[1].isoformat() == end


def test_normalizer_preserves_missing_values_and_rejects_bad_numbers():
    missing = _result([{
        "REF_AREA": "USA", "TIME_PERIOD": "2024", "INDICATOR": "X",
        "OBS_VALUE": "", "OBS_STATUS": "M",
    }])
    assert normalize_ilostat_result(missing).observations[0].value is None

    malformed = _result([{
        "REF_AREA": "USA", "TIME_PERIOD": "2024", "INDICATOR": "X",
        "OBS_VALUE": "not-a-number", "OBS_STATUS": "",
    }])
    with pytest.raises(SourceFetchError, match="non-numeric"):
        normalize_ilostat_result(malformed)


class FakeIngestion:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.finished = None
        self.failed = None

    def get_enabled_endpoint(self, endpoint_id):
        assert endpoint_id == ENDPOINT_ID
        return self.endpoint

    def start_fetch_run(self, endpoint):
        return FETCH_RUN_ID

    def finish_fetch_run(self, fetch_run_id, *, items_seen, items_saved):
        self.finished = (fetch_run_id, items_seen, items_saved)

    def fail_fetch_run(self, fetch_run_id, **kwargs):
        self.failed = (fetch_run_id, kwargs)


class FakeStatistics:
    def __init__(self, *, allowed=True):
        self.saved = None
        self.allowed = allowed
        self.preflight_calls = 0

    def assert_raw_storage_allowed(self, endpoint):
        self.preflight_calls += 1
        if not self.allowed:
            raise PermissionError("raw storage not approved")

    def persist_undata_result(self, endpoint, fetch_run_id, result, *, storage_uri):
        self.saved = (endpoint, fetch_run_id, result, storage_uri)
        return StatisticsPersistSummary(
            dataset_id=UUID("00000000-0000-4000-8000-000000000233"),
            dataset_version_id=UUID("00000000-0000-4000-8000-000000000234"),
            observations_saved=len(result.observations),
            duplicate_snapshot=False,
        )


class FakeStore:
    def __init__(self):
        self.payload = None

    def put(self, key, payload):
        self.payload = (key, payload)
        return "memory://ilostat/snapshot.csv"


class FakeClient:
    def __init__(self, result):
        self.result = result
        self.request = None

    async def fetch_data(self, flow_ref, **kwargs):
        self.request = (flow_ref, kwargs)
        return self.result


def _endpoint(format_name="ilostat_sdmx_csv"):
    return SourceEndpoint(
        endpoint_id=ENDPOINT_ID,
        source_id=SOURCE_ID,
        url="https://sdmx.ilo.org/rest",
        config={
            "flow_ref": "DF_LFS",
            "series_key": "A.US.SEX_T.AGE_YTHADULT.FREQ_A",
            "provider_ref": "ILO",
            "start_period": "2019",
            "end_period": "2024",
        },
        max_retention_days=365,
        access_method="rest",
        format=format_name,
        policy_version_id=UUID("00000000-0000-4000-8000-000000000235"),
    )


def test_service_routes_explicit_slice_into_shared_snapshot_repository():
    ingestion, statistics, store, client = (
        FakeIngestion(_endpoint()), FakeStatistics(), FakeStore(), FakeClient(_result())
    )
    service = ILOSTATIngestionService(ingestion, statistics, store, client)
    summary = asyncio.run(service.fetch_endpoint(ENDPOINT_ID))

    assert summary.observations_saved == 1
    assert client.request == (
        "DF_LFS",
        {
            "series_key": "A.US.SEX_T.AGE_YTHADULT.FREQ_A",
            "provider_ref": "ILO",
            "start_period": "2019",
            "end_period": "2024",
        },
    )
    assert statistics.preflight_calls == 1
    assert statistics.saved[2].provider_metadata["provider"] == "ILOSTAT"
    assert statistics.saved[2].filters["start_period"] == "2019"
    assert statistics.saved[2].filters["end_period"] == "2024"
    assert statistics.saved[2].observations[0].value == Decimal("4.25")
    assert store.payload[1] == _result().raw_payload
    assert ingestion.finished == (FETCH_RUN_ID, 1, 1)
    assert ingestion.failed is None


def test_service_rejects_other_endpoint_formats_before_fetch():
    service = ILOSTATIngestionService(
        FakeIngestion(_endpoint("undata_sdmx_csv")),
        FakeStatistics(),
        FakeStore(),
        FakeClient(_result()),
    )
    with pytest.raises(ValueError, match="not an ILOSTAT"):
        asyncio.run(service.fetch_endpoint(ENDPOINT_ID))



def test_service_fails_closed_before_network_or_object_storage_without_policy():
    ingestion = FakeIngestion(_endpoint())
    statistics = FakeStatistics(allowed=False)
    store = FakeStore()
    client = FakeClient(_result())
    service = ILOSTATIngestionService(ingestion, statistics, store, client)

    with pytest.raises(PermissionError, match="raw storage not approved"):
        asyncio.run(service.fetch_endpoint(ENDPOINT_ID))

    assert client.request is None
    assert store.payload is None
    assert statistics.saved is None
    assert ingestion.failed is not None
