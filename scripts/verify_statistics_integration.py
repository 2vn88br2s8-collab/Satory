import asyncio
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from sqlalchemy import text

from satory.catalog_repository import PostgresCatalogRepository
from satory.ckan import CKANPage, CKANCatalogResult
from satory.ckan_service import CKANCatalogIngestionService
from satory.db import get_ingestion_engine
from satory.eurostat import EurostatDimension, EurostatObservation, EurostatResult
from satory.eurostat_service import EurostatIngestionService
from satory.fred import FREDObservation, FREDReleaseResult, FREDSeries
from satory.fred_service import FREDIngestionService
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.scheduler import SourceScheduler
from satory.ingestion.storage import FileObjectStore
from satory.imf_data import IMFDataResult
from satory.imf_service import IMFIngestionService
from satory.oecd_service import OECDIngestionService
from satory.statistics import WorldBankObservation, WorldBankResult
from satory.statistics_repository import PostgresStatisticsRepository
from satory.statistics_service import WorldBankIngestionService
from satory.undata import UNDataDimension, UNDataObservation, UNDataResult
from satory.undata_service import UNDataIngestionService

APPROVED_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000120")
STATISTICS_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000124")
CKAN_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000125")
EUROSTAT_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000126")
FRED_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000129")
OECD_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000127")
UNDATA_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000128")
IMF_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000130")


class StaticWorldBankClient:
    def __init__(self) -> None:
        payload = (
            b'[{"page":1,"pages":1,"per_page":1,"total":1,'
            b'"lastupdated":"2026-12-01"},'
            b'[{"indicator":{"id":"SP.POP.TOTL","value":"Population, total"},'
            b'"country":{"id":"US","value":"United States"},'
            b'"countryiso3code":"USA","date":"2024","value":340000000,'
            b'"unit":"persons","obs_status":"","decimal":0,"footnote":null}]]'
        )
        self.result = WorldBankResult(
            country_selector="all",
            indicator_codes=("SP.POP.TOTL",),
            pagination={"page": 1, "pages": 1, "per_page": 1, "total": 1},
            provider_metadata={"lastupdated": "2026-12-01"},
            observations=(
                WorldBankObservation(
                    country_code="US",
                    country_iso3="USA",
                    country_name="United States",
                    indicator_code="SP.POP.TOTL",
                    indicator_name="Population, total",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    value=Decimal("340000000"),
                    unit="persons",
                    observation_status=None,
                    decimal_places=0,
                    footnote=None,
                ),
            ),
            raw_pages=(payload,),
            fetched_at=datetime.now(UTC),
        )

    async def fetch_indicator(self, *, country, indicators, date_range=None):
        if country != "all" or indicators != "SP.POP.TOTL":
            raise AssertionError("Unexpected World Bank integration-test request")
        return self.result


class StaticEurostatClient:
    async def fetch_dataset(self, dataset_code, *, filters=None, language="EN"):
        if dataset_code != "ci_nama_gdp" or filters != {} or language != "EN":
            raise AssertionError("Unexpected Eurostat integration-test request")
        payload = (
            b'{"version":"2.0","class":"dataset","label":"CI GDP",'
            b'"id":["geo","time","unit"],"size":[1,1,1],'
            b'"dimension":{"geo":{"category":{"index":{"DE":0},"label":{"DE":"Germany"}}},'
            b'"time":{"category":{"index":{"2024":0}}},'
            b'"unit":{"category":{"index":{"MIO_EUR":0},"label":{"MIO_EUR":"Million euro"}}}},'
            b'"value":[4200.5]}'
        )
        return EurostatResult(
            dataset_code=dataset_code,
            filters=filters or {},
            provider_metadata={"label": "CI GDP", "dimension_ids": ["geo", "time", "unit"]},
            observations=(
                EurostatObservation(
                    dataset_code=dataset_code,
                    indicator_code=f"EUROSTAT:{dataset_code}",
                    indicator_name="CI GDP",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="DE",
                    country_name="Germany",
                    unit="Million euro",
                    value=Decimal("4200.5"),
                    status=None,
                    dimensions=(
                        EurostatDimension(code="geo", value="DE", label="Germany"),
                        EurostatDimension(code="time", value="2024", label=None),
                        EurostatDimension(code="unit", value="MIO_EUR", label="Million euro"),
                    ),
                ),
            ),
            raw_payload=payload,
            fetched_at=datetime.now(UTC),
        )


class StaticCKANCatalogClient:
    async def search(self, endpoint_url, *, query, rows, max_pages):
        if (
            endpoint_url != "https://data.gov.uk/api/3/action/package_search"
            or query != "*:*"
            or rows != 1
            or max_pages != 1
        ):
            raise AssertionError("Unexpected CKAN integration-test request")
        raw_payload = (
            b'{"success":true,"result":{"count":1,"results":['
            b'{"id":"ci-ckan-package-1","name":"ci-statistical-dataset",'
            b'"title":"CI Statistical Dataset","notes":"Synthetic package",'
            b'"metadata_modified":"2026-12-29T12:00:00Z",'
            b'"organization":{"name":"ci-org","title":"CI Organization"},'
            b'"resources":[],"tags":[],"groups":[],"extras":[]}]}}'
        )
        package = {
            "id": "ci-ckan-package-1",
            "name": "ci-statistical-dataset",
            "title": "CI Statistical Dataset",
            "notes": "Synthetic package",
            "metadata_modified": "2026-12-29T12:00:00Z",
            "organization": {"name": "ci-org", "title": "CI Organization"},
            "resources": [],
            "tags": [],
            "groups": [],
            "extras": [],
        }
        return CKANCatalogResult(
            query=query,
            total_count=1,
            pages=(CKANPage(start=0, packages=(package,), raw_payload=raw_payload),),
            has_more=False,
            fetched_at=datetime.now(UTC),
        )



class StaticFREDClient:
    async def fetch_release(self, release_id: int) -> FREDReleaseResult:
        if release_id != 52:
            raise AssertionError("Unexpected FRED integration-test release")
        return FREDReleaseResult(
            release_id=52,
            release_name="CI Employment Situation",
            release_url="https://fred.stlouisfed.org/release?rid=52",
            sources=({"name": "BLS", "url": "https://www.bls.gov/"},),
            series=(
                FREDSeries(
                    series_id="UNRATE",
                    title="Unemployment Rate",
                    frequency="Monthly",
                    units="Percent",
                    seasonal_adjustment="Seasonally Adjusted",
                    last_updated="2026-12-01T12:00:00Z",
                    copyright_id="public domain",
                    notes="Synthetic CI fixture",
                    observations=(
                        FREDObservation(date(2024, 1, 1), Decimal("3.7")),
                    ),
                ),
            ),
            raw_pages=(b'{"synthetic":"fred-release-52"}',),
            fetched_at=datetime(2026, 12, 30, tzinfo=UTC),
        )


class StaticSDMXClient:
    def __init__(self, provider: str, dataflow_id: str) -> None:
        payload = (
            f"provider,dataflow,period,value\\n{provider},{dataflow_id},2024,123.4\\n"
        ).encode()
        self.result = UNDataResult(
            dataflow_id=dataflow_id,
            series_key="A.DE",
            filters={},
            provider_metadata={
                "provider": provider,
                "headers": ["FREQ", "REF_AREA", "TIME_PERIOD"],
            },
            observations=(
                UNDataObservation(
                    dataflow_id=dataflow_id,
                    indicator_code="GDP",
                    indicator_name="Gross domestic product",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="DE",
                    country_name="Germany",
                    unit="Million euro",
                    value=Decimal("123.4"),
                    status=None,
                    dimensions=(
                        UNDataDimension(code="FREQ", value="A", label="Annual"),
                        UNDataDimension(code="REF_AREA", value="DE", label="Germany"),
                        UNDataDimension(code="TIME_PERIOD", value="2024", label=None),
                    ),
                    attributes={},
                ),
            ),
            raw_payload=payload,
            fetched_at=datetime(2026, 12, 30, tzinfo=UTC),
        )

    async def fetch_dataset(self, dataflow_ref, *, series_key, start_period=None, end_period=None):
        if dataflow_ref != self.result.dataflow_id or series_key != "A.DE":
            raise AssertionError("Unexpected OECD integration-test request")
        return self.result

    async def fetch_dataflow(self, dataflow_id, *, series_key, start_period=None, end_period=None):
        if dataflow_id != self.result.dataflow_id or series_key != "A.DE":
            raise AssertionError("Unexpected UNdata integration-test request")
        return self.result


class StaticIMFClient:
    async def fetch_data(self, agency, dataflow_id, *, series_key, **kwargs):
        if agency != "IMF.STA" or dataflow_id != "CPI" or series_key != "USA.CPI._T.IX.M":
            raise AssertionError("Unexpected IMF integration-test request")
        message = {
            "data": {
                "structures": [{
                    "dimensions": {
                        "dataSet": [],
                        "series": [
                            {"id": "COUNTRY", "keyPosition": 0, "values": [{"id": "USA"}]},
                            {"id": "INDEX_TYPE", "keyPosition": 1, "values": [{"id": "CPI"}]},
                            {"id": "COICOP_1999", "keyPosition": 2, "values": [{"id": "_T"}]},
                            {"id": "TYPE_OF_TRANSFORMATION", "keyPosition": 3, "values": [{"id": "IX"}]},
                            {"id": "FREQUENCY", "keyPosition": 4, "values": [{"id": "M"}]},
                        ],
                        "observation": [
                            {"id": "TIME_PERIOD", "keyPosition": 5,
                             "values": [{"id": "2024-M01"}]},
                        ],
                    },
                    "measures": {"observation": [
                        {"id": "OBS_VALUE"},
                        {"id": "OBS_UPPER"},
                    ]},
                    "attributes": {
                        "dataSet": [],
                        "series": [],
                        "observation": [],
                    },
                }],
                "dataSets": [{
                    "series": {
                        "0:0:0:0:0": {"observations": {"0": [312.4, 313.4]}},
                    }
                }],
            }
        }
        return IMFDataResult(
            agency=agency,
            dataflow_id=dataflow_id,
            series_key=series_key,
            provider_metadata={},
            data_message=message,
            raw_payload=json.dumps(message, separators=(",", ":")).encode(),
            fetched_at=datetime(2026, 12, 30, tzinfo=UTC),
        )


async def run_check() -> None:
    engine = get_ingestion_engine()
    ingestion_repository = PostgresIngestionRepository(engine)
    endpoint = ingestion_repository.get_enabled_endpoint(STATISTICS_ENDPOINT_ID)
    if endpoint.format != "worldbank_json" or endpoint.policy_version_id is None:
        raise AssertionError("Approved World Bank endpoint was not resolved")

    SourceScheduler(engine).enqueue_due_endpoints(source_ids=(APPROVED_SOURCE_ID,))
    with engine.connect() as connection:
        scheduled = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.processing_jobs
                WHERE job_type = 'fetch_source' AND object_id = :endpoint_id
                """
            ),
            {"endpoint_id": STATISTICS_ENDPOINT_ID},
        ).scalar_one()
    if scheduled != 1:
        raise AssertionError("World Bank REST endpoint was not scheduled exactly once")

    with TemporaryDirectory(prefix="satory-statistics-ci-") as temp_root:
        object_store = FileObjectStore(Path(temp_root))
        service = WorldBankIngestionService(
            ingestion_repository,
            PostgresStatisticsRepository(engine),
            object_store,
            StaticWorldBankClient(),
        )
        first = await service.fetch_endpoint(STATISTICS_ENDPOINT_ID)
        second = await service.fetch_endpoint(STATISTICS_ENDPOINT_ID)

    if first.observations_saved != 1 or first.duplicate_snapshot:
        raise AssertionError(f"Unexpected first World Bank persist result: {first}")
    if second.observations_saved != 0 or not second.duplicate_snapshot:
        raise AssertionError(f"Repeated snapshot was not idempotent: {second}")

    with engine.connect() as connection:
        dataset_count = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.datasets
                WHERE source_id = :source_id AND external_code = 'WDI-CI'
                """
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).scalar_one()
        version_count = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.dataset_versions dv
                JOIN osint.datasets d ON d.id = dv.dataset_id
                WHERE d.source_id = :source_id AND d.external_code = 'WDI-CI'
                """
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).scalar_one()
        observation_count = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.observations o
                JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                JOIN osint.datasets d ON d.id = dv.dataset_id
                WHERE d.source_id = :source_id AND d.external_code = 'WDI-CI'
                """
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).scalar_one()
        dimension_count = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.observation_dimensions od
                JOIN osint.observations o ON o.id = od.observation_id
                JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                JOIN osint.datasets d ON d.id = dv.dataset_id
                WHERE d.source_id = :source_id AND d.external_code = 'WDI-CI'
                """
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).scalar_one()
        fetch_statuses = connection.execute(
            text(
                """
                SELECT array_agg(status ORDER BY started_at)
                FROM osint.fetch_runs
                WHERE endpoint_id = :endpoint_id
                """
            ),
            {"endpoint_id": STATISTICS_ENDPOINT_ID},
        ).scalar_one()

    if (dataset_count, version_count, observation_count, dimension_count) != (1, 1, 1, 3):
        raise AssertionError(
            "Unexpected statistical persistence counts: "
            f"datasets={dataset_count}, versions={version_count}, "
            f"observations={observation_count}, dimensions={dimension_count}"
        )
    if fetch_statuses != ["succeeded", "succeeded"]:
        raise AssertionError(f"World Bank fetch runs did not finish successfully: {fetch_statuses}")

    eurostat_endpoint = ingestion_repository.get_enabled_endpoint(EUROSTAT_ENDPOINT_ID)
    if (
        eurostat_endpoint.format != "eurostat_jsonstat"
        or eurostat_endpoint.policy_version_id is None
    ):
        raise AssertionError("Approved Eurostat endpoint was not resolved")
    SourceScheduler(engine).enqueue_due_endpoints(source_ids=(APPROVED_SOURCE_ID,))
    with engine.connect() as connection:
        eurostat_scheduled = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.processing_jobs
                WHERE job_type = 'fetch_source' AND object_id = :endpoint_id
                """
            ),
            {"endpoint_id": EUROSTAT_ENDPOINT_ID},
        ).scalar_one()
    if eurostat_scheduled != 1:
        raise AssertionError("Eurostat endpoint was not scheduled exactly once")

    with TemporaryDirectory(prefix="satory-eurostat-ci-") as temp_root:
        eurostat_service = EurostatIngestionService(
            ingestion_repository,
            PostgresStatisticsRepository(engine),
            FileObjectStore(Path(temp_root)),
            StaticEurostatClient(),
        )
        eurostat_first = await eurostat_service.fetch_endpoint(EUROSTAT_ENDPOINT_ID)
        eurostat_second = await eurostat_service.fetch_endpoint(EUROSTAT_ENDPOINT_ID)
    if eurostat_first.observations_saved != 1 or eurostat_first.duplicate_snapshot:
        raise AssertionError(f"Unexpected first Eurostat persist result: {eurostat_first}")
    if eurostat_second.observations_saved != 0 or not eurostat_second.duplicate_snapshot:
        raise AssertionError(f"Repeated Eurostat snapshot was not idempotent: {eurostat_second}")

    with engine.connect() as connection:
        eurostat_counts = connection.execute(
            text(
                """
                SELECT
                    (SELECT count(*) FROM osint.datasets
                     WHERE source_id = :source_id AND external_code = 'ci_nama_gdp'),
                    (SELECT count(*) FROM osint.dataset_versions dv
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'ci_nama_gdp'),
                    (SELECT count(*) FROM osint.observations o
                     JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'ci_nama_gdp'),
                    (SELECT count(*) FROM osint.observation_dimensions od
                     JOIN osint.observations o ON o.id = od.observation_id
                     JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'ci_nama_gdp')
                """
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).one()
    if tuple(eurostat_counts) != (1, 1, 1, 3):
        raise AssertionError(f"Unexpected Eurostat persistence counts: {tuple(eurostat_counts)}")
    with engine.connect() as connection:
        eurostat_fetch_statuses = connection.execute(
            text(
                """
                SELECT array_agg(status ORDER BY started_at)
                FROM osint.fetch_runs
                WHERE endpoint_id = :endpoint_id
                """
            ),
            {"endpoint_id": EUROSTAT_ENDPOINT_ID},
        ).scalar_one()
    if eurostat_fetch_statuses != ["succeeded", "succeeded"]:
        raise AssertionError(
            f"Eurostat fetch runs did not finish successfully: {eurostat_fetch_statuses}"
        )

    ckan_endpoint = ingestion_repository.get_enabled_endpoint(CKAN_ENDPOINT_ID)
    if ckan_endpoint.format != "ckan_catalog_json" or ckan_endpoint.policy_version_id is None:
        raise AssertionError("Approved CKAN endpoint was not resolved")
    SourceScheduler(engine).enqueue_due_endpoints(source_ids=(APPROVED_SOURCE_ID,))
    with engine.connect() as connection:
        ckan_scheduled = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.processing_jobs
                WHERE job_type = 'fetch_source' AND object_id = :endpoint_id
                """
            ),
            {"endpoint_id": CKAN_ENDPOINT_ID},
        ).scalar_one()
    if ckan_scheduled != 1:
        raise AssertionError("CKAN endpoint was not scheduled exactly once")

    with TemporaryDirectory(prefix="satory-ckan-ci-") as temp_root:
        ckan_service = CKANCatalogIngestionService(
            ingestion_repository,
            PostgresCatalogRepository(engine),
            FileObjectStore(Path(temp_root)),
            StaticCKANCatalogClient(),
        )
        ckan_first = await ckan_service.fetch_endpoint(CKAN_ENDPOINT_ID)
        ckan_second = await ckan_service.fetch_endpoint(CKAN_ENDPOINT_ID)
    if ckan_first.datasets_saved != 1 or ckan_first.duplicate_versions:
        raise AssertionError(f"Unexpected first CKAN persist result: {ckan_first}")
    if ckan_second.datasets_saved != 0 or ckan_second.duplicate_versions != 1:
        raise AssertionError(f"Repeated CKAN package was not idempotent: {ckan_second}")

    with engine.connect() as connection:
        ckan_dataset_count = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.datasets
                WHERE source_id = :source_id AND external_code = 'ci-ckan-package-1'
                """
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).scalar_one()
        ckan_version_count = connection.execute(
            text(
                """
                SELECT count(*) FROM osint.dataset_versions dv
                JOIN osint.datasets d ON d.id = dv.dataset_id
                WHERE d.source_id = :source_id
                  AND d.external_code = 'ci-ckan-package-1'
                """
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).scalar_one()
    if (ckan_dataset_count, ckan_version_count) != (1, 1):
        raise AssertionError(
            "Unexpected CKAN persistence counts: "
            f"datasets={ckan_dataset_count}, versions={ckan_version_count}"
        )

    fred_endpoint = ingestion_repository.get_enabled_endpoint(FRED_ENDPOINT_ID)
    if fred_endpoint.format != "fred_v2_release_json" or fred_endpoint.policy_version_id is None:
        raise AssertionError("Approved FRED endpoint was not resolved")
    if fred_endpoint.config.get("release_id") != 52:
        raise AssertionError("FRED release selector was not loaded")
    SourceScheduler(engine).enqueue_due_endpoints(source_ids=(APPROVED_SOURCE_ID,))
    with engine.connect() as connection:
        fred_scheduled = connection.execute(
            text(
                """SELECT count(*) FROM osint.processing_jobs
                   WHERE job_type = 'fetch_source' AND object_id = :endpoint_id"""
            ),
            {"endpoint_id": FRED_ENDPOINT_ID},
        ).scalar_one()
    if fred_scheduled != 1:
        raise AssertionError("FRED endpoint was not scheduled exactly once")

    with TemporaryDirectory(prefix="satory-fred-ci-") as temp_root:
        fred_service = FREDIngestionService(
            ingestion_repository,
            PostgresStatisticsRepository(engine),
            FileObjectStore(Path(temp_root)),
            "a" * 32,
            StaticFREDClient(),
        )
        fred_first = await fred_service.fetch_endpoint(FRED_ENDPOINT_ID)
        fred_second = await fred_service.fetch_endpoint(FRED_ENDPOINT_ID)
    if fred_first.observations_saved != 1 or fred_first.duplicate_snapshot:
        raise AssertionError(f"Unexpected first FRED persist result: {fred_first}")
    if fred_second.observations_saved != 0 or not fred_second.duplicate_snapshot:
        raise AssertionError(f"Repeated FRED snapshot was not idempotent: {fred_second}")
    with engine.connect() as connection:
        fred_counts = connection.execute(
            text(
                """SELECT
                    (SELECT count(*) FROM osint.datasets
                     WHERE source_id = :source_id AND external_code = 'FRED_RELEASE:52'),
                    (SELECT count(*) FROM osint.dataset_versions dv
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'FRED_RELEASE:52'),
                    (SELECT count(*) FROM osint.observations o
                     JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'FRED_RELEASE:52'),
                    (SELECT count(*) FROM osint.observation_dimensions od
                     JOIN osint.observations o ON o.id = od.observation_id
                     JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'FRED_RELEASE:52')"""
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).one()
    if tuple(fred_counts) != (1, 1, 1, 6):
        raise AssertionError(f"Unexpected FRED persistence counts: {tuple(fred_counts)}")

    for endpoint_id, expected_format, provider, dataflow_id in (
        (OECD_ENDPOINT_ID, "oecd_sdmx_csv", "OECD", "OECD.CI,DSD_TEST,1.0"),
        (UNDATA_ENDPOINT_ID, "undata_sdmx_csv", "UNdata", "CI.TEST"),
    ):
        endpoint = ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.format != expected_format or endpoint.policy_version_id is None:
            raise AssertionError(f"Approved {provider} endpoint was not resolved")
        if endpoint.config.get("series_key") != "A.DE":
            raise AssertionError(f"{provider} endpoint series selector was not loaded")
        SourceScheduler(engine).enqueue_due_endpoints(source_ids=(APPROVED_SOURCE_ID,))
        with engine.connect() as connection:
            scheduled = connection.execute(
                text(
                    """
                    SELECT count(*) FROM osint.processing_jobs
                    WHERE job_type = 'fetch_source' AND object_id = :endpoint_id
                    """
                ),
                {"endpoint_id": endpoint_id},
            ).scalar_one()
        if scheduled != 1:
            raise AssertionError(f"{provider} endpoint was not scheduled exactly once")

        with TemporaryDirectory(prefix=f"satory-{provider.lower()}-ci-") as temp_root:
            statistics_repository = PostgresStatisticsRepository(engine)
            client = StaticSDMXClient(provider, dataflow_id)
            if provider == "OECD":
                service = OECDIngestionService(
                    ingestion_repository,
                    statistics_repository,
                    FileObjectStore(Path(temp_root)),
                    client,
                )
            else:
                service = UNDataIngestionService(
                    ingestion_repository,
                    statistics_repository,
                    FileObjectStore(Path(temp_root)),
                    client,
                )
            first = await service.fetch_endpoint(endpoint_id)
            second = await service.fetch_endpoint(endpoint_id)
        if first.observations_saved != 1 or first.duplicate_snapshot:
            raise AssertionError(f"Unexpected first {provider} persistence result: {first}")
        if second.observations_saved != 0 or not second.duplicate_snapshot:
            raise AssertionError(f"Repeated {provider} snapshot was not idempotent: {second}")
        with engine.connect() as connection:
            counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.datasets
                         WHERE source_id = :source_id AND external_code = :code),
                        (SELECT count(*) FROM osint.dataset_versions dv
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id AND d.external_code = :code),
                        (SELECT count(*) FROM osint.observations o
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id AND d.external_code = :code),
                        (SELECT count(*) FROM osint.observation_dimensions od
                         JOIN osint.observations o ON o.id = od.observation_id
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id AND d.external_code = :code)
                    """
                ),
                {"source_id": APPROVED_SOURCE_ID, "code": dataflow_id},
            ).one()
        if tuple(counts) != (1, 1, 1, 3):
            raise AssertionError(f"Unexpected {provider} persistence counts: {tuple(counts)}")

    imf_endpoint = ingestion_repository.get_enabled_endpoint(IMF_ENDPOINT_ID)
    if imf_endpoint.format != "imf_sdmx3_json" or imf_endpoint.policy_version_id is None:
        raise AssertionError("Approved IMF endpoint was not resolved")
    if imf_endpoint.config.get("series_key") != "USA.CPI._T.IX.M":
        raise AssertionError("IMF series selector was not loaded")
    SourceScheduler(engine).enqueue_due_endpoints(source_ids=(APPROVED_SOURCE_ID,))
    with engine.connect() as connection:
        imf_scheduled = connection.execute(
            text(
                """SELECT count(*) FROM osint.processing_jobs
                   WHERE job_type = 'fetch_source' AND object_id = :endpoint_id"""
            ),
            {"endpoint_id": IMF_ENDPOINT_ID},
        ).scalar_one()
    if imf_scheduled != 1:
        raise AssertionError("IMF endpoint was not scheduled exactly once")

    with TemporaryDirectory(prefix="satory-imf-ci-") as temp_root:
        imf_service = IMFIngestionService(
            ingestion_repository,
            PostgresStatisticsRepository(engine),
            FileObjectStore(Path(temp_root)),
            StaticIMFClient(),
        )
        imf_first = await imf_service.fetch_endpoint(IMF_ENDPOINT_ID)
        imf_second = await imf_service.fetch_endpoint(IMF_ENDPOINT_ID)
    if imf_first.observations_saved != 2 or imf_first.duplicate_snapshot:
        raise AssertionError(f"Unexpected first IMF persist result: {imf_first}")
    if imf_second.observations_saved != 0 or not imf_second.duplicate_snapshot:
        raise AssertionError(f"Repeated IMF snapshot was not idempotent: {imf_second}")
    with engine.connect() as connection:
        imf_counts = connection.execute(
            text(
                """SELECT
                    (SELECT count(*) FROM osint.datasets
                     WHERE source_id = :source_id AND external_code = 'IMF.STA:CPI'),
                    (SELECT count(*) FROM osint.dataset_versions dv
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'IMF.STA:CPI'),
                    (SELECT count(*) FROM osint.observations o
                     JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'IMF.STA:CPI'),
                    (SELECT count(*) FROM osint.observation_dimensions od
                     JOIN osint.observations o ON o.id = od.observation_id
                     JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                     JOIN osint.datasets d ON d.id = dv.dataset_id
                     WHERE d.source_id = :source_id AND d.external_code = 'IMF.STA:CPI')"""
            ),
            {"source_id": APPROVED_SOURCE_ID},
        ).one()
    if tuple(imf_counts) != (1, 1, 2, 14):
        raise AssertionError(f"Unexpected IMF persistence counts: {tuple(imf_counts)}")

    engine.dispose()
    print(
        "Statistics/catalog integration passed: World Bank, Eurostat, FRED, CKAN, "
        "OECD, UNdata and IMF; duplicate snapshots skipped."
    )


if __name__ == "__main__":
    asyncio.run(run_check())
