"""IMF SDMX 3.0 data API client (separate from SDMX Central structure registry)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import SourceFetchError

IMF_DATA_HOST = "api.imf.org"
IMF_DATA_BASE_URL = "https://api.imf.org/external/sdmx/3.0"
MAX_RESPONSE_BYTES = 50 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class IMFDataResult:
    agency: str
    dataflow_id: str
    series_key: str
    provider_metadata: dict[str, Any]
    data_message: dict[str, Any]
    raw_payload: bytes
    fetched_at: datetime


def _validate_selector(value: str, pattern: str, label: str) -> None:
    if not re.fullmatch(pattern, value):
        raise ValueError(f"Invalid IMF SDMX {label}")


def _period_order(value: str) -> tuple[int, int, int]:
    """Return a chronological key for standard SDMX annual/monthly/quarterly/daily periods."""
    from datetime import date

    if re.fullmatch(r"\\d{4}", value):
        return int(value), 1, 1
    annual = re.fullmatch(r"(\\d{4})-A[1-9]\\d*", value)
    if annual:
        return int(annual.group(1)), 1, 1
    quarter = re.fullmatch(r"(\\d{4})-Q([1-4])", value)
    if quarter:
        return int(quarter.group(1)), (int(quarter.group(2)) - 1) * 3 + 1, 1
    monthly = re.fullmatch(r"(\\d{4})-M(0[1-9]|1[0-2]|[1-9])", value)
    if monthly:
        return int(monthly.group(1)), int(monthly.group(2)), 1
    iso_month = re.fullmatch(r"(\\d{4})-(0[1-9]|1[0-2])", value)
    if iso_month:
        return int(iso_month.group(1)), int(iso_month.group(2)), 1
    daily = re.fullmatch(r"(\\d{4})-(\\d{2})-(\\d{2})", value)
    if daily:
        parsed = date(int(daily.group(1)), int(daily.group(2)), int(daily.group(3)))
        return parsed.year, parsed.month, parsed.day
    raise ValueError("Invalid IMF SDMX period")



def parse_imf_data_message(
    payload: bytes,
    *,
    agency: str,
    dataflow_id: str,
    series_key: str,
) -> IMFDataResult:
    try:
        message = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceFetchError("IMF SDMX data response is not valid JSON") from exc
    if not isinstance(message, dict):
        raise SourceFetchError("IMF SDMX data response must be a JSON object")
    data = message.get("data")
    if not isinstance(data, dict):
        raise SourceFetchError("IMF SDMX data response has no data object")
    datasets = data.get("dataSets")
    structures = data.get("structures")
    if not isinstance(datasets, list) or not datasets:
        raise SourceFetchError("IMF SDMX response contains no data sets")
    if not isinstance(structures, list) or not structures:
        raise SourceFetchError("IMF SDMX response contains no structures")
    if any(not isinstance(item, dict) for item in datasets + structures):
        raise SourceFetchError("IMF SDMX data sets or structures have an invalid shape")
    metadata = message.get("meta")
    if not isinstance(metadata, dict):
        metadata = {}
    return IMFDataResult(
        agency=agency,
        dataflow_id=dataflow_id,
        series_key=series_key,
        provider_metadata=metadata,
        data_message=message,
        raw_payload=payload,
        fetched_at=datetime.now(UTC),
    )


class IMFDataClient:
    """Fetch IMF Data Portal observations from its SDMX 3.0 data API."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("IMF data response limit must be positive")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes

    async def fetch_data(
        self,
        agency: str,
        dataflow_id: str,
        *,
        series_key: str,
        start_period: str | None = None,
        end_period: str | None = None,
        attributes: str = "dsd",
        dimension_at_observation: str = "TIME_PERIOD",
    ) -> IMFDataResult:
        _validate_selector(agency, r"[A-Za-z0-9_.-]+", "agency")
        _validate_selector(dataflow_id, r"[A-Za-z0-9_.-]+", "dataflow identifier")
        _validate_selector(series_key, r"[A-Za-z0-9_.+*-]+", "series key")
        if attributes not in {"none", "obs", "series", "dataset", "dsd", "all"}:
            raise ValueError("Invalid IMF SDMX attributes selector")
        _validate_selector(
            dimension_at_observation,
            r"[A-Za-z0-9_.-]+",
            "dimension-at-observation selector",
        )
        for period in (start_period, end_period):
            if period is not None:
                _period_order(period)
        if (
            start_period
            and end_period
            and _period_order(start_period) > _period_order(end_period)
        ):
            raise ValueError("IMF start period must not exceed end period")

        url = (
            f"{IMF_DATA_BASE_URL}/data/dataflow/{quote(agency, safe='')}/"
            f"{quote(dataflow_id, safe='')}/+/{quote(series_key, safe='.+*-')}"
        )
        params = {
            "dimensionAtObservation": dimension_at_observation,
            "attributes": attributes,
        }
        if start_period or end_period:
            lower = f"ge:{start_period}" if start_period else None
            upper = f"le:{end_period}" if end_period else None
            params["c[TIME_PERIOD]"] = "+".join(item for item in (lower, upper) if item)

        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(IMF_DATA_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "IMF data API host failed public DNS validation",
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
                        "IMF data API redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"IMF data API returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=response.status_code in {408, 425, 429}
                        or response.status_code >= 500,
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "IMF data response exceeds the configured byte limit",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    body.extend(chunk)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("IMF data API request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        return parse_imf_data_message(
            bytes(body),
            agency=agency,
            dataflow_id=dataflow_id,
            series_key=series_key,
        )
