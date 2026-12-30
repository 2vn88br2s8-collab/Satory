"""Orchestrates policy-gated Eurostat JSON-stat dataset snapshots."""

from __future__ import annotations

import hashlib
from uuid import UUID

from satory.eurostat import EurostatStatisticsClient
from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.storage import ObjectStore
from satory.statistics_repository import (
    PostgresStatisticsRepository,
    StatisticsPersistSummary,
)


class EurostatIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        statistics_repository: PostgresStatisticsRepository,
        object_store: ObjectStore,
        client: EurostatStatisticsClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._statistics_repository = statistics_repository
        self._object_store = object_store
        self._client = client or EurostatStatisticsClient()

    async def fetch_endpoint(self, endpoint_id: UUID) -> StatisticsPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "eurostat_jsonstat":
            raise ValueError("Endpoint is not a Eurostat JSON-stat source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            config = endpoint.config
            dataset_code = config.get("dataset_code")
            if not isinstance(dataset_code, str) or not dataset_code.strip():
                raise ValueError("Eurostat endpoint requires a dataset code")
            filters = config.get("filters", {})
            if not isinstance(filters, dict) or any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in filters.items()
            ):
                raise ValueError("Eurostat filters must be a string-to-string mapping")
            language = config.get("language", "EN")
            if not isinstance(language, str):
                raise ValueError("Eurostat language must be a string")

            result = await self._client.fetch_dataset(
                dataset_code,
                filters=filters,
                language=language,
            )
            digest = hashlib.sha256(result.raw_payload).hexdigest()
            storage_uri = self._object_store.put(
                f"{endpoint.source_id}/statistics/{dataset_code}/{digest}.json",
                result.raw_payload,
            )
            persisted = self._statistics_repository.persist_eurostat_result(
                endpoint,
                fetch_run_id,
                result,
                storage_uri=storage_uri,
            )
            self._statistics_repository.finish_fetch_run(
                fetch_run_id,
                items_seen=len(result.observations),
                items_saved=persisted.observations_saved,
            )
            return persisted
        except Exception as exc:
            status_code = exc.status_code if isinstance(exc, SourceFetchError) else None
            error_code = f"HTTP_{status_code}" if status_code else "STATISTICS_INGESTION_ERROR"
            try:
                self._ingestion_repository.fail_fetch_run(
                    fetch_run_id,
                    error_code=error_code,
                    error_detail=str(exc),
                    http_status=status_code,
                )
            except Exception as record_error:
                exc.add_note(f"Could not record failed statistical fetch: {record_error}")
            raise
