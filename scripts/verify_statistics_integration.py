import asyncio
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
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.scheduler import SourceScheduler
from satory.ingestion.storage import FileObjectStore
from satory.statistics import WorldBankObservation, WorldBankResult
from satory.statistics_repository import PostgresStatisticsRepository
from satory.statistics_service import WorldBankIngestionService

APPROVED_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000120")
STATISTICS_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000124")
CKAN_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000125")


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

    engine.dispose()
    print(
        "Statistics/catalog integration passed: World Bank observation + 3 dimensions, "
        "CKAN package + immutable version; duplicate snapshots skipped."
    )


if __name__ == "__main__":
    asyncio.run(run_check())
