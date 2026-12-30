"""FRED API v2 release ingestion into the canonical statistical model."""

from __future__ import annotations

import hashlib
from calendar import monthrange
from datetime import date
from uuid import UUID

from satory.fred import FREDClient, FREDReleaseResult
from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.storage import ObjectStore
from satory.statistics_repository import (
    PostgresStatisticsRepository,
    StatisticsPersistSummary,
)
from satory.undata import UNDataDimension, UNDataObservation, UNDataResult


def _period_end(observation_date: date, frequency: str) -> date:
    normalized = frequency.lower()
    if normalized == "annual":
        return date(observation_date.year, 12, 31)
    if normalized == "quarterly":
        quarter_end_month = ((observation_date.month - 1) // 3 + 1) * 3
        return date(
            observation_date.year,
            quarter_end_month,
            monthrange(observation_date.year, quarter_end_month)[1],
        )
    if normalized == "monthly":
        return date(
            observation_date.year,
            observation_date.month,
            monthrange(observation_date.year, observation_date.month)[1],
        )
    if normalized == "semiannual":
        end_month = 6 if observation_date.month <= 6 else 12
        return date(
            observation_date.year,
            end_month,
            monthrange(observation_date.year, end_month)[1],
        )
    return observation_date


def _to_statistics_result(result: FREDReleaseResult) -> UNDataResult:
    dataflow_id = f"FRED_RELEASE:{result.release_id}"
    observations: list[UNDataObservation] = []
    for series in result.series:
        for observation in series.observations:
            dimensions = (
                UNDataDimension("RELEASE_ID", str(result.release_id), result.release_name),
                UNDataDimension("SERIES_ID", series.series_id, series.title),
                UNDataDimension("FREQUENCY", series.frequency, series.frequency),
                UNDataDimension("UNIT", series.units, series.units),
                UNDataDimension(
                    "SEASONAL_ADJUSTMENT",
                    series.seasonal_adjustment,
                    series.seasonal_adjustment,
                ),
                UNDataDimension(
                    "TIME_PERIOD",
                    observation.date.isoformat(),
                    observation.date.isoformat(),
                ),
            )
            attributes = {
                key: value
                for key, value in (
                    ("copyright_id", series.copyright_id),
                    ("notes", series.notes),
                    ("last_updated", series.last_updated),
                    ("release_url", result.release_url),
                )
                if value
            }
            observations.append(
                UNDataObservation(
                    dataflow_id=dataflow_id,
                    indicator_code=series.series_id,
                    indicator_name=series.title,
                    period_label=observation.date.isoformat(),
                    period_start=observation.date,
                    period_end=_period_end(observation.date, series.frequency),
                    country_code=None,
                    country_name=None,
                    unit=series.units,
                    value=observation.value,
                    status="m" if observation.value is None else None,
                    dimensions=dimensions,
                    attributes=attributes,
                )
            )

    return UNDataResult(
        dataflow_id=dataflow_id,
        series_key=f"release:{result.release_id}",
        filters={"release_id": str(result.release_id)},
        provider_metadata={
            "provider": "FRED",
            "format": "FRED API v2 JSON",
            "release_id": result.release_id,
            "release_name": result.release_name,
            "release_url": result.release_url,
            "sources": list(result.sources),
            "series_count": len(result.series),
            "returned_observations": len(observations),
        },
        observations=tuple(observations),
        raw_payload=result.raw_payload,
        fetched_at=result.fetched_at,
    )


class FREDIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        statistics_repository: PostgresStatisticsRepository,
        object_store: ObjectStore,
        api_token: str | None,
        client: FREDClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._statistics_repository = statistics_repository
        self._object_store = object_store
        self._client = client or FREDClient(api_token)

    async def fetch_endpoint(self, endpoint_id: UUID) -> StatisticsPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "fred_v2_release_json":
            raise ValueError("Endpoint is not a FRED API v2 release source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            raw_release_id = endpoint.config.get("release_id")
            try:
                release_id = int(raw_release_id)
            except (TypeError, ValueError) as exc:
                raise ValueError("FRED endpoint requires a positive release_id") from exc
            result = await self._client.fetch_release(release_id)
            statistics_result = _to_statistics_result(result)
            digest = hashlib.sha256(statistics_result.raw_payload).hexdigest()
            storage_uri = self._object_store.put(
                f"{endpoint.source_id}/statistics/fred-release-{release_id}/{digest}.ndjson",
                statistics_result.raw_payload,
            )
            persisted = self._statistics_repository.persist_undata_result(
                endpoint,
                fetch_run_id,
                statistics_result,
                storage_uri=storage_uri,
            )
            self._statistics_repository.finish_fetch_run(
                fetch_run_id,
                items_seen=len(statistics_result.observations),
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
                exc.add_note(f"Could not record failed FRED fetch: {record_error}")
            raise
