import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from satory.faostat import FAOSTATResult
from satory.faostat_service import FAOSTATIngestionService, normalize_faostat_result
from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import SourceEndpoint
from satory.statistics_repository import StatisticsPersistSummary


def _result(rows=None):
    columns = (
        "Area Code (M49)", "Area", "Item Code (CPC)", "Item",
        "Element Code", "Element", "Year", "Unit", "Value",
        "Flag", "Flag Description", "Note",
    )
    if rows is None:
        rows = [
            {
                "Area Code (M49)": "840",
                "Area": "United States of America",
                "Item Code (CPC)": "C",
                "Item": "Crops",
                "Element Code": "5510",
                "Element": "Production",
                "Year": "2024",
                "Unit": "tonnes",
                "Value": "123.50",
                "Flag": "A",
                "Flag Description": "Official figure",
                "Note": "Source note",
            }
        ]
    return FAOSTATResult(
        language="en",
        domain_code="QCL",
        filters={"area": ("840",), "year": ("2024",), "item": ("C",), "element": ("5510",)},
        columns=columns,
        observations=tuple(rows),
        raw_payload=b"Area,Value\\nUnited States of America,123.50\\n",
        fetched_at=datetime(2026, 12, 30, tzinfo=UTC),
    )


def test_faostat_normalizer_maps_observation_and_retains_dimensions():
    result = normalize_faostat_result(_result())
    observation = result.observations[0]
    assert result.dataflow_id == "QCL"
    assert result.provider_metadata["provider"] == "FAOSTAT"
    assert observation.indicator_code == "C:5510"
    assert observation.indicator_name == "Crops — Production"
    assert observation.value == Decimal("123.50")
    assert observation.period_start.isoformat() == "2024-01-01"
    assert observation.period_end.isoformat() == "2024-12-31"
    assert observation.country_name == "United States of America"
    assert observation.country_code is None
    assert observation.unit == "tonnes"
    assert observation.status == "A"
    dimensions = {item.code: item.value for item in observation.dimensions}
    assert dimensions["AREA CODE (M49)"] == "840"
    assert dimensions["ITEM CODE (CPC)"] == "C"
    assert dimensions["ELEMENT CODE"] == "5510"
    assert observation.attributes["FLAG DESCRIPTION"] == "Official figure"
    assert observation.attributes["FAOSTAT_DOMAIN"] == "QCL"


@pytest.mark.parametrize("value", ["not-a-number", "NaN", "Infinity"])
def test_faostat_normalizer_rejects_invalid_numeric_values(value):
    rows = _result().observations
    row = dict(rows[0], Value=value)
    with pytest.raises(SourceFetchError):
        normalize_faostat_result(_result([row]))


def test_faostat_normalizer_rejects_invalid_year_and_empty_result():
    row = dict(_result().observations[0], Year="20X4")
    with pytest.raises(SourceFetchError, match="annual year"):
        normalize_faostat_result(_result([row]))
    empty = _result([])
    with pytest.raises(SourceFetchError, match="no observations"):
        normalize_faostat_result(empty)


ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000301")
SOURCE_ID = UUID("00000000-0000-4000-8000-000000000302")
FETCH_RUN_ID = UUID("00000000-0000-4000-8000-000000000303")


def _endpoint():
    return SourceEndpoint(
        endpoint_id=ENDPOINT_ID,
        source_id=SOURCE_ID,
        url="https://faostatservices.fao.org/api/v1",
        config={
            "domain_code": "QCL",
            "language": "en",
            "area": ["840"],
            "year": ["2024"],
            "item": ["C"],
            "element": ["5510"],
        },
        max_retention_days=365,
        access_method="rest",
        format="faostat_csv",
        policy_version_id=UUID("00000000-0000-4000-8000-000000000304"),
    )


class FakeIngestion:
    def __init__(self):
        self.finished = None
        self.failed = None

    def get_enabled_endpoint(self, endpoint_id):
        assert endpoint_id == ENDPOINT_ID
        return _endpoint()

    def start_fetch_run(self, endpoint):
        return FETCH_RUN_ID

    def finish_fetch_run(self, fetch_run_id, *, items_seen, items_saved):
        self.finished = (fetch_run_id, items_seen, items_saved)

    def fail_fetch_run(self, fetch_run_id, **kwargs):
        self.failed = (fetch_run_id, kwargs)


class FakeStatistics:
    def __init__(self, allowed=True):
        self.allowed = allowed
        self.preflight = 0
        self.saved = None

    def assert_raw_storage_allowed(self, endpoint):
        self.preflight += 1
        if not self.allowed:
            raise PermissionError("raw storage not approved")

    def persist_undata_result(self, endpoint, fetch_run_id, result, *, storage_uri):
        self.saved = (result, storage_uri)
        return StatisticsPersistSummary(
            dataset_id=SOURCE_ID,
            dataset_version_id=FETCH_RUN_ID,
            observations_saved=len(result.observations),
            duplicate_snapshot=False,
        )


class FakeStore:
    def __init__(self):
        self.payload = None

    def put(self, key, payload):
        self.payload = (key, payload)
        return "memory://faostat/snapshot.csv"


class FakeClient:
    def __init__(self):
        self.request = None

    async def fetch_data(self, domain_code, **kwargs):
        self.request = (domain_code, kwargs)
        return _result()


def test_faostat_service_runs_policy_preflight_then_persists_canonical_result():
    ingestion = FakeIngestion()
    statistics = FakeStatistics()
    store = FakeStore()
    client = FakeClient()
    service = FAOSTATIngestionService(
        ingestion, statistics, store, "test-token", client
    )
    summary = asyncio.run(service.fetch_endpoint(ENDPOINT_ID))
    assert summary.observations_saved == 1
    assert statistics.preflight == 1
    assert client.request[0] == "QCL"
    assert client.request[1]["area"] == ("840",)
    assert statistics.saved[0].provider_metadata["provider"] == "FAOSTAT"
    assert store.payload[1] == _result().raw_payload
    assert ingestion.finished == (FETCH_RUN_ID, 1, 1)
    assert ingestion.failed is None


def test_faostat_service_policy_denial_happens_before_network_or_storage():
    ingestion = FakeIngestion()
    statistics = FakeStatistics(False)
    store = FakeStore()
    client = FakeClient()
    service = FAOSTATIngestionService(
        ingestion, statistics, store, "test-token", client
    )
    with pytest.raises(PermissionError, match="raw storage not approved"):
        asyncio.run(service.fetch_endpoint(ENDPOINT_ID))
    assert client.request is None
    assert store.payload is None
    assert statistics.saved is None


def test_faostat_service_missing_token_fails_before_network_or_storage():
    ingestion = FakeIngestion()
    statistics = FakeStatistics()
    store = FakeStore()
    client = FakeClient()
    service = FAOSTATIngestionService(ingestion, statistics, store, None, client)
    with pytest.raises(PermissionError, match="token is not configured"):
        asyncio.run(service.fetch_endpoint(ENDPOINT_ID))
    assert client.request is None
    assert store.payload is None
