"""Orchestrates policy-gated World Bank dataset snapshots."""

from __future__ import annotations

import hashlib
from uuid import UUID

from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.storage import ObjectStore
from satory.statistics import WorldBankIndicatorsClient
from satory.statistics_repository import (
    PostgresStatisticsRepository,
    StatisticsPersistSummary,
)


class WorldBankIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        statistics_repository: PostgresStatisticsRepository,
        object_store: ObjectStore,
        client: WorldBankIndicatorsClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._statistics_repository = statistics_repository
        self._object_store = object_store
        self._client = client or WorldBankIndicatorsClient()

    async def fetch_endpoint(self, endpoint_id: UUID) -> StatisticsPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "worldbank_json":
            raise ValueError("Endpoint is not a World Bank statistics source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            config = endpoint.config
            indicators = config.get("indicators")
            if not isinstance(indicators, str) or not indicators.strip():
                raise ValueError("World Bank endpoint requires configured indicator codes")
            country = config.get("country", "all")
            if not isinstance(country, str):
                raise ValueError("World Bank country selector must be a string")
            date_range = config.get("date_range")
            if date_range is not None and not isinstance(date_range, str):
                raise ValueError("World Bank date range must be a string")

            result = await self._client.fetch_indicator(
                country=country,
                indicators=indicators,
                date_range=date_range,
            )
            raw_payload = b"\n".join(result.raw_pages)
            digest = hashlib.sha256(raw_payload).hexdigest()
            storage_uri = self._object_store.put(
                f"{endpoint.source_id}/statistics/{digest}.ndjson",
                raw_payload,
            )
            persisted = self._statistics_repository.persist_world_bank_result(
                endpoint,
                fetch_run_id,
                result,
                raw_payload=raw_payload,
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
