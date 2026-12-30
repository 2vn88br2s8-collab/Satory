import argparse
import asyncio
import logging
from uuid import uuid4

import httpx

from satory.catalog_repository import PostgresCatalogRepository
from satory.ckan import CKANCatalogClient
from satory.ckan_service import CKANCatalogIngestionService
from satory.core.config import get_settings
from satory.db import get_ingestion_engine
from satory.eurostat import EurostatStatisticsClient
from satory.eurostat_service import EurostatIngestionService
from satory.faostat import FAOSTATDataClient
from satory.faostat_service import FAOSTATIngestionService
from satory.fred import FREDClient
from satory.fred_service import FREDIngestionService
from satory.ilostat import ILOSTATDataClient
from satory.ilostat_service import ILOSTATIngestionService
from satory.imf_service import IMFIngestionService
from satory.ingestion.article_fetcher import PolicyAwareArticleFetcher
from satory.ingestion.article_processing import ArticleFetchService
from satory.ingestion.embeddings import EmbeddingService, HttpEmbeddingProvider
from satory.ingestion.extraction import DocumentExtractionService
from satory.ingestion.geo_events import GeoEventMaterializer
from satory.ingestion.geojson import MultiSourceAdapter
from satory.ingestion.jobs import ProcessingJobQueue
from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.scheduler import SourceScheduler
from satory.ingestion.service import RSSIngestionService
from satory.ingestion.storage import create_object_store
from satory.oecd import OECDStatisticsClient
from satory.oecd_service import OECDIngestionService
from satory.search import BGE_M3_MODEL_KEY
from satory.statistics import WorldBankIndicatorsClient
from satory.statistics_repository import PostgresStatisticsRepository
from satory.statistics_service import WorldBankIngestionService
from satory.undata import UNDataClient
from satory.undata_service import UNDataIngestionService

logger = logging.getLogger("satory.worker")


async def dispatch_source_endpoint(
    endpoint_format: str,
    endpoint_id,
    *,
    services: dict[str, object],
    fallback_service,
) -> None:
    """Route one approved source endpoint to its provider ingestion service."""
    service = services.get(endpoint_format, fallback_service)
    await service.fetch_endpoint(endpoint_id)


async def run_worker(*, poll_seconds: int = 5) -> None:
    settings = get_settings()
    engine = get_ingestion_engine()
    queue = ProcessingJobQueue(engine)
    scheduler = SourceScheduler(engine)
    repository = PostgresIngestionRepository(engine)
    extraction = DocumentExtractionService(engine)
    geo_event_service = GeoEventMaterializer(engine)
    worker_id = f"satory-worker-{uuid4().hex[:12]}"

    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as client:
        object_store = create_object_store(settings)
        embedding_service = None
        if settings.embedding_endpoint:
            if (
                settings.embedding_model_key != BGE_M3_MODEL_KEY
                or settings.embedding_dimension != 1024
            ):
                raise RuntimeError(
                    "Worker embedding settings do not match the BGE-M3 vector index"
                )
            embedding_provider = HttpEmbeddingProvider(
                client,
                settings.embedding_endpoint,
                model_key=settings.embedding_model_key,
                dimension=settings.embedding_dimension,
                api_key=settings.embedding_api_key,
            )
            embedding_service = EmbeddingService(engine, embedding_provider)
        service = RSSIngestionService(
            repository,
            MultiSourceAdapter(client),
            object_store,
        )
        statistics_repository = PostgresStatisticsRepository(engine)
        eurostat_service = EurostatIngestionService(
            repository,
            statistics_repository,
            object_store,
            EurostatStatisticsClient(client=client),
        )
        fred_service = FREDIngestionService(
            repository,
            statistics_repository,
            object_store,
            settings.fred_api_token,
            FREDClient(settings.fred_api_token, client=client),
        )
        oecd_service = OECDIngestionService(
            repository,
            statistics_repository,
            object_store,
            OECDStatisticsClient(client=client),
        )
        undata_service = UNDataIngestionService(
            repository,
            statistics_repository,
            object_store,
            UNDataClient(client=client),
        )
        faostat_service = FAOSTATIngestionService(
            repository,
            statistics_repository,
            object_store,
            settings.faostat_api_token.get_secret_value()
            if settings.faostat_api_token else None,
            FAOSTATDataClient(client=client),
        )
        ilostat_service = ILOSTATIngestionService(
            repository,
            statistics_repository,
            object_store,
            ILOSTATDataClient(client=client),
        )
        imf_service = IMFIngestionService(
            repository,
            statistics_repository,
            object_store,
        )
        world_bank_service = WorldBankIngestionService(
            repository,
            statistics_repository,
            object_store,
            WorldBankIndicatorsClient(client=client),
        )
        ckan_service = CKANCatalogIngestionService(
            repository,
            PostgresCatalogRepository(engine),
            object_store,
            CKANCatalogClient(client=client),
        )
        article_service = ArticleFetchService(
            repository, object_store, PolicyAwareArticleFetcher()
        )
        logger.info("Worker started: %s", worker_id)
        while True:
            queue.recover_expired(lease_seconds=300)
            scheduler.recover_stale_fetch_runs(stale_after_seconds=900)
            scheduler.enqueue_due_endpoints(limit=100)
            if embedding_service is not None:
                embedding_service.enqueue_missing(limit=100)

            job = queue.claim_one(
                worker_id,
                job_types=(
                    "fetch_source",
                    "extract_document",
                    "fetch_article",
                    "materialize_geo_event",
                ),
            )
            if job is None and embedding_service is not None:
                embedding_jobs = queue.claim_many(
                    worker_id,
                    job_types=("embed_chunk",),
                    limit=settings.embedding_batch_size,
                )
                if embedding_jobs:
                    try:
                        await embedding_service.process_chunks(
                            [embedding_job.object_id for embedding_job in embedding_jobs]
                        )
                    except Exception as exc:
                        for embedding_job in embedding_jobs:
                            queue.fail(
                                embedding_job.id,
                                worker_id,
                                str(exc),
                                retry_delay_seconds=60,
                                retry=True,
                            )
                        logger.exception("Embedding batch failed")
                    else:
                        for embedding_job in embedding_jobs:
                            if not queue.complete(embedding_job.id, worker_id):
                                logger.warning(
                                    "Worker lost ownership before completing embedding job %s",
                                    embedding_job.id,
                                )
                    continue
            if job is None:
                await asyncio.sleep(max(1, poll_seconds))
                continue

            try:
                if job.job_type == "fetch_source":
                    endpoint = repository.get_enabled_endpoint(job.object_id)
                    await dispatch_source_endpoint(
                        endpoint.format,
                        job.object_id,
                        services={
                            "eurostat_jsonstat": eurostat_service,
                            "fred_v2_release_json": fred_service,
                            "oecd_sdmx_csv": oecd_service,
                            "undata_sdmx_csv": undata_service,
                            "imf_sdmx3_json": imf_service,
                            "ilostat_sdmx_csv": ilostat_service,
                            "faostat_csv": faostat_service,
                            "worldbank_json": world_bank_service,
                            "ckan_catalog_json": ckan_service,
                        },
                        fallback_service=service,
                    )
                elif job.job_type == "extract_document":
                    extraction.process_version(job.object_id)
                elif job.job_type == "fetch_article":
                    await article_service.process_version(job.object_id)
                elif job.job_type == "materialize_geo_event":
                    geo_event_service.process_version(job.object_id)
            except PermissionError as exc:
                status = queue.fail(
                    job.id, worker_id, str(exc), retry=False
                )
                logger.warning(
                    "Policy denied article job %s (queue_status=%s): %s",
                    job.id, status, exc,
                )
            except SourceFetchError as exc:
                status = queue.fail(
                    job.id,
                    worker_id,
                    str(exc),
                    retry_delay_seconds=60,
                    retry=exc.retryable,
                )
                logger.warning(
                    "Fetch job %s failed (retryable=%s, queue_status=%s): %s",
                    job.id,
                    exc.retryable,
                    status,
                    exc,
                )
            except Exception as exc:
                status = queue.fail(
                    job.id,
                    worker_id,
                    str(exc),
                    retry_delay_seconds=60,
                    retry=True,
                )
                logger.exception("Fetch job %s failed (queue_status=%s)", job.id, status)
            else:
                if not queue.complete(job.id, worker_id):
                    logger.warning("Worker lost ownership before completing job %s", job.id)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Satory source ingestion worker.")
    parser.add_argument("--poll-seconds", type=int, default=5)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker(poll_seconds=args.poll_seconds))


if __name__ == "__main__":
    main()
