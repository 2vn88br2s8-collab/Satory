"""Eurostat Statistics API JSON-stat 2.0 client and normalizer."""

from __future__ import annotations

import json
import math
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

EUROSTAT_HOST = "ec.europa.eu"
EUROSTAT_BASE_URL = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
MAX_RESPONSE_BYTES = 25 * 1024 * 1024
MAX_JSONSTAT_CELLS = 2_000_000


@dataclass(frozen=True, slots=True)
class EurostatDimension:
    code: str
    value: str
    label: str | None


@dataclass(frozen=True, slots=True)
class EurostatObservation:
    dataset_code: str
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
    dimensions: tuple[EurostatDimension, ...]


@dataclass(frozen=True, slots=True)
class EurostatResult:
    dataset_code: str
    filters: dict[str, str]
    provider_metadata: dict[str, Any]
    observations: tuple[EurostatObservation, ...]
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
        return date(year, number, 1), date(year, number, monthrange(year, number)[1])
    half = re.fullmatch(r"(\d{4})-?S([1-2])", label, re.IGNORECASE)
    if half:
        year, number = int(half.group(1)), int(half.group(2))
        first_month = 1 if number == 1 else 7
        last_month = first_month + 5
        return date(year, first_month, 1), date(
            year, last_month, monthrange(year, last_month)[1]
        )
    return None, None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _category(dimension: dict[str, Any], size: int) -> tuple[list[str], dict[str, str]]:
    category = dimension.get("category")
    if not isinstance(category, dict):
        raise SourceFetchError("Eurostat JSON-stat dimension has no category metadata")
    index = category.get("index")
    if isinstance(index, dict):
        items = list(index.items())
        if any(
            not isinstance(position, int) or isinstance(position, bool)
            for _, position in items
        ):
            raise SourceFetchError("Eurostat JSON-stat category index is invalid")
        ordered = sorted(items, key=lambda item: item[1])
        codes = [str(code) for code, _ in ordered]
        if [position for _, position in ordered] != list(range(len(ordered))):
            raise SourceFetchError("Eurostat JSON-stat category index is not contiguous")
    elif isinstance(index, list):
        codes = [str(code) for code in index]
    else:
        raise SourceFetchError("Eurostat JSON-stat category index is unsupported")
    if len(codes) != size:
        raise SourceFetchError("Eurostat JSON-stat category size does not match dimension size")
    labels_raw = category.get("label") or {}
    labels = (
        {str(key): str(value) for key, value in labels_raw.items()}
        if isinstance(labels_raw, dict)
        else {}
    )
    return codes, labels


def parse_eurostat_jsonstat(
    payload: Any,
    *,
    dataset_code: str,
    filters: dict[str, str] | None = None,
    max_cells: int = MAX_JSONSTAT_CELLS,
) -> tuple[dict[str, Any], list[EurostatObservation]]:
    """Expand dense/sparse JSON-stat cells into explicit dimensional observations."""
    if not isinstance(payload, dict) or payload.get("version") != "2.0":
        raise SourceFetchError("Eurostat response is not a JSON-stat 2.0 dataset")
    if payload.get("class") != "dataset":
        raise SourceFetchError("Eurostat JSON-stat response class is not dataset")

    dimension_ids = payload.get("id")
    sizes = payload.get("size")
    dimension_data = payload.get("dimension")
    if (
        not isinstance(dimension_ids, list)
        or not dimension_ids
        or not isinstance(sizes, list)
        or len(sizes) != len(dimension_ids)
        or not isinstance(dimension_data, dict)
    ):
        raise SourceFetchError("Eurostat JSON-stat dimension schema is invalid")
    if any(not isinstance(size, int) or size < 1 for size in sizes):
        raise SourceFetchError("Eurostat JSON-stat dimension sizes are invalid")

    total_cells = math.prod(sizes)
    if total_cells > max_cells:
        raise SourceFetchError("Eurostat JSON-stat dataset exceeds the configured cell limit")

    dimension_codes: list[list[str]] = []
    dimension_labels: list[dict[str, str]] = []
    for dimension_id, size in zip(dimension_ids, sizes, strict=True):
        dimension = dimension_data.get(dimension_id)
        if not isinstance(dimension, dict):
            raise SourceFetchError("Eurostat JSON-stat dimension definition is missing")
        codes, labels = _category(dimension, size)
        dimension_codes.append(codes)
        dimension_labels.append(labels)

    values = payload.get("value")
    sparse_values: dict[int, Any] | None = None
    if isinstance(values, list):
        if len(values) != total_cells:
            raise SourceFetchError("Eurostat JSON-stat dense value block has an invalid size")
        dense_values = values
    elif isinstance(values, dict):
        sparse_values = {}
        for raw_index, value in values.items():
            if not str(raw_index).isdigit():
                raise SourceFetchError("Eurostat JSON-stat sparse cell index is invalid")
            index = int(raw_index)
            if index < 0 or index >= total_cells:
                raise SourceFetchError("Eurostat JSON-stat cell index is out of range")
            sparse_values[index] = value
        dense_values = None
    else:
        raise SourceFetchError("Eurostat JSON-stat value block is invalid")

    status_values = payload.get("status")
    if isinstance(status_values, list):
        if len(status_values) > total_cells:
            raise SourceFetchError("Eurostat JSON-stat status block has an invalid size")
        status_map = {index: value for index, value in enumerate(status_values) if value}
    elif isinstance(status_values, dict):
        status_map = {}
        for raw_index, value in status_values.items():
            if not str(raw_index).isdigit():
                raise SourceFetchError("Eurostat JSON-stat status index is invalid")
            index = int(raw_index)
            if index < 0 or index >= total_cells:
                raise SourceFetchError("Eurostat JSON-stat status index is out of range")
            if value:
                status_map[index] = value
    else:
        status_map = {}

    if sparse_values is not None:
        cell_indexes = sorted(set(sparse_values) | set(status_map))
        cells = ((index, sparse_values.get(index)) for index in cell_indexes)
    else:
        cells = enumerate(dense_values)

    strides: list[int] = []
    stride = 1
    for size in reversed(sizes):
        strides.insert(0, stride)
        stride *= size

    ids_lower = [str(item).lower() for item in dimension_ids]
    time_index = next(
        (index for index, code in enumerate(ids_lower) if code in {"time", "time_period"}),
        None,
    )
    geo_index = next(
        (index for index, code in enumerate(ids_lower) if code in {"geo", "geo_code"}),
        None,
    )
    unit_index = next(
        (index for index, code in enumerate(ids_lower) if code == "unit"),
        None,
    )
    dataset_label = str(payload.get("label") or dataset_code)
    indicator_code = f"EUROSTAT:{dataset_code}"
    observations: list[EurostatObservation] = []

    for flat_index, raw_value in cells:
        if flat_index < 0 or flat_index >= total_cells:
            raise SourceFetchError("Eurostat JSON-stat cell index is out of range")
        status = status_map.get(flat_index)
        value = _decimal(raw_value)
        if value is None and raw_value is not None:
            raise SourceFetchError("Eurostat JSON-stat contains a non-numeric value")
        if raw_value is None and not status:
            continue

        dimensions: list[EurostatDimension] = []
        selected_codes: list[str] = []
        for index, dimension_id in enumerate(dimension_ids):
            position = (flat_index // strides[index]) % sizes[index]
            code = dimension_codes[index][position]
            label = dimension_labels[index].get(code)
            dimensions.append(
                EurostatDimension(
                    code=str(dimension_id),
                    value=code,
                    label=label,
                )
            )
            selected_codes.append(code)

        period_label = selected_codes[time_index] if time_index is not None else None
        period_start, period_end = _period_bounds(period_label)
        country_code = selected_codes[geo_index] if geo_index is not None else None
        country_label = (
            dimension_labels[geo_index].get(country_code)
            if geo_index is not None and country_code is not None
            else None
        )
        if country_code and not re.fullmatch(r"[A-Z]{2}", country_code):
            country_code = None
        unit = selected_codes[unit_index] if unit_index is not None else None
        if unit_index is not None:
            unit = dimension_labels[unit_index].get(unit) or unit

        observations.append(
            EurostatObservation(
                dataset_code=dataset_code,
                indicator_code=indicator_code,
                indicator_name=dataset_label,
                period_label=period_label,
                period_start=period_start,
                period_end=period_end,
                country_code=country_code,
                country_name=country_label,
                unit=unit,
                value=value,
                status=str(status) if status is not None else None,
                dimensions=tuple(dimensions),
            )
        )

    metadata = {
        "version": payload.get("version"),
        "class": payload.get("class"),
        "label": dataset_label,
        "source": payload.get("source"),
        "updated": payload.get("updated"),
        "dimension_ids": dimension_ids,
        "dimension_sizes": sizes,
        "total_cells": total_cells,
        "returned_observations": len(observations),
    }
    return metadata, observations


class EurostatStatisticsClient:
    """Fetch bounded public JSON-stat datasets from the official Eurostat REST API."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_cells: int = MAX_JSONSTAT_CELLS,
    ) -> None:
        if max_response_bytes < 1 or max_cells < 1:
            raise ValueError("Eurostat safety limits must be positive")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes
        self._max_cells = max_cells

    async def fetch_dataset(
        self,
        dataset_code: str,
        *,
        filters: dict[str, str] | None = None,
        language: str = "EN",
    ) -> EurostatResult:
        if not re.fullmatch(r"[A-Za-z0-9_]+", dataset_code):
            raise ValueError("Eurostat dataset code contains invalid characters")
        if language not in {"EN", "FR", "DE"}:
            raise ValueError("Eurostat language must be EN, FR or DE")
        safe_filters: dict[str, str] = {}
        for key, value in (filters or {}).items():
            if key.lower() in {"format", "lang"}:
                raise ValueError("Eurostat format and language are managed by the client")
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key):
                raise ValueError("Eurostat filter dimension contains invalid characters")
            if not isinstance(value, str) or not re.fullmatch(
                r"[A-Za-z0-9_.:,;-]+", value
            ):
                raise ValueError("Eurostat filter value contains invalid characters")
            safe_filters[key] = value

        url = f"{EUROSTAT_BASE_URL}/{quote(dataset_code, safe='')}"
        params = {"format": "JSON", "lang": language, **safe_filters}
        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(EUROSTAT_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "Eurostat API host failed public DNS validation",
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
                    "Accept": "application/json",
                    "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                },
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise SourceFetchError(
                        "Eurostat API redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                if response.status_code == 202:
                    raise SourceFetchError(
                        "Eurostat returned an asynchronous extraction; reduce the query scope",
                        status_code=202,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"Eurostat API returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=response.status_code in {408, 425, 429}
                        or response.status_code >= 500,
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "Eurostat response exceeds the configured byte limit",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    body.extend(chunk)
                fetched_at = datetime.now(UTC)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("Eurostat API request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise SourceFetchError("Eurostat API response is not valid JSON") from exc
        metadata, observations = parse_eurostat_jsonstat(
            payload,
            dataset_code=dataset_code,
            filters=safe_filters,
            max_cells=self._max_cells,
        )
        return EurostatResult(
            dataset_code=dataset_code,
            filters=safe_filters,
            provider_metadata=metadata,
            observations=tuple(observations),
            raw_payload=bytes(body),
            fetched_at=fetched_at,
        )
