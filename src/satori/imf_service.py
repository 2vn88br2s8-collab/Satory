"""Policy-gated IMF SDMX 3.0 ingestion into the shared statistics model."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from uuid import UUID

from satori.imf_data import IMFDataClient
from satori.imf_normalizer import normalize_imf_data_message
from satori.ingestion.models import SourceFetchError
from satori.ingestion.repository import PostgresIngestionRepository
from satori.ingestion.storage import ObjectStore
from satori.statistics_repository import (
    PostgresStatisticsRepository,
    StatisticsPersistSummary,
)
from satori.undata import UNDataDimension, UNDataObservation, UNDataResult


def _imf_period_bounds(label: str | None) -> tuple[date | None, date | None]:
    """Convert standard SDMX annual, quarterly, monthly and daily labels to date bounds."""
    if not label:
        return None, None
    annual = re.fullmatch(r"(\d{4})(?:-A[1-9]\d*)?", label)
    if annual:
        year = int(annual.group(1))
        return date(year, 1, 1), date(year, 12, 31)
    quarter = re.fullmatch(r"(\d{4})-Q([1-4])", label)
    if quarter:
        year, number = int(quarter.group(1)), int(quarter.group(2))
        month = (number - 1) * 3 + 1
        last_month = month + 2
        end_day = (
            31
            if last_month == 12
            else (date(year, last_month + 1, 1) - date.resolution).day
        )
        return date(year, month, 1), date(year, last_month, end_day)
    monthly = re.fullmatch(r"(\d{4})-M(0[1-9]|1[0-2]|[1-9])", label)
    iso_month = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", label)
    if monthly or iso_month:
        match = monthly or iso_month
        year, month = int(match.group(1)), int(match.group(2))
        end_day = (
            31
            if month == 12
            else (date(year, month + 1, 1) - date.resolution).day
        )
        return date(year, month, 1), date(year, month, end_day)
    daily = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", label)
    if daily:
        period = date(int(daily.group(1)), int(daily.group(2)), int(daily.group(3)))
        return period, period
    return None, None


class IMFIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        statistics_repository: PostgresStatisticsRepository,
        object_store: ObjectStore,
        client: IMFDataClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._statistics_repository = statistics_repository
        self._object_store = object_store
        self._client = client or IMFDataClient()

    async def fetch_endpoint(self, endpoint_id: UUID) -> StatisticsPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "imf_sdmx3_json":
            raise ValueError("Endpoint is not an IMF SDMX 3.0 source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            config = endpoint.config
            agency = config.get("agency", "IMF.STA")
            dataflow_id = config.get("dataflow_id")
            series_key = config.get("series_key")
            if not isinstance(agency, str) or not agency.strip():
                raise ValueError("IMF endpoint requires an agency identifier")
            if not isinstance(dataflow_id, str) or not dataflow_id.strip():
                raise ValueError("IMF endpoint requires a dataflow identifier")
            if not isinstance(series_key, str) or not series_key.strip():
                raise ValueError("IMF endpoint requires an explicit SDMX series key")
            start_period = config.get("start_period")
            end_period = config.get("end_period")
            if start_period is not None and not isinstance(start_period, str):
                raise ValueError("IMF start period must be a string")
            if end_period is not None and not isinstance(end_period, str):
                raise ValueError("IMF end period must be a string")

            result = await self._client.fetch_data(
                agency,
                dataflow_id,
                series_key=series_key,
                start_period=start_period,
                end_period=end_period,
                attributes=str(config.get("attributes", "dsd")),
                dimension_at_observation=str(
                    config.get("dimension_at_observation", "TIME_PERIOD")
                ),
            )
            normalized = normalize_imf_data_message(result.data_message)
            indicator_dimension = str(config.get("indicator_dimension", "INDICATOR"))
            country_dimension = str(config.get("country_dimension", "REF_AREA"))
            observations: list[UNDataObservation] = []
            for item in normalized:
                dimensions = tuple(
                    UNDataDimension(code=code, value=value, label=None)
                    for code, value in sorted(item.dimensions.items())
                ) + (
                    UNDataDimension(
                        code="IMF_MEASURE",
                        value=item.measure_code,
                        label=None,
                    ),
                )
                indicator_code = (
                    item.dimensions.get(indicator_dimension)
                    or item.dimensions.get("SUBJECT")
                    or item.dimensions.get("MEASURE")
                    or f"{dataflow_id}:{item.measure_code}"
                )
                country_value = (
                    item.dimensions.get(country_dimension)
                    or item.dimensions.get("COUNTRY")
                    or item.dimensions.get("GEO")
                )
                country_code = (
                    country_value.upper()
                    if country_value and re.fullmatch(r"[A-Za-z]{2}", country_value)
                    else None
                )
                period_start, period_end = _imf_period_bounds(item.period)
                unit = (
                    item.attributes.get("UNIT_MEASURE")
                    or item.attributes.get("UNIT")
                )
                status = (
                    item.attributes.get("OBS_STATUS")
                    or item.attributes.get("STATUS")
                )
                attributes = {
                    str(key): str(value)
                    for key, value in item.attributes.items()
                }
                attributes["IMF_MEASURE_CODE"] = item.measure_code
                annotation_payload = {
                    "structure": item.structure_annotations,
                    "components": item.component_annotations,
                    "component_values": item.component_value_annotations,
                    "dataset": item.dataset_annotations,
                    "dimension_group": item.dimension_group_annotations,
                    "series": item.series_annotations,
                    "observation": item.observation_annotations,
                }
                if any(annotation_payload.values()):
                    attributes["IMF_ANNOTATIONS_JSON"] = json.dumps(
                        annotation_payload,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                observations.append(
                    UNDataObservation(
                        dataflow_id=dataflow_id,
                        indicator_code=indicator_code,
                        indicator_name=indicator_code,
                        period_label=item.period,
                        period_start=period_start,
                        period_end=period_end,
                        country_code=country_code,
                        country_name=country_value,
                        unit=unit,
                        value=item.value,
                        status=status,
                        dimensions=dimensions,
                        attributes=attributes,
                    )
                )

            if not observations:
                raise SourceFetchError("IMF SDMX response normalized to no observations")
            adapted = UNDataResult(
                dataflow_id=dataflow_id,
                series_key=series_key,
                filters={
                    "agency": agency,
                    "start_period": start_period or "",
                    "end_period": end_period or "",
                },
                provider_metadata={
                    "provider": "IMF",
                    "format": "SDMX 3.0 JSON",
                    "agency": agency,
                    "dimensions": list(
                        normalized[0].dimensions.keys()
                    ) if normalized else [],
                    "source_metadata": result.provider_metadata,
                    "normalized_observations": len(observations),
                },
                observations=tuple(observations),
                raw_payload=result.raw_payload,
                fetched_at=result.fetched_at,
            )
            digest = hashlib.sha256(adapted.raw_payload).hexdigest()
            storage_uri = self._object_store.put(
                f"{endpoint.source_id}/statistics/{digest}.json",
                adapted.raw_payload,
            )
            persisted = self._statistics_repository.persist_undata_result(
                endpoint,
                fetch_run_id,
                adapted,
                storage_uri=storage_uri,
            )
            self._ingestion_repository.finish_fetch_run(
                fetch_run_id,
                items_seen=len(observations),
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
                exc.add_note(f"Could not record failed IMF fetch: {record_error}")
            raise
