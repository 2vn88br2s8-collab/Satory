import asyncio
import hashlib
import json
from dataclasses import replace
import tempfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import text

from satory.db import get_ingestion_engine
from satory.ckan import CKANCatalogResult, CKANPage
from satory.ckan_service import CKANCatalogIngestionService
from satory.catalog_repository import PostgresCatalogRepository
from satory.fred import FREDObservation, FREDReleaseResult, FREDSeries
from satory.fred_service import FREDIngestionService
from satory.eurostat import EurostatDimension, EurostatObservation, EurostatResult
from satory.eurostat_service import EurostatIngestionService
from satory.undata import UNDataDimension, UNDataObservation, UNDataResult
from satory.undata_service import UNDataIngestionService
from satory.oecd_service import OECDIngestionService
from satory.ingestion.article_fetcher import ExtractedArticle
from satory.ingestion.article_processing import ArticleFetchService
from satory.ingestion.embeddings import EmbeddingService
from satory.ingestion.extraction import DocumentExtractionService
from satory.ingestion.geo_events import GeoEventMaterializer
from satory.ingestion.geojson import MultiSourceAdapter
from satory.ingestion.jobs import ProcessingJobQueue
from satory.ingestion.models import FeedItem, FetchResult
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.scheduler import SourceScheduler
from satory.ingestion.rss import RSSAdapter
from satory.ingestion.service import RSSIngestionService
from satory.map import PostgresMapService
from satory.search import BGE_M3_MODEL_KEY, PostgresSearchService
from satory.ingestion.storage import FileObjectStore
from satory.statistics import WorldBankObservation, WorldBankResult
from satory.statistics_repository import PostgresStatisticsRepository
from satory.statistics_service import WorldBankIngestionService

SOURCE_ID = UUID("00000000-0000-4000-8000-000000000100")
ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000101")
GEOJSON_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000141")
NWS_GEOJSON_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000143")
APPROVED_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000120")
APPROVED_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000121")
STALE_POLICY_VERSION_ID = UUID("00000000-0000-4000-8000-000000000122")
APPROVED_POLICY_VERSION_ID = UUID("00000000-0000-4000-8000-000000000123")
WORLD_BANK_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000160")
WORLD_BANK_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000161")
EUROSTAT_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000170")
EUROSTAT_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000171")
UNDATA_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000180")
UNDATA_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000181")
OECD_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000190")
OECD_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000191")
FRED_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000200")
FRED_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000201")
CKAN_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000220")
CKAN_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000221")

FEED_XML = b"""<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <title>Satory CI feed</title>
    <language>en</language>
    <item>
      <guid>satory-ci-item-1</guid>
      <title>Integration test event</title>
      <link>https://ci.invalid/events/1</link>
      <pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate>
      <description>Persistent ingestion integration test.</description>
    </item>
  </channel>
</rss>
"""


class StaticArticleFetcher:
    """Deterministic article fetcher for PostgreSQL integration tests."""

    async def fetch(self, url, policy):
        if not policy.allow_full_text_storage or url != "https://article.ci.invalid/events/2":
            raise AssertionError("Integration fetcher received an unapproved request")
        raw_html = (
            b"<html><body><article>"
            b"Full article text persisted with exact source provenance."
            b"</article></body></html>"
        )
        return ExtractedArticle(
            canonical_url=url,
            text="Full article text persisted with exact source provenance.",
            content_type="text/html",
            sha256=hashlib.sha256(raw_html).hexdigest(),
            fetched_at=datetime.now(UTC).isoformat(),
            raw_html=raw_html,
        )



class StaticCKANClient:
    """Deterministic CKAN package_search response for database integration tests."""

    def __init__(self, result: CKANCatalogResult) -> None:
        self._result = result

    async def search(self, endpoint_url, *, query, rows=50, max_pages=None):
        if (
            "data.gov.uk/api/3/action/package_search" not in endpoint_url
            or query != "statistics"
            or rows != 10
            or max_pages != 2
        ):
            raise AssertionError("CKAN client received unexpected endpoint config")
        return self._result


class StaticFREDClient:
    """Deterministic FRED API v2 release response for database integration tests."""

    def __init__(self, result: FREDReleaseResult) -> None:
        self._result = result

    async def fetch_release(self, release_id):
        if release_id != 18:
            raise AssertionError("FRED client received unexpected release ID")
        return self._result


class StaticOECDClient:
    """Deterministic OECD SDMX CSV response for database integration tests."""

    def __init__(self, result: UNDataResult) -> None:
        self._result = result

    async def fetch_dataset(
        self, dataflow_ref, *, series_key, start_period=None, end_period=None
    ):
        if (
            dataflow_ref != "OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0"
            or series_key != "A.DE+FR.."
            or start_period != "2020"
            or end_period != "2024"
        ):
            raise AssertionError("OECD client received unexpected endpoint config")
        return self._result


class StaticUNDataClient:
    """Deterministic UNdata CSV response for database integration tests."""

    def __init__(self, result: UNDataResult) -> None:
        self._result = result

    async def fetch_dataflow(
        self, dataflow_id, *, series_key, start_period=None, end_period=None
    ):
        if (
            dataflow_id != "UNSD,DF_TEST,1.0"
            or series_key != "A.DE+FR.SP.POP.TOTL.PS"
            or start_period != "2020"
            or end_period != "2024"
        ):
            raise AssertionError("UNdata client received unexpected endpoint config")
        return self._result


class StaticEurostatClient:
    """Deterministic Eurostat JSON-stat response for database integration tests."""

    def __init__(self, result: EurostatResult) -> None:
        self._result = result

    async def fetch_dataset(self, dataset_code, *, filters=None, language="EN"):
        if dataset_code != "nama_10_gdp" or filters != {"geo": "DE", "time": "2024"}:
            raise AssertionError("Eurostat client received unexpected endpoint config")
        return self._result


class StaticWorldBankClient:
    """Deterministic World Bank response for database integration tests."""

    def __init__(self, result: WorldBankResult) -> None:
        self._result = result

    async def fetch_indicator(self, *, country, indicators, date_range=None):
        if country != "all" or indicators != "SP.POP.TOTL":
            raise AssertionError("World Bank client received unexpected endpoint config")
        return self._result


class StaticEmbeddingProvider:
    """Deterministic vector provider for database integration tests."""

    model_key = BGE_M3_MODEL_KEY
    dimension = 1024

    async def embed(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]


async def run_check() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        geojson_events = {
            "/geo.json": (
                "satory-ci-earthquake-1",
                "https://ci.invalid/earthquakes/satory-ci-earthquake-1",
                [30.5234, 50.4501, 10.0],
            ),
            "/earthquakes/feed/v1.0/summary/all_hour.geojson": (
                "usgs-ci-all-hour",
                "https://ci.invalid/usgs/usgs-ci-all-hour",
                [-117.5, 35.5, 8.0],
            ),
            "/earthquakes/feed/v1.0/summary/significant_day.geojson": (
                "usgs-ci-significant-day",
                "https://ci.invalid/usgs/usgs-ci-significant-day",
                [-118.0, 36.0, 9.0],
            ),
            "/earthquakes/feed/v1.0/summary/4.5_day.geojson": (
                "usgs-ci-magnitude-45",
                "https://ci.invalid/usgs/usgs-ci-magnitude-45",
                [-116.5, 34.5, 7.0],
            ),
        }
        if request.url.path == "/alerts/active":
            alert_payload = {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "id": "https://api.weather.gov/alerts/CI.TEST.1",
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [[
                                [-101.0, 39.0],
                                [-99.0, 39.0],
                                [-99.0, 41.0],
                                [-101.0, 41.0],
                                [-101.0, 39.0],
                            ]],
                        },
                        "properties": {
                            "id": "https://api.weather.gov/alerts/CI.TEST.1",
                            "event": "Tornado Warning",
                            "headline": "Synthetic NWS tornado warning",
                            "description": "Synthetic CI alert area only.",
                            "areaDesc": "Test County, KS",
                            "severity": "Severe",
                            "urgency": "Immediate",
                            "certainty": "Observed",
                            "status": "Actual",
                            "messageType": "Alert",
                            "sent": "2026-12-29T10:00:00-06:00",
                            "effective": "2026-12-29T10:00:00-06:00",
                            "onset": "2026-12-29T10:05:00-06:00",
                            "expires": "2026-12-29T10:30:00-06:00",
                        },
                    },
                    {
                        "type": "Feature",
                        "id": "https://api.weather.gov/alerts/CI.TEST.2",
                        "geometry": {
                            "type": "MultiPolygon",
                            "coordinates": [
                                [[
                                    [-103.0, 39.0],
                                    [-102.0, 39.0],
                                    [-102.0, 40.0],
                                    [-103.0, 40.0],
                                    [-103.0, 39.0],
                                ]],
                                [[
                                    [-97.0, 39.0],
                                    [-96.0, 39.0],
                                    [-96.0, 40.0],
                                    [-97.0, 40.0],
                                    [-97.0, 39.0],
                                ]],
                            ],
                        },
                        "properties": {
                            "id": "https://api.weather.gov/alerts/CI.TEST.2",
                            "event": "Flood Warning",
                            "headline": "Synthetic NWS flood warning",
                            "description": "Synthetic multi-area alert fixture.",
                            "areaDesc": "Two test counties, KS",
                            "severity": "Moderate",
                            "urgency": "Expected",
                            "certainty": "Likely",
                            "status": "Actual",
                            "messageType": "Alert",
                            "sent": "2026-12-29T08:00:00-06:00",
                            "effective": "2026-12-29T08:00:00-06:00",
                            "onset": "2026-12-29T09:00:00-06:00",
                            "expires": "2026-12-29T10:00:00-06:00",
                        },
                    },
                ],
            }
            return httpx.Response(
                200,
                content=json.dumps(alert_payload).encode("utf-8"),
                headers={"Content-Type": "application/geo+json"},
                request=request,
            )
        if request.url.path in geojson_events:
            event_id, event_url, coordinates = geojson_events[request.url.path]
            geojson_payload = {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "id": event_id,
                        "geometry": {"type": "Point", "coordinates": coordinates},
                        "properties": {
                            "url": event_url,
                            "title": f"Satory CI earthquake {event_id}",
                            "place": "Synthetic integration-test location",
                            "time": 1798542000000,
                            "mag": 4.6,
                            "magType": "ml",
                            "type": "earthquake",
                            "status": "reviewed",
                        },
                    }
                ],
            }
            return httpx.Response(
                200,
                content=json.dumps(geojson_payload).encode("utf-8"),
                headers={"Content-Type": "application/geo+json"},
                request=request,
            )
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                content=FEED_XML,
                headers={
                    "Content-Type": "application/rss+xml",
                    "ETag": '"satory-ci-etag"',
                    "Last-Modified": "Tue, 29 Dec 2026 10:00:00 GMT",
                },
                request=request,
            )
        if request.headers.get("If-None-Match") != '"satory-ci-etag"':
            raise AssertionError("Worker did not send the stored ETag")
        return httpx.Response(
            304,
            headers={"ETag": '"satory-ci-etag"'},
            request=request,
        )

    engine = get_ingestion_engine()
    repository = PostgresIngestionRepository(engine)
    reviewed_endpoint = repository.get_enabled_endpoint(ENDPOINT_ID)
    if reviewed_endpoint.policy_version_id is None:
        raise AssertionError("Current reviewed policy version was not exposed")
    if reviewed_endpoint.allow_full_text_storage:
        raise AssertionError("Full-text retrieval must remain disabled by default")
    if reviewed_endpoint.allowed_content_hosts:
        raise AssertionError("Disabled full-text policy must not expose approved hosts")
    if reviewed_endpoint.robots_policy != "not_applicable":
        raise AssertionError("Reviewed robots policy was not exposed")

    with tempfile.TemporaryDirectory(prefix="satory-ingestion-ci-") as temp_root:
        object_store = FileObjectStore(Path(temp_root))
        scheduler = SourceScheduler(engine)
        if scheduler.enqueue_due_endpoints(source_ids=(SOURCE_ID,)) != 1:
            raise AssertionError("Due reviewed source endpoint was not scheduled")
        if scheduler.enqueue_due_endpoints(source_ids=(SOURCE_ID,)) != 0:
            raise AssertionError("Scheduler enqueued a duplicate job in the same interval")

        queue = ProcessingJobQueue(engine)
        worker_id = "satory-ci-worker"
        fetch_job = queue.claim_one(worker_id, job_types=("fetch_source",))
        if fetch_job is None or fetch_job.object_id != ENDPOINT_ID:
            raise AssertionError(f"Unexpected scheduled fetch job: {fetch_job}")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            service = RSSIngestionService(repository, RSSAdapter(client), object_store)
            first = await service.fetch_endpoint(fetch_job.object_id)
            if not queue.complete(fetch_job.id, worker_id):
                raise AssertionError("Fetch worker could not complete the scheduled job")
            if scheduler.enqueue_due_endpoints(source_ids=(SOURCE_ID,)) != 0:
                raise AssertionError("Recently fetched source was scheduled too early")
            second = await service.fetch_endpoint(ENDPOINT_ID)

        assert first.status == "succeeded"
        assert first.items_seen == 1
        assert first.items_saved == 1
        assert first.raw_storage_uri is not None
        assert second.status == "not_modified"
        assert second.items_seen == 0
        assert calls == 2

        with engine.connect() as connection:
            counts = connection.execute(
                text(
                    """
                    SELECT
                        (
                            SELECT count(*)
                            FROM osint.fetch_runs
                            WHERE source_id = :source_id
                        ) AS fetch_runs,
                        (
                            SELECT count(*)
                            FROM osint.raw_objects
                            WHERE source_id = :source_id
                        ) AS raw_objects,
                        (
                            SELECT count(*)
                            FROM osint.documents
                            WHERE source_id = :source_id
                        ) AS documents,
                        (
                            SELECT count(*)
                            FROM osint.document_versions AS dv
                            JOIN osint.documents AS d ON d.id = dv.document_id
                            WHERE d.source_id = :source_id
                        ) AS document_versions,
                        (
                            SELECT count(*)
                            FROM osint.processing_jobs AS pj
                            JOIN osint.document_versions AS dv ON dv.id = pj.object_id
                            JOIN osint.documents AS d ON d.id = dv.document_id
                            WHERE d.source_id = :source_id
                              AND pj.job_type = 'extract_document'
                        ) AS extraction_jobs,
                        (
                            SELECT count(*)
                            FROM osint.processing_jobs AS pj
                            JOIN osint.document_versions AS dv ON dv.id = pj.object_id
                            JOIN osint.documents AS d ON d.id = dv.document_id
                            WHERE d.source_id = :source_id
                              AND pj.job_type = 'fetch_article'
                        ) AS article_fetch_jobs
                    """
                ),
                {"source_id": SOURCE_ID},
            ).mappings().one()
            endpoint_config = connection.execute(
                text("SELECT config FROM osint.source_endpoints WHERE id = :endpoint_id"),
                {"endpoint_id": ENDPOINT_ID},
            ).scalar_one()
            retention = connection.execute(
                text(
                    """
                    SELECT fetched_at, retention_until
                    FROM osint.raw_objects
                    WHERE source_id = :source_id
                    """
                ),
                {"source_id": SOURCE_ID},
            ).mappings().one()

        expected = {
            "fetch_runs": 2,
            "raw_objects": 1,
            "documents": 1,
            "document_versions": 1,
            "extraction_jobs": 1,
            "article_fetch_jobs": 0,
        }
        actual = {key: counts[key] for key in expected}
        if actual != expected:
            raise AssertionError(f"Unexpected ingestion persistence counts: {actual}")
        if endpoint_config.get("etag") != '"satory-ci-etag"':
            raise AssertionError("ETag validator was not persisted")
        if retention["retention_until"] is None:
            raise AssertionError("Source retention policy was not applied to the raw object")
        if retention["retention_until"] <= retention["fetched_at"]:
            raise AssertionError("Raw object retention deadline is invalid")
        if not first.raw_storage_uri.startswith("file://"):
            raise AssertionError("Raw feed object was not stored in the file object store")

        queue = ProcessingJobQueue(engine)
        worker_id = "satory-ci-worker"
        job = queue.claim_one(worker_id)
        if job is None or job.job_type != "extract_document" or job.attempts != 1:
            raise AssertionError(f"Unexpected first queue claim: {job}")
        retry_status = queue.fail(
            job.id,
            worker_id,
            "simulated transient error",
            retry_delay_seconds=0,
        )
        if retry_status != "queued":
            raise AssertionError("Transient job failure was not returned to the queue")

        retry = queue.claim_one(worker_id)
        if retry is None or retry.id != job.id or retry.attempts != 2:
            raise AssertionError(f"Unexpected retry claim: {retry}")

        if not queue.renew_lease(retry.id, worker_id):
            raise AssertionError("Worker could not renew its job lease")

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE osint.processing_jobs
                    SET started_at = now() - interval '10 minutes'
                    WHERE id = :job_id
                    """
                ),
                {"job_id": retry.id},
            )
        if queue.recover_expired(lease_seconds=60) != 1:
            raise AssertionError("Expired worker lease was not recovered")

        final_claim = queue.claim_one(worker_id)
        if final_claim is None or final_claim.attempts != 3:
            raise AssertionError(f"Unexpected post-recovery claim: {final_claim}")
        extraction = DocumentExtractionService(engine)
        chunk_count = extraction.process_version(final_claim.object_id)
        if chunk_count < 1:
            raise AssertionError("Feed title/summary was not converted into a searchable chunk")
        if not queue.complete(final_claim.id, worker_id):
            raise AssertionError("Worker could not complete its claimed job")

        usgs_endpoint_ids = (
            UUID("00000000-0000-4000-8000-000000000205"),
            UUID("00000000-0000-4000-8000-000000000209"),
            UUID("00000000-0000-4000-8000-000000000210"),
        )
        geo_document_urls = (
            "https://ci.invalid/earthquakes/satory-ci-earthquake-1",
            "https://ci.invalid/usgs/usgs-ci-all-hour",
            "https://ci.invalid/usgs/usgs-ci-significant-day",
            "https://ci.invalid/usgs/usgs-ci-magnitude-45",
            "https://api.weather.gov/alerts/CI.TEST.1",
            "https://api.weather.gov/alerts/CI.TEST.2",
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            geojson_service = RSSIngestionService(
                repository, MultiSourceAdapter(client, pin_dns=False), object_store
            )
            for endpoint_id in (GEOJSON_ENDPOINT_ID, *usgs_endpoint_ids, NWS_GEOJSON_ENDPOINT_ID):
                geojson_result = await geojson_service.fetch_endpoint(endpoint_id)
                expected_items = 2 if endpoint_id == NWS_GEOJSON_ENDPOINT_ID else 1
                if geojson_result.items_saved != expected_items:
                    raise AssertionError(
                        f"GeoJSON endpoint {endpoint_id} saved {geojson_result.items_saved}; "
                        f"expected {expected_items}"
                    )

        materializer = GeoEventMaterializer(engine)
        expected_versions: dict[str, UUID] = {}
        for document_url in geo_document_urls:
            with engine.connect() as connection:
                expected_versions[document_url] = connection.execute(
                    text(
                        """
                        SELECT dv.id
                        FROM osint.document_versions AS dv
                        JOIN osint.documents AS d ON d.id = dv.document_id
                        WHERE d.canonical_url = :canonical_url
                        """
                    ),
                    {"canonical_url": document_url},
                ).scalar_one()

        claimed_geo_jobs = queue.claim_many(
            worker_id,
            job_types=("materialize_geo_event",),
            limit=len(geo_document_urls),
        )
        jobs_by_version = {str(job.object_id): job for job in claimed_geo_jobs}
        if set(jobs_by_version) != {str(version_id) for version_id in expected_versions.values()}:
            raise AssertionError(
                "GeoJSON materialization jobs do not match all ingested document versions"
            )

        for document_url, version_id in expected_versions.items():
            geo_event_job = jobs_by_version[str(version_id)]
            if not materializer.process_version(geo_event_job.object_id):
                raise AssertionError(
                    f"GeoJSON geometry was not materialized for {document_url}"
                )
            if not queue.complete(geo_event_job.id, worker_id):
                raise AssertionError("Could not complete GeoJSON materialization job")

        with engine.connect() as connection:
            map_result = PostgresMapService().events(
                connection,
                west=-119,
                south=33,
                east=33,
                north=52,
                limit=20,
            )
        map_features = map_result["features"]
        if len(map_features) != 6:
            raise AssertionError("Map query did not return four point events and two NWS alert areas")
        point_features = [
            feature for feature in map_features
            if feature["geometry"]["type"] == "Point"
        ]
        alert_features = [
            feature for feature in map_features
            if feature["geometry"]["type"] in {"Polygon", "MultiPolygon"}
        ]
        if len(point_features) != 4 or len(alert_features) != 2:
            raise AssertionError("Map query did not preserve point and alert-area geometries")
        if any(
            feature["properties"]["event_type"] != "earthquake"
            for feature in point_features
        ):
            raise AssertionError("Earthquake map event type was not preserved")
        alerts_by_url = {
            feature["properties"]["source_url"]: feature for feature in alert_features
        }
        tornado_alert = alerts_by_url["https://api.weather.gov/alerts/CI.TEST.1"]
        flood_alert = alerts_by_url["https://api.weather.gov/alerts/CI.TEST.2"]
        if tornado_alert["geometry"]["type"] != "Polygon":
            raise AssertionError("NWS Polygon geometry was not preserved")
        if flood_alert["geometry"]["type"] != "MultiPolygon":
            raise AssertionError("NWS MultiPolygon geometry was not preserved")
        if any(
            feature["properties"]["location_role"] != "affected_area"
            for feature in alert_features
        ):
            raise AssertionError("NWS alert areas were not classified as affected areas")
        if tornado_alert["properties"]["event_type"] != "Tornado Warning":
            raise AssertionError("NWS alert event type was not preserved")
        if tornado_alert["properties"]["occurred_from"] != datetime(
            2026, 12, 29, 16, 5, tzinfo=UTC
        ):
            raise AssertionError("NWS alert onset was not preserved")
        if tornado_alert["properties"]["occurred_to"] != datetime(
            2026, 12, 29, 16, 30, tzinfo=UTC
        ):
            raise AssertionError("NWS alert expiry was not preserved")
        if tornado_alert["properties"]["alert_severity"] != "Severe":
            raise AssertionError("NWS alert severity was not exposed on the map")
        if tornado_alert["properties"]["alert_urgency"] != "Immediate":
            raise AssertionError("NWS alert urgency was not exposed on the map")
        if flood_alert["properties"]["alert_certainty"] != "Likely":
            raise AssertionError("NWS alert certainty was not exposed on the map")
        map_coordinates = {
            tuple(feature["geometry"]["coordinates"][:2])
            for feature in point_features
        }
        if (30.5234, 50.4501) not in map_coordinates:
            raise AssertionError("Synthetic GeoJSON coordinates were not preserved")
        if not {
            (-117.5, 35.5),
            (-118.0, 36.0),
            (-116.5, 34.5),
        }.issubset(map_coordinates):
            raise AssertionError("USGS feed coordinates were not preserved")

        with engine.connect() as connection:
            final_job_status = connection.execute(
                text("SELECT status FROM osint.processing_jobs WHERE id = :job_id"),
                {"job_id": job.id},
            ).scalar_one()
            extraction_status = connection.execute(
                text(
                    """
                    SELECT extraction_status
                    FROM osint.document_versions
                    WHERE id = :version_id
                    """
                ),
                {"version_id": final_claim.object_id},
            ).scalar_one()
            stored_chunks = connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM osint.document_chunks
                    WHERE document_version_id = :version_id
                    """
                ),
                {"version_id": final_claim.object_id},
            ).scalar_one()
        if final_job_status != "succeeded":
            raise AssertionError(f"Expected succeeded job, got {final_job_status}")
        if extraction_status != "succeeded" or stored_chunks < 1:
            raise AssertionError(
                f"Document extraction failed: status={extraction_status}, chunks={stored_chunks}"
            )

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO osint.processing_jobs (
                        job_type, object_type, object_id, max_attempts,
                        idempotency_key
                    )
                    VALUES (
                        'ci_dead_letter_test',
                        'test',
                        '00000000-0000-4000-8000-000000000199',
                        1,
                        'satory-ci-dead-letter-test'
                    )
                    """
                )
            )
        dead_letter_job = queue.claim_one(
            worker_id, job_types=("ci_dead_letter_test",)
        )
        if dead_letter_job is None or dead_letter_job.job_type != "ci_dead_letter_test":
            raise AssertionError(f"Unexpected dead-letter test claim: {dead_letter_job}")
        if queue.fail(dead_letter_job.id, worker_id, "terminal test error") != "dead_letter":
            raise AssertionError("Exhausted job was not moved to dead_letter")

        approved_endpoint = repository.get_enabled_endpoint(APPROVED_ENDPOINT_ID)
        if not approved_endpoint.allow_full_text_storage:
            raise AssertionError("CI-approved article policy was not exposed")
        if approved_endpoint.policy_version_id != APPROVED_POLICY_VERSION_ID:
            raise AssertionError("Unexpected current article policy version")
        if approved_endpoint.allowed_content_hosts != ("article.ci.invalid",):
            raise AssertionError("CI article host allowlist was not exposed")
        article_item = FeedItem(
            external_id="satory-ci-article-2",
            canonical_url="https://article.ci.invalid/events/2",
            title="Approved article",
            summary="Feed summary before full-text retrieval.",
            published_at=None,
            language="en",
        )
        unapproved_article_item = FeedItem(
            external_id="satory-ci-article-unapproved",
            canonical_url="https://outside.invalid/events/3",
            title="Unapproved host article",
            summary="This URL must not receive an article-fetch job.",
            published_at=None,
            language="en",
        )
        article_result = FetchResult(
            status="succeeded",
            http_status=200,
            fetched_at=datetime.now(UTC),
            items=(article_item, unapproved_article_item),
            raw_payload=b"<rss><channel><title>CI approved article</title></channel></rss>",
            etag=None,
            last_modified=None,
            media_type="application/rss+xml",
        )
        article_fetch_run_id = repository.start_fetch_run(approved_endpoint)
        repository.persist_success(
            approved_endpoint,
            article_fetch_run_id,
            article_result,
            "file://ci-approved-article-fixture",
        )

        with engine.connect() as connection:
            article_row = connection.execute(
                text(
                    """
                    SELECT dv.id, dv.metadata->>'source_policy_version_id' AS policy_version_id
                    FROM osint.document_versions AS dv
                    JOIN osint.documents AS d ON d.id = dv.document_id
                    WHERE d.source_id = :source_id
                      AND d.canonical_url = :canonical_url
                    """
                ),
                {
                    "source_id": APPROVED_SOURCE_ID,
                    "canonical_url": article_item.canonical_url,
                },
            ).mappings().one()
            article_jobs = connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM osint.processing_jobs
                    WHERE job_type = 'fetch_article'
                      AND object_id = :version_id
                    """
                ),
                {"version_id": article_row["id"]},
            ).scalar_one()
        if article_jobs != 1:
            raise AssertionError("Approved exact-host article was not queued exactly once")
        with engine.connect() as connection:
            unapproved_jobs = connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM osint.processing_jobs AS pj
                    JOIN osint.document_versions AS dv ON dv.id = pj.object_id
                    JOIN osint.documents AS d ON d.id = dv.document_id
                    WHERE pj.job_type = 'fetch_article'
                      AND d.source_id = :source_id
                      AND d.canonical_url = :canonical_url
                    """
                ),
                {
                    "source_id": APPROVED_SOURCE_ID,
                    "canonical_url": unapproved_article_item.canonical_url,
                },
            ).scalar_one()
        if unapproved_jobs != 0:
            raise AssertionError("An unapproved article host was queued")
        if article_row["policy_version_id"] != str(approved_endpoint.policy_version_id):
            raise AssertionError("Document version did not retain its source policy version")

        context = repository.get_article_fetch_context(article_row["id"])
        if (
            context.canonical_url != article_item.canonical_url
            or context.allowed_content_hosts != ("article.ci.invalid",)
        ):
            raise AssertionError("Article fetch context did not match the approved policy")

        approved_summary_completed = False
        while True:
            summary_job = queue.claim_one(worker_id, job_types=("extract_document",))
            if summary_job is None:
                break
            if extraction.process_version(summary_job.object_id) < 1:
                raise AssertionError("Article feed summary did not produce a chunk")
            if not queue.complete(summary_job.id, worker_id):
                raise AssertionError("Could not complete article summary extraction")
            if summary_job.object_id == article_row["id"]:
                approved_summary_completed = True
        if not approved_summary_completed:
            raise AssertionError("Approved article summary extraction job was not processed")

        approved_fetch_job = queue.claim_one(worker_id, job_types=("fetch_article",))
        if approved_fetch_job is None or approved_fetch_job.object_id != article_row["id"]:
            raise AssertionError("Approved article-fetch job was not claimable")
        article_service = ArticleFetchService(
            repository, object_store, StaticArticleFetcher()
        )
        if not await article_service.process_version(approved_fetch_job.object_id):
            raise AssertionError("Approved article body was unexpectedly treated as a duplicate")
        if not queue.complete(approved_fetch_job.id, worker_id):
            raise AssertionError("Could not complete approved article-fetch job")

        with engine.connect() as connection:
            article_storage = connection.execute(
                text(
                    """
                    SELECT
                        afr.id AS article_fetch_result_id,
                        afr.extracted_text,
                        afr.content_sha256,
                        ro.storage_uri,
                        ro.sha256 AS raw_sha256,
                        count(dc.id) FILTER (
                            WHERE dc.content_origin = 'article_body'
                        ) AS article_chunks,
                        count(dc.id) FILTER (
                            WHERE dc.content_origin = 'feed_title_summary'
                        ) AS summary_chunks,
                        count(dc.id) FILTER (
                            WHERE dc.content_origin = 'article_body'
                              AND dc.article_fetch_result_id = afr.id
                        ) AS provenance_linked_chunks
                    FROM osint.article_fetch_results AS afr
                    JOIN osint.raw_objects AS ro ON ro.id = afr.raw_object_id
                    LEFT JOIN osint.document_chunks AS dc
                      ON dc.document_version_id = afr.document_version_id
                    WHERE afr.document_version_id = :version_id
                    GROUP BY afr.id, ro.id
                    """
                ),
                {"version_id": article_row["id"]},
            ).mappings().one()
        if article_storage["extracted_text"] != (
            "Full article text persisted with exact source provenance."
        ):
            raise AssertionError("Extracted article text was not persisted exactly")
        if article_storage["content_sha256"] != article_storage["raw_sha256"]:
            raise AssertionError("Article result and raw object hashes do not match")
        if (
            article_storage["article_chunks"] < 1
            or article_storage["summary_chunks"] < 1
            or article_storage["provenance_linked_chunks"]
            != article_storage["article_chunks"]
        ):
            raise AssertionError("Article chunks lost summary separation or fetch provenance")
        if not article_storage["storage_uri"].startswith("file://"):
            raise AssertionError("Article HTML was not persisted to the object store")
        stored_html_path = Path(article_storage["storage_uri"].removeprefix("file://"))
        if not stored_html_path.is_file():
            raise AssertionError("Persisted article HTML object is missing from storage")


        with engine.connect() as connection:
            search_results = PostgresSearchService().search(
                connection, "Full article text", limit=10
            )
        article_version_hits = [
            result
            for result in search_results
            if result["document_version_id"] == article_row["id"]
        ]
        article_hits = [
            result
            for result in article_version_hits
            if result["content_origin"] == "article_body"
        ]
        summary_hits = [
            result
            for result in article_version_hits
            if result["content_origin"] == "feed_title_summary"
        ]
        if not summary_hits or any(result["excerpt"] is not None for result in summary_hits):
            raise AssertionError("Search exposed feed summary without redistribution permission")
        if len(article_hits) != 1:
            with engine.connect() as connection:
                search_diagnostics = connection.execute(
                    text(
                        """
                        SELECT
                            d.status AS document_status,
                            s.status AS source_status,
                            dc.content_origin,
                            to_tsvector('simple'::regconfig, dc.text_content)::text AS vector,
                            websearch_to_tsquery('simple', 'Full article text')::text AS tsquery,
                            to_tsvector('simple'::regconfig, dc.text_content)
                                @@ websearch_to_tsquery('simple', 'Full article text') AS matches
                        FROM osint.document_chunks AS dc
                        JOIN osint.document_versions AS dv ON dv.id = dc.document_version_id
                        JOIN osint.documents AS d ON d.id = dv.document_id
                        JOIN osint.sources AS s ON s.id = d.source_id
                        WHERE dv.id = :version_id
                        """
                    ),
                    {"version_id": article_row["id"]},
                ).mappings().all()
            raise AssertionError(
                "Full-text lexical search did not return the article chunk: "
                f"results={search_results!r}, diagnostics={search_diagnostics!r}"
            )
        if article_hits[0]["content_origin"] != "article_body":
            raise AssertionError("Search result did not identify its article-body origin")
        if article_hits[0]["policy_version_id"] != str(APPROVED_POLICY_VERSION_ID):
            raise AssertionError("Search result lost article policy provenance")
        if article_hits[0]["excerpt"] != (
            "Full article text persisted with exact source provenance."
        ):
            raise AssertionError("Explicit full-text redistribution permission was ignored")
        with engine.connect() as connection:
            restricted_hits = PostgresSearchService().search(
                connection, "Unapproved host article", limit=10
            )
        restricted_article_hits = [
            result
            for result in restricted_hits
            if result["canonical_url"] == unapproved_article_item.canonical_url
        ]
        if not restricted_article_hits or restricted_article_hits[0]["excerpt"] is not None:
            raise AssertionError("Search exposed a summary without redistribution permission")

        embedding_service = EmbeddingService(engine, StaticEmbeddingProvider())
        enqueued_embeddings = embedding_service.enqueue_missing(limit=1000)
        if enqueued_embeddings < 1:
            raise AssertionError("Missing document chunks were not queued for embeddings")
        embedding_jobs = queue.claim_many(
            worker_id, job_types=("embed_chunk",), limit=1000
        )
        embedded_chunks = await embedding_service.process_chunks(
            [embedding_job.object_id for embedding_job in embedding_jobs]
        )
        if embedded_chunks != len(embedding_jobs):
            raise AssertionError("Embedding batch did not persist every claimed vector")
        for embedding_job in embedding_jobs:
            if not queue.complete(embedding_job.id, worker_id):
                raise AssertionError("Could not complete embedding job")
        with engine.connect() as connection:
            embedding_counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.document_chunks) AS chunks,
                        count(*) AS embeddings,
                        count(*) FILTER (
                            WHERE vector_dims(embedding) = 1024
                        ) AS valid_dimensions
                    FROM osint.document_embeddings
                    WHERE model_key = :model_key
                    """
                ),
                {"model_key": BGE_M3_MODEL_KEY},
            ).mappings().one()
            query_vector = [1.0] + [0.0] * 1023
            semantic_results = PostgresSearchService().semantic_search(
                connection, query_vector, limit=50
            )
            hybrid_results = PostgresSearchService().hybrid_search(
                connection, "Full article text", query_vector, limit=50
            )
        if embedding_counts["embeddings"] != embedding_counts["chunks"]:
            raise AssertionError("Not all searchable chunks received embeddings")
        if embedding_counts["valid_dimensions"] != embedding_counts["embeddings"]:
            raise AssertionError("BGE-M3 embedding dimension constraint was not respected")
        semantic_article_hits = [
            result
            for result in semantic_results
            if result["document_version_id"] == article_row["id"]
            and result["content_origin"] == "article_body"
        ]
        hybrid_article_hits = [
            result
            for result in hybrid_results
            if result["document_version_id"] == article_row["id"]
            and result["content_origin"] == "article_body"
        ]
        if not semantic_article_hits or not hybrid_article_hits:
            raise AssertionError("Semantic or hybrid retrieval missed the approved article")

        stale_endpoint = replace(
            approved_endpoint,
            policy_version_id=STALE_POLICY_VERSION_ID,
        )
        stale_item = FeedItem(
            external_id="satory-ci-stale-policy-article",
            canonical_url="https://article.ci.invalid/events/stale",
            title="Stale policy article",
            summary="This queued job references an expired policy version.",
            published_at=None,
            language="en",
        )
        stale_result = FetchResult(
            status="succeeded",
            http_status=200,
            fetched_at=datetime.now(UTC),
            items=(stale_item,),
            raw_payload=b"<rss><channel><title>CI stale policy fixture</title></channel></rss>",
            etag=None,
            last_modified=None,
            media_type="application/rss+xml",
        )
        stale_run_id = repository.start_fetch_run(stale_endpoint)
        repository.persist_success(
            stale_endpoint,
            stale_run_id,
            stale_result,
            "file://ci-stale-policy-fixture",
        )
        with engine.connect() as connection:
            stale_version_id = connection.execute(
                text(
                    """
                    SELECT dv.id
                    FROM osint.document_versions AS dv
                    JOIN osint.documents AS d ON d.id = dv.document_id
                    WHERE d.source_id = :source_id
                      AND d.canonical_url = :canonical_url
                    """
                ),
                {
                    "source_id": APPROVED_SOURCE_ID,
                    "canonical_url": stale_item.canonical_url,
                },
            ).scalar_one()
        try:
            repository.get_article_fetch_context(stale_version_id)
        except PermissionError:
            pass
        else:
            raise AssertionError("A superseded source policy was allowed to fetch an article")

        world_bank_endpoint = repository.get_enabled_endpoint(WORLD_BANK_ENDPOINT_ID)
        world_bank_result = WorldBankResult(
            country_selector="all",
            indicator_codes=("SP.POP.TOTL",),
            pagination={"page": 1, "pages": 1, "per_page": 1000, "total": 2},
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
                    value=Decimal("334914895"),
                    unit="people",
                    observation_status=None,
                    decimal_places=0,
                    footnote=None,
                ),
                WorldBankObservation(
                    country_code="GB",
                    country_iso3="GBR",
                    country_name="United Kingdom",
                    indicator_code="SP.POP.TOTL",
                    indicator_name="Population, total",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    value=None,
                    unit="people",
                    observation_status="F",
                    decimal_places=0,
                    footnote="Synthetic missing/forecast fixture.",
                ),
            ),
            raw_pages=(
                b'{"page":1,"pages":1,"per_page":1000,"total":2}\\n'
                b'{"fixture":"synthetic World Bank observation page"}',
            ),
            fetched_at=datetime.now(UTC),
        )
        statistics_service = WorldBankIngestionService(
            repository,
            PostgresStatisticsRepository(engine),
            object_store,
            StaticWorldBankClient(world_bank_result),
        )
        first_statistics = await statistics_service.fetch_endpoint(WORLD_BANK_ENDPOINT_ID)
        second_statistics = await statistics_service.fetch_endpoint(WORLD_BANK_ENDPOINT_ID)
        if first_statistics.observations_saved != 2 or first_statistics.duplicate_snapshot:
            raise AssertionError("World Bank snapshot did not persist both observations")
        if second_statistics.observations_saved != 0 or not second_statistics.duplicate_snapshot:
            raise AssertionError("Repeated World Bank snapshot was not idempotent")

        with engine.connect() as connection:
            statistics_counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.datasets
                         WHERE source_id = :source_id AND external_code = 'WDI') AS datasets,
                        (SELECT count(*) FROM osint.dataset_versions dv
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS versions,
                        (SELECT count(*) FROM osint.raw_objects
                         WHERE source_id = :source_id) AS raw_objects,
                        (SELECT count(*) FROM osint.observations o
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS observations,
                        (SELECT count(*) FROM osint.observation_dimensions od
                         JOIN osint.observations o ON o.id = od.observation_id
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS dimensions,
                        (SELECT count(*) FROM osint.places
                         WHERE place_type = 'country' AND country_code IN ('US','GB')) AS places
                    """
                ),
                {"source_id": WORLD_BANK_SOURCE_ID},
            ).mappings().one()
            missing_observation = connection.execute(
                text(
                    """
                    SELECT o.value_json, o.quality_flag, o.metadata->>'footnote' AS footnote
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_iso3' = 'GBR'
                    """
                ),
                {"source_id": WORLD_BANK_SOURCE_ID},
            ).mappings().one()
            numeric_observation = connection.execute(
                text(
                    """
                    SELECT o.value_numeric, p.country_code
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    JOIN osint.places p ON p.id = o.place_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_iso3' = 'USA'
                    """
                ),
                {"source_id": WORLD_BANK_SOURCE_ID},
            ).mappings().one()
        expected_statistics = {
            "datasets": 1,
            "versions": 1,
            "raw_objects": 1,
            "observations": 2,
            "dimensions": 6,
            "places": 2,
        }
        if dict(statistics_counts) != expected_statistics:
            raise AssertionError(
                f"Unexpected statistical persistence counts: {dict(statistics_counts)}"
            )
        if missing_observation["value_json"] != {"missing": True}:
            raise AssertionError("Null statistical observation was not preserved as missing")
        if missing_observation["quality_flag"] != "forecast":
            raise AssertionError("World Bank forecast status was not preserved")
        if not missing_observation["footnote"]:
            raise AssertionError("World Bank observation footnote was not preserved")
        if numeric_observation["value_numeric"] != Decimal("334914895"):
            raise AssertionError("World Bank numeric observation was not persisted exactly")
        if numeric_observation["country_code"] != "US":
            raise AssertionError("World Bank country observation was not linked to its place")

        eurostat_endpoint = repository.get_enabled_endpoint(EUROSTAT_ENDPOINT_ID)
        eurostat_dimensions_de = (
            EurostatDimension("freq", "A", "Annual"),
            EurostatDimension("unit", "MIO_EUR", "Million euro"),
            EurostatDimension("geo", "DE", "Germany"),
            EurostatDimension("time", "2024", "2024"),
        )
        eurostat_dimensions_fr = (
            EurostatDimension("freq", "A", "Annual"),
            EurostatDimension("unit", "MIO_EUR", "Million euro"),
            EurostatDimension("geo", "FR", "France"),
            EurostatDimension("time", "2024", "2024"),
        )
        eurostat_result = EurostatResult(
            dataset_code="nama_10_gdp",
            filters={"geo": "DE", "time": "2024"},
            provider_metadata={
                "label": "GDP and main components",
                "source": "ESTAT",
                "updated": "2026-12-29T11:00:00+0100",
                "dimension_ids": ["freq", "unit", "geo", "time"],
                "dimension_sizes": [1, 1, 2, 1],
                "total_cells": 2,
                "returned_observations": 2,
            },
            observations=(
                EurostatObservation(
                    dataset_code="nama_10_gdp",
                    indicator_code="EUROSTAT:nama_10_gdp",
                    indicator_name="GDP and main components",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="DE",
                    country_name="Germany",
                    unit="Million euro",
                    value=Decimal("4200.5"),
                    status="p",
                    dimensions=eurostat_dimensions_de,
                ),
                EurostatObservation(
                    dataset_code="nama_10_gdp",
                    indicator_code="EUROSTAT:nama_10_gdp",
                    indicator_name="GDP and main components",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="FR",
                    country_name="France",
                    unit="Million euro",
                    value=None,
                    status="m",
                    dimensions=eurostat_dimensions_fr,
                ),
            ),
            raw_payload=b'{"version":"2.0","class":"dataset","synthetic":true}',
            fetched_at=datetime.now(UTC),
        )
        eurostat_service = EurostatIngestionService(
            repository,
            PostgresStatisticsRepository(engine),
            object_store,
            StaticEurostatClient(eurostat_result),
        )
        first_eurostat = await eurostat_service.fetch_endpoint(EUROSTAT_ENDPOINT_ID)
        second_eurostat = await eurostat_service.fetch_endpoint(EUROSTAT_ENDPOINT_ID)
        if first_eurostat.observations_saved != 2 or first_eurostat.duplicate_snapshot:
            raise AssertionError("Eurostat snapshot did not persist both observations")
        if second_eurostat.observations_saved != 0 or not second_eurostat.duplicate_snapshot:
            raise AssertionError("Repeated Eurostat snapshot was not idempotent")

        with engine.connect() as connection:
            eurostat_counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.datasets
                         WHERE source_id = :source_id AND external_code = 'nama_10_gdp') AS datasets,
                        (SELECT count(*) FROM osint.dataset_versions dv
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS versions,
                        (SELECT count(*) FROM osint.raw_objects
                         WHERE source_id = :source_id) AS raw_objects,
                        (SELECT count(*) FROM osint.observations o
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS observations,
                        (SELECT count(*) FROM osint.observation_dimensions od
                         JOIN osint.observations o ON o.id = od.observation_id
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS dimensions,
                        (SELECT count(*) FROM osint.places
                         WHERE place_type = 'country' AND country_code IN ('DE','FR')) AS places
                    """
                ),
                {"source_id": EUROSTAT_SOURCE_ID},
            ).mappings().one()
            missing_eurostat = connection.execute(
                text(
                    """
                    SELECT o.value_json, o.quality_flag, o.metadata->>'status' AS status
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_code' = 'FR'
                    """
                ),
                {"source_id": EUROSTAT_SOURCE_ID},
            ).mappings().one()
            provisional_eurostat = connection.execute(
                text(
                    """
                    SELECT o.value_numeric, o.quality_flag, p.country_code
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    JOIN osint.places p ON p.id = o.place_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_code' = 'DE'
                    """
                ),
                {"source_id": EUROSTAT_SOURCE_ID},
            ).mappings().one()
        expected_eurostat = {
            "datasets": 1,
            "versions": 1,
            "raw_objects": 1,
            "observations": 2,
            "dimensions": 8,
            "places": 2,
        }
        if dict(eurostat_counts) != expected_eurostat:
            raise AssertionError(
                f"Unexpected Eurostat persistence counts: {dict(eurostat_counts)}"
            )
        if missing_eurostat["value_json"] != {"missing": True}:
            raise AssertionError("Eurostat missing observation was not preserved")
        if missing_eurostat["quality_flag"] != "missing" or missing_eurostat["status"] != "m":
            raise AssertionError("Eurostat missing status was not preserved")
        if provisional_eurostat["value_numeric"] != Decimal("4200.5"):
            raise AssertionError("Eurostat numeric observation was not persisted")
        if provisional_eurostat["quality_flag"] != "provisional":
            raise AssertionError("Eurostat provisional status was not preserved")
        if provisional_eurostat["country_code"] != "DE":
            raise AssertionError("Eurostat country observation was not linked to its place")

        undata_endpoint = repository.get_enabled_endpoint(UNDATA_ENDPOINT_ID)
        undata_dimensions_de = (
            UNDataDimension("FREQ", "A", "Annual"),
            UNDataDimension("REF_AREA", "DE", "Germany"),
            UNDataDimension("INDICATOR", "SP.POP.TOTL", "Population, total"),
            UNDataDimension("UNIT_MEASURE", "PS", "Persons"),
            UNDataDimension("TIME_PERIOD", "2024", "2024"),
        )
        undata_dimensions_fr = (
            UNDataDimension("FREQ", "A", "Annual"),
            UNDataDimension("REF_AREA", "FR", "France"),
            UNDataDimension("INDICATOR", "SP.POP.TOTL", "Population, total"),
            UNDataDimension("UNIT_MEASURE", "PS", "Persons"),
            UNDataDimension("TIME_PERIOD", "2024", "2024"),
        )
        undata_result = UNDataResult(
            dataflow_id="UNSD,DF_TEST,1.0",
            series_key="A.DE+FR.SP.POP.TOTL.PS",
            filters={"startPeriod": "2020", "endPeriod": "2024"},
            provider_metadata={
                "provider": "UNdata",
                "dataflow_id": "UNSD,DF_TEST,1.0",
                "series_key": "A.DE+FR.SP.POP.TOTL.PS",
                "headers": [
                    "FREQ", "REF_AREA", "INDICATOR", "UNIT_MEASURE",
                    "TIME_PERIOD", "OBS_VALUE", "OBS_STATUS",
                ],
                "returned_observations": 2,
            },
            observations=(
                UNDataObservation(
                    dataflow_id="UNSD,DF_TEST,1.0",
                    indicator_code="SP.POP.TOTL",
                    indicator_name="Population, total",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="DE",
                    country_name="Germany",
                    unit="PS",
                    value=Decimal("84000000"),
                    status="p",
                    dimensions=undata_dimensions_de,
                    attributes={"OBS_STATUS": "p", "OBS_COMMENT": "Provisional"},
                ),
                UNDataObservation(
                    dataflow_id="UNSD,DF_TEST,1.0",
                    indicator_code="SP.POP.TOTL",
                    indicator_name="Population, total",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="FR",
                    country_name="France",
                    unit="PS",
                    value=None,
                    status="m",
                    dimensions=undata_dimensions_fr,
                    attributes={"OBS_STATUS": "m", "OBS_COMMENT": "Missing"},
                ),
            ),
            raw_payload=b"FREQ,REF_AREA,OBS_VALUE\\nA,DE,84000000\\nA,FR,\\n",
            fetched_at=datetime.now(UTC),
        )
        undata_service = UNDataIngestionService(
            repository,
            PostgresStatisticsRepository(engine),
            object_store,
            StaticUNDataClient(undata_result),
        )
        first_undata = await undata_service.fetch_endpoint(UNDATA_ENDPOINT_ID)
        second_undata = await undata_service.fetch_endpoint(UNDATA_ENDPOINT_ID)
        if first_undata.observations_saved != 2 or first_undata.duplicate_snapshot:
            raise AssertionError("UNdata snapshot did not persist both observations")
        if second_undata.observations_saved != 0 or not second_undata.duplicate_snapshot:
            raise AssertionError("Repeated UNdata snapshot was not idempotent")

        with engine.connect() as connection:
            undata_counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.datasets
                         WHERE source_id = :source_id AND external_code = 'UNSD,DF_TEST,1.0') AS datasets,
                        (SELECT count(*) FROM osint.dataset_versions dv
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS versions,
                        (SELECT count(*) FROM osint.raw_objects
                         WHERE source_id = :source_id) AS raw_objects,
                        (SELECT count(*) FROM osint.observations o
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS observations,
                        (SELECT count(*) FROM osint.observation_dimensions od
                         JOIN osint.observations o ON o.id = od.observation_id
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS dimensions,
                        (SELECT count(*) FROM osint.places
                         WHERE place_type = 'country' AND country_code IN ('DE','FR')) AS places
                    """
                ),
                {"source_id": UNDATA_SOURCE_ID},
            ).mappings().one()
            missing_undata = connection.execute(
                text(
                    """
                    SELECT o.value_json, o.quality_flag, o.metadata->>'status' AS status,
                           o.metadata->'attributes'->>'OBS_COMMENT' AS comment
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_code' = 'FR'
                    """
                ),
                {"source_id": UNDATA_SOURCE_ID},
            ).mappings().one()
            provisional_undata = connection.execute(
                text(
                    """
                    SELECT o.value_numeric, o.quality_flag, p.country_code
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    JOIN osint.places p ON p.id = o.place_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_code' = 'DE'
                    """
                ),
                {"source_id": UNDATA_SOURCE_ID},
            ).mappings().one()
        expected_undata = {
            "datasets": 1,
            "versions": 1,
            "raw_objects": 1,
            "observations": 2,
            "dimensions": 10,
            "places": 2,
        }
        if dict(undata_counts) != expected_undata:
            raise AssertionError(
                f"Unexpected UNdata persistence counts: {dict(undata_counts)}"
            )
        if missing_undata["value_json"] != {"missing": True}:
            raise AssertionError("UNdata missing observation was not preserved")
        if missing_undata["quality_flag"] != "missing" or missing_undata["status"] != "m":
            raise AssertionError("UNdata missing status was not preserved")
        if missing_undata["comment"] != "Missing":
            raise AssertionError("UNdata observation attributes were not preserved")
        if provisional_undata["value_numeric"] != Decimal("84000000"):
            raise AssertionError("UNdata numeric observation was not persisted")
        if provisional_undata["quality_flag"] != "provisional":
            raise AssertionError("UNdata provisional status was not preserved")
        if provisional_undata["country_code"] != "DE":
            raise AssertionError("UNdata country observation was not linked to its place")

        oecd_endpoint = repository.get_enabled_endpoint(OECD_ENDPOINT_ID)
        oecd_dimensions_de = (
            UNDataDimension("FREQ", "A", "Annual"),
            UNDataDimension("REF_AREA", "DE", "Germany"),
            UNDataDimension("MEASURE", "GDP", "Gross domestic product"),
            UNDataDimension("UNIT_MEASURE", "MIO_EUR", "Million euro"),
            UNDataDimension("TIME_PERIOD", "2024", "2024"),
        )
        oecd_dimensions_fr = (
            UNDataDimension("FREQ", "A", "Annual"),
            UNDataDimension("REF_AREA", "FR", "France"),
            UNDataDimension("MEASURE", "GDP", "Gross domestic product"),
            UNDataDimension("UNIT_MEASURE", "MIO_EUR", "Million euro"),
            UNDataDimension("TIME_PERIOD", "2024", "2024"),
        )
        oecd_result = UNDataResult(
            dataflow_id="OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0",
            series_key="A.DE+FR..",
            filters={
                "startPeriod": "2020",
                "endPeriod": "2024",
                "dimensionAtObservation": "AllDimensions",
            },
            provider_metadata={
                "provider": "OECD",
                "dataflow_id": "OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0",
                "series_key": "A.DE+FR..",
                "headers": [
                    "FREQ", "REF_AREA", "MEASURE", "UNIT_MEASURE",
                    "TIME_PERIOD", "OBS_VALUE", "OBS_STATUS",
                ],
                "returned_observations": 2,
            },
            observations=(
                UNDataObservation(
                    dataflow_id="OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0",
                    indicator_code="GDP",
                    indicator_name="Gross domestic product",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="DE",
                    country_name="Germany",
                    unit="Million euro",
                    value=Decimal("4200000.25"),
                    status="p",
                    dimensions=oecd_dimensions_de,
                    attributes={"OBS_STATUS": "p"},
                ),
                UNDataObservation(
                    dataflow_id="OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0",
                    indicator_code="GDP",
                    indicator_name="Gross domestic product",
                    period_label="2024",
                    period_start=date(2024, 1, 1),
                    period_end=date(2024, 12, 31),
                    country_code="FR",
                    country_name="France",
                    unit="Million euro",
                    value=None,
                    status="m",
                    dimensions=oecd_dimensions_fr,
                    attributes={"OBS_STATUS": "m"},
                ),
            ),
            raw_payload=b"FREQ,REF_AREA,OBS_VALUE\\nA,DE,4200000.25\\nA,FR,\\n",
            fetched_at=datetime.now(UTC),
        )
        oecd_service = OECDIngestionService(
            repository,
            PostgresStatisticsRepository(engine),
            object_store,
            StaticOECDClient(oecd_result),
        )
        first_oecd = await oecd_service.fetch_endpoint(OECD_ENDPOINT_ID)
        second_oecd = await oecd_service.fetch_endpoint(OECD_ENDPOINT_ID)
        if first_oecd.observations_saved != 2 or first_oecd.duplicate_snapshot:
            raise AssertionError("OECD snapshot did not persist both observations")
        if second_oecd.observations_saved != 0 or not second_oecd.duplicate_snapshot:
            raise AssertionError("Repeated OECD snapshot was not idempotent")

        with engine.connect() as connection:
            oecd_counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.datasets
                         WHERE source_id = :source_id) AS datasets,
                        (SELECT count(*) FROM osint.dataset_versions dv
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS versions,
                        (SELECT count(*) FROM osint.raw_objects
                         WHERE source_id = :source_id) AS raw_objects,
                        (SELECT count(*) FROM osint.observations o
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS observations,
                        (SELECT count(*) FROM osint.observation_dimensions od
                         JOIN osint.observations o ON o.id = od.observation_id
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS dimensions,
                        (SELECT count(*) FROM osint.places
                         WHERE place_type = 'country' AND country_code IN ('DE','FR')) AS places
                    """
                ),
                {"source_id": OECD_SOURCE_ID},
            ).mappings().one()
            missing_oecd = connection.execute(
                text(
                    """
                    SELECT o.value_json, o.quality_flag, o.metadata->>'provider' AS provider
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_code' = 'FR'
                    """
                ),
                {"source_id": OECD_SOURCE_ID},
            ).mappings().one()
            provisional_oecd = connection.execute(
                text(
                    """
                    SELECT o.value_numeric, o.quality_flag, p.country_code, i.code
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    JOIN osint.places p ON p.id = o.place_id
                    JOIN osint.indicators i ON i.id = o.indicator_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'country_code' = 'DE'
                    """
                ),
                {"source_id": OECD_SOURCE_ID},
            ).mappings().one()
        expected_oecd = {
            "datasets": 1,
            "versions": 1,
            "raw_objects": 1,
            "observations": 2,
            "dimensions": 10,
            "places": 2,
        }
        if dict(oecd_counts) != expected_oecd:
            raise AssertionError(f"Unexpected OECD persistence counts: {dict(oecd_counts)}")
        if missing_oecd["value_json"] != {"missing": True}:
            raise AssertionError("OECD missing observation was not preserved")
        if missing_oecd["quality_flag"] != "missing" or missing_oecd["provider"] != "OECD":
            raise AssertionError("OECD missing status/provider was not preserved")
        if provisional_oecd["value_numeric"] != Decimal("4200000.25"):
            raise AssertionError("OECD numeric observation was not persisted")
        if provisional_oecd["quality_flag"] != "provisional":
            raise AssertionError("OECD provisional status was not preserved")
        if provisional_oecd["country_code"] != "DE":
            raise AssertionError("OECD country observation was not linked to its place")
        if not provisional_oecd["code"].startswith("OECD:"):
            raise AssertionError("OECD indicator was not namespaced by provider")

        fred_endpoint = repository.get_enabled_endpoint(FRED_ENDPOINT_ID)
        fred_result = FREDReleaseResult(
            release_id=18,
            release_name="Synthetic FRED release",
            release_url="https://fred.stlouisfed.org/release?rid=18",
            sources=(
                {
                    "name": "Board of Governors of the Federal Reserve System",
                    "url": "https://www.federalreserve.gov/",
                },
            ),
            series=(
                FREDSeries(
                    series_id="UNRATE",
                    title="Civilian Unemployment Rate",
                    frequency="Monthly",
                    units="Percent",
                    seasonal_adjustment="Seasonally Adjusted",
                    last_updated="2026-12-01T12:00:00Z",
                    copyright_id="public domain: citation requested",
                    notes="Synthetic CI fixture",
                    observations=(
                        FREDObservation(date(2024, 1, 1), Decimal("3.7")),
                        FREDObservation(date(2024, 2, 1), None),
                    ),
                ),
            ),
            raw_pages=(
                b'{"release":{"release_id":18},"series":[{"series_id":"UNRATE"}]}',
                b'{"has_more":false,"series":[{"series_id":"UNRATE"}]}',
            ),
            fetched_at=datetime.now(UTC),
        )
        fred_service = FREDIngestionService(
            repository,
            PostgresStatisticsRepository(engine),
            object_store,
            "a" * 32,
            StaticFREDClient(fred_result),
        )
        first_fred = await fred_service.fetch_endpoint(FRED_ENDPOINT_ID)
        second_fred = await fred_service.fetch_endpoint(FRED_ENDPOINT_ID)
        if first_fred.observations_saved != 2 or first_fred.duplicate_snapshot:
            raise AssertionError("FRED snapshot did not persist both observations")
        if second_fred.observations_saved != 0 or not second_fred.duplicate_snapshot:
            raise AssertionError("Repeated FRED snapshot was not idempotent")

        with engine.connect() as connection:
            fred_counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.datasets
                         WHERE source_id = :source_id
                           AND external_code = 'FRED_RELEASE:18') AS datasets,
                        (SELECT count(*) FROM osint.dataset_versions dv
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS versions,
                        (SELECT count(*) FROM osint.raw_objects
                         WHERE source_id = :source_id
                           AND media_type = 'application/x-ndjson') AS raw_objects,
                        (SELECT count(*) FROM osint.observations o
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS observations,
                        (SELECT count(*) FROM osint.observation_dimensions od
                         JOIN osint.observations o ON o.id = od.observation_id
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS dimensions
                    """
                ),
                {"source_id": FRED_SOURCE_ID},
            ).mappings().one()
            missing_fred = connection.execute(
                text(
                    """
                    SELECT o.value_json, o.quality_flag, o.metadata->'attributes'->>'copyright_id' AS copyright_id
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'period_label' = '2024-02-01'
                    """
                ),
                {"source_id": FRED_SOURCE_ID},
            ).mappings().one()
            numeric_fred = connection.execute(
                text(
                    """
                    SELECT o.value_numeric, o.quality_flag, o.unit, o.period_end,
                           i.code, d.publisher
                    FROM osint.observations o
                    JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                    JOIN osint.datasets d ON d.id = dv.dataset_id
                    JOIN osint.indicators i ON i.id = o.indicator_id
                    WHERE d.source_id = :source_id
                      AND o.metadata->>'period_label' = '2024-01-01'
                    """
                ),
                {"source_id": FRED_SOURCE_ID},
            ).mappings().one()
        expected_fred = {
            "datasets": 1,
            "versions": 1,
            "raw_objects": 1,
            "observations": 2,
            "dimensions": 12,
        }
        if dict(fred_counts) != expected_fred:
            raise AssertionError(f"Unexpected FRED persistence counts: {dict(fred_counts)}")
        if missing_fred["value_json"] != {"missing": True}:
            raise AssertionError("FRED missing observation was not preserved")
        if missing_fred["quality_flag"] != "missing":
            raise AssertionError("FRED missing quality flag was not preserved")
        if missing_fred["copyright_id"] != "public domain: citation requested":
            raise AssertionError("FRED series copyright metadata was not preserved")
        if numeric_fred["value_numeric"] != Decimal("3.7"):
            raise AssertionError("FRED exact numeric value was not persisted")
        if numeric_fred["quality_flag"] != "unknown":
            raise AssertionError("FRED numeric quality flag is unexpected")
        if numeric_fred["unit"] != "Percent":
            raise AssertionError("FRED units were not preserved")
        if numeric_fred["period_end"] != datetime(2024, 1, 31, 23, 59, 59, 999999, tzinfo=UTC):
            raise AssertionError("FRED monthly period end was not materialized")
        if not numeric_fred["code"].startswith("FRED:"):
            raise AssertionError("FRED indicator was not namespaced by provider")
        if numeric_fred["publisher"] != "Federal Reserve Bank of St. Louis":
            raise AssertionError("FRED publisher was not preserved")

        with engine.connect() as connection:
            ckan_seed_state = connection.execute(
                text(
                    """
                    SELECT
                        se.id AS endpoint_id,
                        se.is_enabled,
                        se.access_method,
                        se.format,
                        source.status AS source_status,
                        policy.id AS policy_id,
                        policy.robots_policy,
                        policy.retention_policy->>'allow_raw_feed_storage' AS allow_raw
                    FROM osint.source_endpoints se
                    JOIN osint.sources source ON source.id = se.source_id
                    LEFT JOIN osint.source_policy_versions policy
                      ON policy.source_id = source.id
                     AND policy.reviewed_at IS NOT NULL
                     AND policy.recorded_to IS NULL
                     AND policy.valid_from <= now()
                     AND (policy.valid_to IS NULL OR policy.valid_to > now())
                    WHERE se.id = :endpoint_id
                    """
                ),
                {"endpoint_id": CKAN_ENDPOINT_ID},
            ).mappings().first()
        if ckan_seed_state is None:
            raise AssertionError("CI CKAN endpoint seed row is missing")
        if (
            not ckan_seed_state["is_enabled"]
            or ckan_seed_state["source_status"] != "active"
            or ckan_seed_state["policy_id"] is None
            or ckan_seed_state["robots_policy"] not in {"allow", "not_applicable"}
            or ckan_seed_state["allow_raw"] != "true"
        ):
            raise AssertionError(f"CI CKAN endpoint policy is not eligible: {dict(ckan_seed_state)}")
        ckan_endpoint = repository.get_enabled_endpoint(CKAN_ENDPOINT_ID)
        ckan_packages = (
            {
                "id": "ci-population-dataset",
                "name": "population-statistics",
                "title": "Population Statistics",
                "notes": "Synthetic population metadata",
                "license_id": "ogl",
                "license_title": "Open Government Licence",
                "metadata_created": "2026-01-01T00:00:00Z",
                "metadata_modified": "2026-12-01T00:00:00Z",
                "organization": {
                    "name": "national-statistics",
                    "title": "National Statistics Office",
                },
                "resources": [
                    {
                        "id": "population-csv",
                        "format": "CSV",
                        "url": "https://data.gov.uk/resources/population.csv",
                    }
                ],
                "tags": [{"name": "population"}, {"name": "statistics"}],
                "groups": [{"name": "demography"}],
                "extras": [{"key": "theme", "value": "demography"}],
            },
            {
                "id": "ci-gdp-dataset",
                "name": "gdp-statistics",
                "title": "GDP Statistics",
                "notes": "Synthetic GDP metadata",
                "license_id": "ogl",
                "license_title": "Open Government Licence",
                "metadata_created": "2026-01-02T00:00:00Z",
                "metadata_modified": "2026-12-02T00:00:00Z",
                "organization": {
                    "name": "national-statistics",
                    "title": "National Statistics Office",
                },
                "resources": [
                    {
                        "id": "gdp-csv",
                        "format": "CSV",
                        "url": "https://data.gov.uk/resources/gdp.csv",
                    }
                ],
                "tags": [{"name": "economy"}],
                "groups": [],
                "extras": [],
            },
        )
        ckan_result = CKANCatalogResult(
            query="statistics",
            total_count=2,
            pages=(
                CKANPage(
                    start=0,
                    packages=ckan_packages,
                    raw_payload=b'{"success":true,"result":{"count":2,"results":[{"id":"ci-population-dataset"},{"id":"ci-gdp-dataset"}]}}',
                ),
            ),
            has_more=False,
            fetched_at=datetime.now(UTC),
        )
        ckan_service = CKANCatalogIngestionService(
            repository,
            PostgresCatalogRepository(engine),
            object_store,
            StaticCKANClient(ckan_result),
        )
        first_ckan = await ckan_service.fetch_endpoint(CKAN_ENDPOINT_ID)
        second_ckan = await ckan_service.fetch_endpoint(CKAN_ENDPOINT_ID)
        if first_ckan.packages_seen != 2 or first_ckan.datasets_saved != 2:
            raise AssertionError("CKAN catalog records were not persisted")
        if second_ckan.packages_seen != 2 or second_ckan.datasets_saved != 0:
            raise AssertionError("Repeated CKAN catalog snapshot was not idempotent")
        if second_ckan.duplicate_versions != 2:
            raise AssertionError("CKAN duplicate package versions were not detected")

        with engine.connect() as connection:
            ckan_counts = connection.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM osint.datasets
                         WHERE source_id = :source_id) AS datasets,
                        (SELECT count(*) FROM osint.dataset_versions dv
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS versions,
                        (SELECT count(*) FROM osint.raw_objects
                         WHERE source_id = :source_id) AS raw_pages,
                        (SELECT count(*) FROM osint.observations o
                         JOIN osint.dataset_versions dv ON dv.id = o.dataset_version_id
                         JOIN osint.datasets d ON d.id = dv.dataset_id
                         WHERE d.source_id = :source_id) AS observations
                    """
                ),
                {"source_id": CKAN_SOURCE_ID},
            ).mappings().one()
            ckan_record = connection.execute(
                text(
                    """
                    SELECT d.external_code, d.name, d.publisher, d.dataset_type,
                           dv.schema_definition->>'license_title' AS license_title,
                           dv.schema_definition->'resources'->0->>'format' AS resource_format,
                           dv.schema_definition->'tags'->0->>'name' AS first_tag
                    FROM osint.datasets d
                    JOIN osint.dataset_versions dv ON dv.dataset_id = d.id
                    WHERE d.source_id = :source_id
                      AND d.external_code = 'ci-population-dataset'
                    """
                ),
                {"source_id": CKAN_SOURCE_ID},
            ).mappings().one()
        expected_ckan = {
            "datasets": 2,
            "versions": 2,
            "raw_pages": 2,
            "observations": 0,
        }
        if dict(ckan_counts) != expected_ckan:
            raise AssertionError(f"Unexpected CKAN persistence counts: {dict(ckan_counts)}")
        if ckan_record["name"] != "Population Statistics":
            raise AssertionError("CKAN dataset title was not preserved")
        if ckan_record["publisher"] != "National Statistics Office":
            raise AssertionError("CKAN publisher was not preserved")
        if ckan_record["dataset_type"] != "catalog_record":
            raise AssertionError("CKAN catalog record type was not preserved")
        if ckan_record["license_title"] != "Open Government Licence":
            raise AssertionError("CKAN dataset licence metadata was not preserved")
        if ckan_record["resource_format"] != "CSV" or ckan_record["first_tag"] != "population":
            raise AssertionError("CKAN resource or tag metadata was not preserved")

        digest = hashlib.sha256(FEED_XML).hexdigest()
        print(f"RSS ingestion integration passed: {actual}; raw sha256={digest}")
    engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_check())
