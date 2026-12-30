"""Orchestrates policy-gated CKAN catalog discovery and snapshots."""

from __future__ import annotations

import hashlib
from uuid import UUID

from satory.catalog_repository import (
    CatalogPersistSummary,
    PostgresCatalogRepository,
)
from satory.ckan import CKANCatalogClient
from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.storage import ObjectStore


class CKANCatalogIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        catalog_repository: PostgresCatalogRepository,
        object_store: ObjectStore,
        client: CKANCatalogClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._catalog_repository = catalog_repository
        self._object_store = object_store
        self._client = client or CKANCatalogClient()

    async def fetch_endpoint(self, endpoint_id: UUID) -> CatalogPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "ckan_catalog_json":
            raise ValueError("Endpoint is not a CKAN catalog source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            config = endpoint.config
            query = config.get("query", "*:*")
            rows = config.get("rows", 50)
            max_pages = config.get("max_pages", 5)
            if not isinstance(query, str):
                raise ValueError("CKAN query must be a string")
            if not isinstance(rows, int) or not isinstance(max_pages, int):
                raise ValueError("CKAN rows and max_pages must be integers")

            result = await self._client.search(
                endpoint.url,
                query=query,
                rows=rows,
                max_pages=max_pages,
            )
            page_storage_uris: list[str] = []
            for page in result.pages:
                digest = hashlib.sha256(page.raw_payload).hexdigest()
                page_storage_uris.append(
                    self._object_store.put(
                        f"{endpoint.source_id}/catalog/{page.start}/{digest}.json",
                        page.raw_payload,
                    )
                )
            persisted = self._catalog_repository.persist_ckan_result(
                endpoint,
                fetch_run_id,
                result,
                page_storage_uris=page_storage_uris,
            )
            self._ingestion_repository.finish_fetch_run(
                fetch_run_id,
                items_seen=persisted.packages_seen,
                items_saved=persisted.datasets_saved,
            )
            return persisted
        except Exception as exc:
            status_code = exc.status_code if isinstance(exc, SourceFetchError) else None
            error_code = f"HTTP_{status_code}" if status_code else "CATALOG_INGESTION_ERROR"
            try:
                self._ingestion_repository.fail_fetch_run(
                    fetch_run_id,
                    error_code=error_code,
                    error_detail=str(exc),
                    http_status=status_code,
                )
            except Exception as record_error:
                exc.add_note(f"Could not record failed CKAN catalog fetch: {record_error}")
            raise
