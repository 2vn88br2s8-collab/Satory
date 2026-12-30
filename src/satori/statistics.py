"""World Bank Indicators API v2 client and observation normalizer."""

from __future__ import annotations

import json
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

WORLD_BANK_HOST = "api.worldbank.org"
WORLD_BANK_BASE_URL = "https://api.worldbank.org/v2"
DEFAULT_PER_PAGE = 1000
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class WorldBankObservation:
    country_code: str | None
    country_iso3: str | None
    country_name: str | None
    indicator_code: str
    indicator_name: str | None
    period_label: str
    period_start: date | None
    period_end: date | None
    value: Decimal | None
    unit: str | None
    observation_status: str | None
    decimal_places: int | None
    footnote: str | None


@dataclass(frozen=True, slots=True)
class WorldBankResult:
    country_selector: str
    indicator_codes: tuple[str, ...]
    pagination: dict[str, int]
    provider_metadata: dict[str, Any]
    observations: tuple[WorldBankObservation, ...]
    raw_pages: tuple[bytes, ...]
    fetched_at: datetime


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("value")
    if value is None:
        return None
    return str(value).strip() or None


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _period_bounds(label: str) -> tuple[date | None, date | None]:
    annual = re.fullmatch(r"(\d{4})", label)
    if annual:
        year = int(annual.group(1))
        return date(year, 1, 1), date(year, 12, 31)

    quarterly = re.fullmatch(r"(\d{4})[Qq]([1-4])", label)
    if quarterly:
        year, quarter = int(quarterly.group(1)), int(quarterly.group(2))
        month = (quarter - 1) * 3 + 1
        last_month = month + 2
        return date(year, month, 1), date(year, last_month, monthrange(year, last_month)[1])

    monthly = re.fullmatch(r"(\d{4})M?(0[1-9]|1[0-2])", label, re.IGNORECASE)
    if monthly:
        year, month = int(monthly.group(1)), int(monthly.group(2))
        return date(year, month, 1), date(year, month, monthrange(year, month)[1])

    return None, None


def parse_world_bank_page(payload: Any) -> tuple[dict[str, int], list[WorldBankObservation]]:
    """Parse one JSON v2 page, preserving null values and provider status flags."""
    if (
        not isinstance(payload, list)
        or len(payload) != 2
        or not isinstance(payload[0], dict)
    ):
        raise SourceFetchError("World Bank API response has an unknown JSON structure")

    meta_raw, records = payload
    if meta_raw.get("message"):
        raise SourceFetchError("World Bank API returned an error message")
    if records is None:
        records = []
    if not isinstance(records, list):
        raise SourceFetchError("World Bank API observation page is not a list")

    pagination = {
        "page": _as_int(meta_raw.get("page"), 1),
        "pages": _as_int(meta_raw.get("pages"), 1),
        "per_page": _as_int(meta_raw.get("per_page"), DEFAULT_PER_PAGE),
        "total": _as_int(meta_raw.get("total"), len(records)),
    }
    observations: list[WorldBankObservation] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        indicator = record.get("indicator") or {}
        country = record.get("country") or {}
        if not isinstance(indicator, dict) or not isinstance(country, dict):
            continue
        indicator_code = _as_text(indicator.get("id"))
        period_label = _as_text(record.get("date"))
        if not indicator_code or not period_label:
            continue
        period_start, period_end = _period_bounds(period_label)
        observations.append(
            WorldBankObservation(
                country_code=_as_text(country.get("id")),
                country_iso3=_as_text(record.get("countryiso3code")),
                country_name=_as_text(country.get("value")),
                indicator_code=indicator_code,
                indicator_name=_as_text(indicator.get("value")),
                period_label=period_label,
                period_start=period_start,
                period_end=period_end,
                value=_as_decimal(record.get("value")),
                unit=_as_text(record.get("unit")),
                observation_status=_as_text(record.get("obs_status")),
                decimal_places=(
                    _as_int(record.get("decimal"))
                    if record.get("decimal") is not None
                    else None
                ),
                footnote=_as_text(record.get("footnote")),
            )
        )
    return pagination, observations


class WorldBankIndicatorsClient:
    """Fetch paginated World Bank v2 observations over a fixed, DNS-pinned host."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        per_page: int = DEFAULT_PER_PAGE,
        max_pages: int = 100,
        max_records: int = 100_000,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_total_response_bytes: int = 50 * 1024 * 1024,
    ) -> None:
        if not 1 <= per_page <= DEFAULT_PER_PAGE:
            raise ValueError("per_page must be between 1 and 1000")
        if (
            max_pages < 1
            or max_records < 1
            or max_response_bytes < 1
            or max_total_response_bytes < 1
        ):
            raise ValueError("World Bank safety limits must be positive")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._per_page = per_page
        self._max_pages = max_pages
        self._max_records = max_records
        self._max_response_bytes = max_response_bytes
        self._max_total_response_bytes = max_total_response_bytes

    @staticmethod
    def _validate_selectors(country: str, indicators: str, date_range: str | None) -> None:
        if not re.fullmatch(r"[A-Za-z0-9]+(?:;[A-Za-z0-9]+)*", country):
            raise ValueError("country selector contains invalid characters")
        codes = indicators.split(";")
        if (
            not 1 <= len(codes) <= 60
            or any(not re.fullmatch(r"[A-Za-z0-9_.]+", code) for code in codes)
        ):
            raise ValueError("indicator selector must contain 1 to 60 valid codes")
        period = r"\d{4}(?:[Qq][1-4]|M(?:0[1-9]|1[0-2])|(?:0[1-9]|1[0-2]))?"
        if date_range and not re.fullmatch(rf"{period}(?::{period})?", date_range):
            raise ValueError("date range must use annual, quarterly or monthly periods")

    async def fetch_indicator(
        self,
        *,
        country: str = "all",
        indicators: str,
        date_range: str | None = None,
    ) -> WorldBankResult:
        self._validate_selectors(country, indicators, date_range)
        encoded_country = quote(country, safe=";")
        encoded_indicators = quote(indicators, safe=";._")
        url = (
            f"{WORLD_BANK_BASE_URL}/country/{encoded_country}"
            f"/indicator/{encoded_indicators}"
        )

        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(WORLD_BANK_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "World Bank API host failed public DNS validation",
                        retryable=False,
                    ) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(30.0, connect=5.0),
                )
                owns_request_client = True
            if request_client is None:
                request_client = httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(30.0, connect=5.0),
                )
                owns_request_client = True

            observations: list[WorldBankObservation] = []
            raw_pages: list[bytes] = []
            pagination = {"page": 1, "pages": 1, "per_page": self._per_page, "total": 0}
            provider_metadata: dict[str, Any] = {}
            total_bytes = 0
            fetched_at = datetime.now(UTC)

            for page in range(1, self._max_pages + 1):
                params = {
                    "format": "json",
                    "per_page": self._per_page,
                    "page": page,
                    "footnote": "y",
                    "ctrycode": "y",
                }
                if date_range:
                    params["date"] = date_range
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
                            "World Bank API redirects are disabled",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    try:
                        response.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        raise SourceFetchError(
                            f"World Bank API returned HTTP {response.status_code}",
                            status_code=response.status_code,
                            retryable=response.status_code in {408, 425, 429}
                            or response.status_code >= 500,
                        ) from exc
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > self._max_response_bytes:
                            raise SourceFetchError(
                                "World Bank page exceeds the configured byte limit",
                                status_code=response.status_code,
                                retryable=False,
                            )
                        body.extend(chunk)
                total_bytes += len(body)
                if total_bytes > self._max_total_response_bytes:
                    raise SourceFetchError(
                        "World Bank extraction exceeds the total byte limit",
                        retryable=False,
                    )
                try:
                    payload = json.loads(body)
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise SourceFetchError(
                        "World Bank API response is not valid JSON",
                        retryable=False,
                    ) from exc
                page_meta, page_observations = parse_world_bank_page(payload)
                if page == 1:
                    pagination = page_meta
                    provider_metadata = {
                        key: value
                        for key, value in payload[0].items()
                        if key not in {"page", "pages", "per_page", "total"}
                    }
                    if pagination["total"] > self._max_records:
                        raise SourceFetchError(
                            "World Bank extraction exceeds the configured record limit",
                            retryable=False,
                        )
                    if pagination["pages"] > self._max_pages:
                        raise SourceFetchError(
                            "World Bank extraction exceeds the configured page limit",
                            retryable=False,
                        )
                elif page_meta["pages"] != pagination["pages"]:
                    raise SourceFetchError(
                        "World Bank pagination changed during extraction",
                        retryable=True,
                    )
                observations.extend(page_observations)
                raw_pages.append(bytes(body))
                if page >= pagination["pages"]:
                    break
            else:
                raise SourceFetchError(
                    "World Bank extraction did not complete within the page limit",
                    retryable=False,
                )
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("World Bank API request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        return WorldBankResult(
            country_selector=country,
            indicator_codes=tuple(indicators.split(";")),
            pagination=pagination,
            provider_metadata=provider_metadata,
            observations=tuple(observations),
            raw_pages=tuple(raw_pages),
            fetched_at=fetched_at,
        )
