"""Policy-gated ILOSTAT ingestion into the shared statistics snapshot model."""

from __future__ import annotations

import hashlib
import re
from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID

from satori.ilostat import ILOSTATDataClient, ILOSTATResult
from satori.ingestion.models import SourceFetchError
from satori.ingestion.repository import PostgresIngestionRepository
from satori.ingestion.storage import ObjectStore
from satori.statistics_repository import (
    PostgresStatisticsRepository,
    StatisticsPersistSummary,
)
from satori.undata import UNDataDimension, UNDataObservation, UNDataResult

_VALUE_COLUMNS = ("OBS_VALUE", "OBS_VALUE_NUMERIC")
_INDICATOR_COLUMNS = ("INDICATOR", "SERIES", "SERIES_CODE", "SUBJECT", "MEASURE")
_LABEL_COLUMNS = ("INDICATOR_LABEL", "SERIES_LABEL", "SERIES_NAME", "SUBJECT_LABEL")
_ATTRIBUTE_COLUMNS = {
    "OBS_STATUS", "OBS_CONF", "OBS_PRE_BREAK", "OBS_COM", "OBS_COMMENT",
    "OBS_SOURCE", "OBS_FOOTNOTE", "UNIT_MULT", "DECIMALS", "UNIT_MEASURE",
    "UNIT_MEASURE_LABEL", "UNIT", "UNIT_LABEL", "FREQ", "FREQUENCY",
    "OBS_VALUE", "OBS_VALUE_NUMERIC",
}


def _period_bounds(label: str | None) -> tuple[date | None, date | None]:
    if not label:
        return None, None
    annual = re.fullmatch(r"(\d{4})", label)
    if annual:
        year = int(annual.group(1))
        return date(year, 1, 1), date(year, 12, 31)
    quarter = re.fullmatch(r"(\d{4})-?Q([1-4])", label, re.IGNORECASE)
    if quarter:
        year, number = int(quarter.group(1)), int(quarter.group(2))
        month = (number - 1) * 3 + 1
        last = month + 2
        return date(year, month, 1), date(year, last, monthrange(year, last)[1])
    half = re.fullmatch(r"(\d{4})-?S([1-2])", label, re.IGNORECASE)
    if half:
        year, number = int(half.group(1)), int(half.group(2))
        month = 1 if number == 1 else 7
        last = month + 5
        return date(year, month, 1), date(year, last, monthrange(year, last)[1])
    month = re.fullmatch(r"(\d{4})-?(?:M)?(0[1-9]|1[0-2])", label, re.IGNORECASE)
    if month:
        year, number = int(month.group(1)), int(month.group(2))
        return date(year, number, 1), date(year, number, monthrange(year, number)[1])
    week = re.fullmatch(r"(\d{4})-W(\d{2})", label, re.IGNORECASE)
    if week:
        year, number = int(week.group(1)), int(week.group(2))
        try:
            start = date.fromisocalendar(year, number, 1)
        except ValueError:
            return None, None
        from datetime import timedelta
        return start, start + timedelta(days=6)
    try:
        period = date.fromisoformat(label)
    except ValueError:
        return None, None
    return period, period


def normalize_ilostat_result(
    result: ILOSTATResult,
    *,
    start_period: str | None = None,
    end_period: str | None = None,
) -> UNDataResult:
    """Map provider CSV rows to the canonical SDMX observation representation."""
    if not result.observations:
        raise SourceFetchError("ILOSTAT response contains no observations", retryable=False)
    observations: list[UNDataObservation] = []
    headers = set(result.columns)
    value_column = next((name for name in _VALUE_COLUMNS if name in headers), None)
    if value_column is None:
        raise SourceFetchError("ILOSTAT CSV has no OBS_VALUE column", retryable=False)

    for row_number, row in enumerate(result.observations, start=1):
        raw_value = (row.get(value_column) or "").strip()
        try:
            value = Decimal(raw_value) if raw_value else None
        except InvalidOperation as exc:
            raise SourceFetchError(
                f"ILOSTAT observation {row_number} has a non-numeric value",
                retryable=False,
            ) from exc
        if value is not None and not value.is_finite():
            raise SourceFetchError(
                f"ILOSTAT observation {row_number} has a non-finite value",
                retryable=False,
            )

        indicator_code = next(
            (row.get(code, "").strip() for code in _INDICATOR_COLUMNS if row.get(code, "").strip()),
            result.flow_ref,
        )
        indicator_name = next(
            (row.get(code, "").strip() for code in _LABEL_COLUMNS if row.get(code, "").strip()),
            indicator_code,
        )
        period_label = row.get("TIME_PERIOD", "").strip() or None
        period_start, period_end = _period_bounds(period_label)
        raw_area = row.get("REF_AREA", "").strip() or None
        area_name = (
            row.get("REF_AREA_LABEL", "").strip()
            or row.get("REF_AREA_NAME", "").strip()
            or row.get("GEO_LABEL", "").strip()
            or row.get("GEO_NAME", "").strip()
            or None
        )
        unit = (
            row.get("UNIT_MEASURE_LABEL", "").strip()
            or row.get("UNIT_MEASURE", "").strip()
            or row.get("UNIT_LABEL", "").strip()
            or row.get("UNIT", "").strip()
            or None
        )
        dimensions = tuple(
            UNDataDimension(code=code, value=row[code].strip(),
                            label=(row.get(f"{code}_LABEL") or "").strip() or None)
            for code in result.columns
            if code not in _ATTRIBUTE_COLUMNS
            and not code.endswith("_LABEL")
            and row.get(code, "").strip()
        )
        attributes = {
            code: row[code].strip()
            for code in result.columns
            if (code in _ATTRIBUTE_COLUMNS or code.endswith("_LABEL"))
            and row.get(code, "").strip()
        }
        # Preserve the original SDMX area code even when it is not ISO alpha-2.
        if raw_area:
            attributes["ILOSTAT_REF_AREA"] = raw_area
        attributes["ILOSTAT_FLOW_REF"] = result.flow_ref
        attributes["ILOSTAT_PROVIDER_REF"] = result.provider_ref
        attributes["ILOSTAT_SERIES_KEY"] = result.series_key
        observations.append(
            UNDataObservation(
                dataflow_id=result.flow_ref,
                indicator_code=indicator_code,
                indicator_name=indicator_name,
                period_label=period_label,
                period_start=period_start,
                period_end=period_end,
                country_code=raw_area if raw_area and re.fullmatch(r"[A-Z]{2}", raw_area) else None,
                country_name=area_name or raw_area,
                unit=unit,
                value=value,
                status=row.get("OBS_STATUS", "").strip() or None,
                dimensions=dimensions,
                attributes=attributes,
            )
        )

    return UNDataResult(
        dataflow_id=result.flow_ref,
        series_key=result.series_key,
        filters={
            "provider_ref": result.provider_ref,
            "start_period": start_period or "",
            "end_period": end_period or "",
        },
        provider_metadata={
            "provider": "ILOSTAT",
            "format": "ILOSTAT SDMX CSV",
            "flow_ref": result.flow_ref,
            "series_key": result.series_key,
            "provider_ref": result.provider_ref,
            "headers": list(result.columns),
            "returned_observations": len(observations),
        },
        observations=tuple(observations),
        raw_payload=result.raw_payload,
        fetched_at=result.fetched_at,
    )


class ILOSTATIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        statistics_repository: PostgresStatisticsRepository,
        object_store: ObjectStore,
        client: ILOSTATDataClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._statistics_repository = statistics_repository
        self._object_store = object_store
        self._client = client or ILOSTATDataClient()

    async def fetch_endpoint(self, endpoint_id: UUID) -> StatisticsPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "ilostat_sdmx_csv":
            raise ValueError("Endpoint is not an ILOSTAT SDMX CSV source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            self._statistics_repository.assert_raw_storage_allowed(endpoint)
            config = endpoint.config
            flow_ref = config.get("flow_ref")
            series_key = config.get("series_key")
            provider_ref = config.get("provider_ref", "all")
            if not isinstance(flow_ref, str) or not flow_ref.strip():
                raise ValueError("ILOSTAT endpoint requires an explicit flow reference")
            if not isinstance(series_key, str) or not series_key.strip():
                raise ValueError("ILOSTAT endpoint requires an explicit series key")
            if not isinstance(provider_ref, str) or not provider_ref.strip():
                raise ValueError("ILOSTAT provider reference must be a non-empty string")
            start_period = config.get("start_period")
            end_period = config.get("end_period")
            if start_period is not None and not isinstance(start_period, str):
                raise ValueError("ILOSTAT start period must be a string")
            if end_period is not None and not isinstance(end_period, str):
                raise ValueError("ILOSTAT end period must be a string")

            fetched = await self._client.fetch_data(
                flow_ref,
                series_key=series_key,
                provider_ref=provider_ref,
                start_period=start_period,
                end_period=end_period,
            )
            normalized = normalize_ilostat_result(
                fetched, start_period=start_period, end_period=end_period
            )
            digest = hashlib.sha256(fetched.raw_payload).hexdigest()
            storage_uri = self._object_store.put(
                f"{endpoint.source_id}/statistics/{digest}.csv",
                fetched.raw_payload,
            )
            persisted = self._statistics_repository.persist_undata_result(
                endpoint, fetch_run_id, normalized, storage_uri=storage_uri
            )
            self._ingestion_repository.finish_fetch_run(
                fetch_run_id,
                items_seen=len(normalized.observations),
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
                exc.add_note(f"Could not record failed ILOSTAT fetch: {record_error}")
            raise
