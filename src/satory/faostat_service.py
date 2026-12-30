"""Policy-gated FAOSTAT domain ingestion into shared statistical snapshots."""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID

from satory.faostat import FAOSTATDataClient, FAOSTATResult
from satory.ingestion.models import SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.storage import ObjectStore
from satory.statistics_repository import (
    PostgresStatisticsRepository,
    StatisticsPersistSummary,
)
from satory.undata import UNDataDimension, UNDataObservation, UNDataResult

_VALUE_COLUMNS = ("VALUE", "OBS_VALUE", "OBS_VALUE_NUMERIC")
_AREA_CODE_COLUMNS = ("AREA CODE (M49)", "AREA CODE", "AREA_CODE", "REF_AREA")
_AREA_NAME_COLUMNS = ("AREA", "AREA NAME", "AREA_NAME", "REF_AREA_LABEL")
_ITEM_CODE_COLUMNS = ("ITEM CODE (CPC)", "ITEM CODE", "ITEM_CODE", "ITEM")
_ITEM_NAME_COLUMNS = ("ITEM", "ITEM NAME", "ITEM_NAME")
_ELEMENT_CODE_COLUMNS = ("ELEMENT CODE", "ELEMENT_CODE", "ELEMENT")
_ELEMENT_NAME_COLUMNS = ("ELEMENT", "ELEMENT NAME", "ELEMENT_NAME")
_YEAR_COLUMNS = ("YEAR", "YEAR CODE", "YEAR_CODE", "TIME_PERIOD")
_UNIT_COLUMNS = ("UNIT", "UNIT MEASURE", "UNIT_MEASURE")
_FLAG_COLUMNS = ("FLAG", "FLAG DESCRIPTION", "FLAG_DESCRIPTION", "OBS_STATUS")
_METADATA_COLUMNS = {
    "VALUE", "OBS_VALUE", "OBS_VALUE_NUMERIC", "FLAG", "FLAG DESCRIPTION",
    "FLAG_DESCRIPTION", "NOTE", "NOTE (EN)", "NOTE (FR)", "NOTE (ES)",
    "DOMAIN", "DOMAIN CODE", "DOMAIN_CODE",
}


def _pick(row: dict[str, str], names: tuple[str, ...]) -> str:
    return next((row.get(name, "").strip() for name in names if row.get(name, "").strip()), "")


def _period(year_text: str) -> tuple[str, date, date]:
    if not re.fullmatch(r"(?:19|20|21)\d{2}", year_text):
        raise SourceFetchError("FAOSTAT observation has an invalid annual year", retryable=False)
    year = int(year_text)
    return year_text, date(year, 1, 1), date(year, 12, 31)


def normalize_faostat_result(result: FAOSTATResult) -> UNDataResult:
    """Normalize FAOSTAT's wide domain CSV while retaining all dimensions."""
    if not result.observations:
        raise SourceFetchError("FAOSTAT response contains no observations", retryable=False)
    observations: list[UNDataObservation] = []
    for row_number, raw in enumerate(result.observations, start=1):
        row = {key.strip().upper(): (value or "").strip() for key, value in raw.items()}
        value_text = _pick(row, _VALUE_COLUMNS)
        try:
            value = Decimal(value_text) if value_text else None
        except InvalidOperation as exc:
            raise SourceFetchError(
                f"FAOSTAT observation {row_number} has a non-numeric value",
                retryable=False,
            ) from exc
        if value is not None and not value.is_finite():
            raise SourceFetchError(
                f"FAOSTAT observation {row_number} has a non-finite value",
                retryable=False,
            )

        year_text = _pick(row, _YEAR_COLUMNS)
        period_label, period_start, period_end = _period(year_text)
        area_code = _pick(row, _AREA_CODE_COLUMNS)
        area_name = _pick(row, _AREA_NAME_COLUMNS)
        item_code = _pick(row, _ITEM_CODE_COLUMNS)
        item_name = _pick(row, _ITEM_NAME_COLUMNS) or item_code
        element_code = _pick(row, _ELEMENT_CODE_COLUMNS)
        element_name = _pick(row, _ELEMENT_NAME_COLUMNS) or element_code
        if not item_code and not element_code:
            raise SourceFetchError(
                f"FAOSTAT observation {row_number} has no item or element identifier",
                retryable=False,
            )
        indicator_code = f"{item_code or 'NA'}:{element_code or 'NA'}"
        indicator_name = " — ".join(part for part in (item_name, element_name) if part)
        unit = _pick(row, _UNIT_COLUMNS) or None

        dimensions: list[UNDataDimension] = []
        attributes: dict[str, str] = {}
        for code, raw_value in row.items():
            if not raw_value:
                continue
            if (
                code in _METADATA_COLUMNS
                or code.endswith(" DESCRIPTION")
                or code.startswith("NOTE")
            ):
                attributes[code] = raw_value
                continue
            label = row.get(f"{code} NAME") or row.get(f"{code} LABEL") or None
            dimensions.append(UNDataDimension(code=code, value=raw_value, label=label))
        attributes.update({
            "FAOSTAT_DOMAIN": result.domain_code,
            "FAOSTAT_LANGUAGE": result.language,
            "FAOSTAT_AREA_CODE": area_code,
            "FAOSTAT_ITEM_CODE": item_code,
            "FAOSTAT_ELEMENT_CODE": element_code,
        })
        observations.append(
            UNDataObservation(
                dataflow_id=result.domain_code,
                indicator_code=indicator_code,
                indicator_name=indicator_name or indicator_code,
                period_label=period_label,
                period_start=period_start,
                period_end=period_end,
                country_code=None,
                country_name=area_name or area_code or None,
                unit=unit,
                value=value,
                status=_pick(row, _FLAG_COLUMNS) or None,
                dimensions=tuple(dimensions),
                attributes=attributes,
            )
        )

    return UNDataResult(
        dataflow_id=result.domain_code,
        series_key="FAOSTAT:" + result.domain_code,
        filters={
            key: ",".join(values)
            for key, values in result.filters.items()
            if values
        },
        provider_metadata={
            "provider": "FAOSTAT",
            "format": "FAOSTAT API CSV",
            "domain_code": result.domain_code,
            "language": result.language,
            "headers": list(result.columns),
            "returned_observations": len(observations),
        },
        observations=tuple(observations),
        raw_payload=result.raw_payload,
        fetched_at=result.fetched_at,
    )


class FAOSTATIngestionService:
    def __init__(
        self,
        ingestion_repository: PostgresIngestionRepository,
        statistics_repository: PostgresStatisticsRepository,
        object_store: ObjectStore,
        bearer_token: str | None,
        client: FAOSTATDataClient | None = None,
    ) -> None:
        self._ingestion_repository = ingestion_repository
        self._statistics_repository = statistics_repository
        self._object_store = object_store
        self._bearer_token = bearer_token
        self._client = client or FAOSTATDataClient()

    async def fetch_endpoint(self, endpoint_id: UUID) -> StatisticsPersistSummary:
        endpoint = self._ingestion_repository.get_enabled_endpoint(endpoint_id)
        if endpoint.access_method != "rest" or endpoint.format != "faostat_csv":
            raise ValueError("Endpoint is not a FAOSTAT CSV source")

        fetch_run_id = self._ingestion_repository.start_fetch_run(endpoint)
        try:
            self._statistics_repository.assert_raw_storage_allowed(endpoint)
            if not self._bearer_token:
                raise PermissionError("FAOSTAT bearer token is not configured")
            config = endpoint.config
            domain_code = config.get("domain_code")
            if not isinstance(domain_code, str) or not domain_code.strip():
                raise ValueError("FAOSTAT endpoint requires an explicit domain code")
            language = config.get("language", "en")
            if not isinstance(language, str):
                raise ValueError("FAOSTAT language must be a string")
            filters = {}
            for name in ("area", "year", "item", "element"):
                values = config.get(name, [])
                if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
                    raise ValueError(f"FAOSTAT {name} filter must be a list of strings")
                filters[name] = tuple(values)

            fetched = await self._client.fetch_data(
                domain_code,
                bearer_token=self._bearer_token,
                language=language,
                **filters,
            )
            normalized = normalize_faostat_result(fetched)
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
                exc.add_note(f"Could not record failed FAOSTAT fetch: {record_error}")
            raise
