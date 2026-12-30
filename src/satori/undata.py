"""UNdata SDMX REST CSV client and generic dimensional observation parser."""

from __future__ import annotations

import csv
import io
import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import SourceFetchError

UNDATA_HOST = "data.un.org"
UNDATA_BASE_URL = "https://data.un.org/legacy/ws/rest/data"
MAX_RESPONSE_BYTES = 50 * 1024 * 1024
MAX_ROWS = 200_000

_ATTRIBUTE_COLUMNS = {
    "STRUCTURE",
    "STRUCTURE_ID",
    "ACTION",
    "OBS_VALUE",
    "OBS_VALUE_NUMERIC",
    "OBS_STATUS",
    "OBS_CONF",
    "OBS_PRE_BREAK",
    "OBS_COM",
    "OBS_COMMENT",
    "OBS_SOURCE",
    "OBS_FOOTNOTE",
    "UNIT_MULT",
    "DECIMALS",
    "REF_AREA_NAME",
    "REF_AREA_LABEL",
    "GEO_NAME",
    "GEO_LABEL",
    "INDICATOR_LABEL",
    "INDICATOR_NAME",
    "SERIES_LABEL",
    "SERIES_NAME",
}


@dataclass(frozen=True, slots=True)
class UNDataDimension:
    code: str
    value: str
    label: str | None


@dataclass(frozen=True, slots=True)
class UNDataObservation:
    dataflow_id: str
    indicator_code: str
    indicator_name: str
    period_label: str | None
    period_start: date | None
    period_end: date | None
    country_code: str | None
    country_name: str | None
    unit: str | None
    value: Decimal | None
    status: str | None
    dimensions: tuple[UNDataDimension, ...]
    attributes: dict[str, str]


@dataclass(frozen=True, slots=True)
class UNDataResult:
    dataflow_id: str
    series_key: str
    filters: dict[str, str]
    provider_metadata: dict[str, Any]
    observations: tuple[UNDataObservation, ...]
    raw_payload: bytes
    fetched_at: datetime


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
        first_month = (number - 1) * 3 + 1
        last_month = first_month + 2
        return date(year, first_month, 1), date(
            year, last_month, monthrange(year, last_month)[1]
        )
    month = re.fullmatch(r"(\d{4})-?M?(0[1-9]|1[0-2])", label, re.IGNORECASE)
    if month:
        year, number = int(month.group(1)), int(month.group(2))
        return date(year, number, 1), date(
            year, number, monthrange(year, number)[1]
        )
    return None, None


def _decimal(value: str | None) -> Decimal | None:
    if value is None or not value.strip():
        return None
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def parse_undata_csv(
    payload: bytes,
    *,
    dataflow_id: str,
    series_key: str,
    max_rows: int = MAX_ROWS,
    provider: str = "UNdata",
) -> tuple[dict[str, Any], list[UNDataObservation]]:
    if max_rows < 1:
        raise ValueError("max_rows must be positive")
    try:
        decoded = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceFetchError("UNdata CSV response is not UTF-8") from exc
    reader = csv.DictReader(io.StringIO(decoded, newline=""))
    if not reader.fieldnames:
        raise SourceFetchError("UNdata CSV response has no header")
    headers = [header.strip().upper() for header in reader.fieldnames]
    if len(headers) != len(set(headers)):
        raise SourceFetchError("UNdata CSV contains duplicate column names")
    value_column = next(
        (column for column in ("OBS_VALUE", "OBS_VALUE_NUMERIC") if column in headers),
        None,
    )
    if value_column is None:
        raise SourceFetchError("UNdata CSV has no observation value column")

    observations: list[UNDataObservation] = []
    for row_number, raw_row in enumerate(reader, start=1):
        if row_number > max_rows:
            raise SourceFetchError("UNdata CSV exceeds the configured row limit")
        row = {
            (key or "").strip().upper(): (value or "").strip()
            for key, value in raw_row.items()
            if key is not None
        }
        value_text = row.get(value_column, "")
        status = row.get("OBS_STATUS") or None
        value = _decimal(value_text)
        if value_text and value is None:
            raise SourceFetchError("UNdata CSV contains a non-numeric observation value")
        if not value_text and not status:
            continue

        indicator_code = next(
            (
                row.get(column)
                for column in (
                    "INDICATOR", "MEASURE", "SERIES", "SERIES_CODE",
                    "SUBJECT", "NA_ITEM", "TRANSACTION",
                )
                if row.get(column)
            ),
            dataflow_id,
        )
        indicator_name = next(
            (
                row.get(column)
                for column in (
                    "INDICATOR_LABEL", "MEASURE_LABEL", "INDICATOR_NAME",
                    "SERIES_LABEL", "SUBJECT_LABEL", "NA_ITEM_LABEL",
                    "TRANSACTION_LABEL",
                )
                if row.get(column)
            ),
            indicator_code,
        )
        period_label = row.get("TIME_PERIOD") or row.get("TIME") or None
        period_start, period_end = _period_bounds(period_label)
        raw_country_code = (
            row.get("REF_AREA") or row.get("GEO") or row.get("LOCATION") or None
        )
        country_code = (
            raw_country_code
            if raw_country_code and re.fullmatch(r"[A-Z]{2}", raw_country_code)
            else None
        )
        country_name = (
            row.get("REF_AREA_NAME")
            or row.get("REF_AREA_LABEL")
            or row.get("GEO_NAME")
            or row.get("GEO_LABEL")
            or row.get("LOCATION_LABEL")
            or None
        )
        unit = (
            row.get("UNIT_MEASURE_LABEL")
            or row.get("UNIT_LABEL")
            or row.get("UNIT_MEASURE")
            or row.get("UNIT")
            or None
        )

        dimension_columns = [
            header
            for header in headers
            if header not in _ATTRIBUTE_COLUMNS and not header.endswith("_LABEL")
        ]
        dimensions = tuple(
            UNDataDimension(
                code=header,
                value=row[header],
                label=row.get(f"{header}_LABEL") or None,
            )
            for header in dimension_columns
            if row.get(header)
        )
        attributes = {
            header: row[header]
            for header in headers
            if header in _ATTRIBUTE_COLUMNS and row.get(header)
        }
        observations.append(
            UNDataObservation(
                dataflow_id=dataflow_id,
                indicator_code=indicator_code,
                indicator_name=indicator_name,
                period_label=period_label,
                period_start=period_start,
                period_end=period_end,
                country_code=country_code,
                country_name=country_name,
                unit=unit,
                value=value,
                status=status,
                dimensions=dimensions,
                attributes=attributes,
            )
        )

    metadata = {
        "provider": provider,
        "dataflow_id": dataflow_id,
        "series_key": series_key,
        "headers": headers,
        "returned_observations": len(observations),
    }
    return metadata, observations


class UNDataClient:
    """Fetch public UNdata SDMX REST CSV results from the fixed official host."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_rows: int = MAX_ROWS,
    ) -> None:
        if max_response_bytes < 1 or max_rows < 1:
            raise ValueError("UNdata safety limits must be positive")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes
        self._max_rows = max_rows

    async def fetch_dataflow(
        self,
        dataflow_id: str,
        *,
        series_key: str,
        start_period: str | None = None,
        end_period: str | None = None,
    ) -> UNDataResult:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:,[A-Za-z0-9_.-]+){0,2}", dataflow_id):
            raise ValueError("UNdata dataflow identifier contains invalid characters")
        if not series_key or not re.fullmatch(r"[A-Za-z0-9_.+*-]+", series_key):
            raise ValueError("UNdata series key contains invalid characters")
        for period in (start_period, end_period):
            if period is not None and not re.fullmatch(r"\d{4}", period):
                raise ValueError("UNdata time bounds must be four-digit years")
        if start_period and end_period and start_period > end_period:
            raise ValueError("UNdata start period must not exceed end period")

        url = (
            f"{UNDATA_BASE_URL}/{quote(dataflow_id, safe=',.')}/"
            f"{quote(series_key, safe='.+*-')}/"
        )
        params = {"format": "csv"}
        if start_period:
            params["startPeriod"] = start_period
        if end_period:
            params["endPeriod"] = end_period

        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(UNDATA_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "UNdata API host failed public DNS validation",
                        retryable=False,
                    ) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(60.0, connect=5.0),
                )
                owns_request_client = True
            if request_client is None:
                request_client = httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(60.0, connect=5.0),
                )
                owns_request_client = True

            async with request_client.stream(
                "GET",
                url,
                params=params,
                headers={
                    "Accept": "text/csv",
                    "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                },
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise SourceFetchError(
                        "UNdata API redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"UNdata API returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=response.status_code in {408, 425, 429}
                        or response.status_code >= 500,
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "UNdata response exceeds the configured byte limit",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    body.extend(chunk)
                fetched_at = datetime.now(UTC)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("UNdata API request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        filters = {
            key: value
            for key, value in (
                ("startPeriod", start_period),
                ("endPeriod", end_period),
            )
            if value is not None
        }
        metadata, observations = parse_undata_csv(
            bytes(body),
            dataflow_id=dataflow_id,
            series_key=series_key,
            max_rows=self._max_rows,
            provider="UNdata",
        )
        return UNDataResult(
            dataflow_id=dataflow_id,
            series_key=series_key,
            filters=filters,
            provider_metadata=metadata,
            observations=tuple(observations),
            raw_payload=bytes(body),
            fetched_at=fetched_at,
        )
