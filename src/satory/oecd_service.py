"""Orchestrates policy-gated OECD SDMX CSV dataset snapshots."""

from __future__ import annotations

import hashlib
from uuid import UUID

from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.storage import ObjectStore
from satory.oecd import OECDStatisticsClient
from satory.statistics_repository import (
    PostgresStatisticsRepository,
    StatisticsPersistSummary,
)


class OECDIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        statistics_repository: PostgresStatisticsRepository,
        object_store: ObjectStore,
        client: OECDStatisticsClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._statistics_repository = statistics_repository
        self._object_store = object_store
        self._client = client or OECDStatisticsClient()

    async def fetch_endpoint(self, endpoint_id: UUID) -> StatisticsPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "oecd_sdmx_csv":
            raise ValueError("Endpoint is not an OECD SDMX CSV source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            config = endpoint.config
            dataflow_ref = config.get("dataflow_ref")
            series_key = config.get("series_key")
            if not isinstance(dataflow_ref, str) or not dataflow_ref.strip():
                raise ValueError("OECD endpoint requires an agency,dataset,version reference")
            if not isinstance(series_key, str) or not series_key.strip():
                raise ValueError("OECD endpoint requires an explicit SDMX series key")
            start_period = config.get("start_period")
            end_period = config.get("end_period")
            if start_period is not None and not isinstance(start_period, str):
                raise ValueError("OECD start period must be a string")
            if end_period is not None and not isinstance(end_period, str):
                raise ValueError("OECD end period must be a string")

            result = await self._client.fetch_dataset(
                dataflow_ref,
                series_key=series_key,
                start_period=start_period,
                end_period=end_period,
            )
            digest = hashlib.sha256(result.raw_payload).hexdigest()
            storage_uri = self._object_store.put(
                f"{endpoint.source_id}/statistics/{digest}.csv",
                result.raw_payload,
            )
            persisted = self._statistics_repository.persist_undata_result(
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
                exc.add_note(f"Could not record failed OECD fetch: {record_error}")
            raise
