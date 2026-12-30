"""FRED API v2 release observations client with cursor pagination."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from satori.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satori.ingestion.models import SourceFetchError

FRED_HOST = "api.stlouisfed.org"
FRED_RELEASE_OBSERVATIONS_URL = (
    "https://api.stlouisfed.org/fred/v2/release/observations"
)
MAX_PAGE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_PAGE_OBSERVATIONS = 100_000


@dataclass(frozen=True, slots=True)
class FREDObservation:
    date: date
    value: Decimal | None


@dataclass(frozen=True, slots=True)
class FREDSeries:
    series_id: str
    title: str
    frequency: str
    units: str
    seasonal_adjustment: str
    last_updated: str | None
    copyright_id: str | None
    notes: str | None
    observations: tuple[FREDObservation, ...]


@dataclass(frozen=True, slots=True)
class FREDReleaseResult:
    release_id: int
    release_name: str
    release_url: str | None
    sources: tuple[dict[str, str], ...]
    series: tuple[FREDSeries, ...]
    raw_pages: tuple[bytes, ...]
    fetched_at: datetime

    @property
    def raw_payload(self) -> bytes:
        return b"\n".join(self.raw_pages)


def _parse_page(payload: bytes) -> dict[str, Any]:
    try:
        data = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SourceFetchError("FRED API v2 response is not valid JSON") from exc
    if not isinstance(data, dict):
        raise SourceFetchError("FRED API v2 response must be a JSON object")
    if not isinstance(data.get("release"), dict):
        raise SourceFetchError("FRED API v2 response has no release metadata")
    if not isinstance(data.get("series"), list):
        raise SourceFetchError("FRED API v2 response has no series collection")
    return data


def _parse_observation(raw: dict[str, Any]) -> FREDObservation:
    raw_date = raw.get("date")
    if not isinstance(raw_date, str):
        raise SourceFetchError("FRED observation has no date")
    try:
        observation_date = date.fromisoformat(raw_date)
    except ValueError as exc:
        raise SourceFetchError("FRED observation date is invalid") from exc
    raw_value = raw.get("value")
    if raw_value in (None, "", "."):
        value = None
    else:
        try:
            value = Decimal(str(raw_value))
        except (InvalidOperation, ValueError) as exc:
            raise SourceFetchError("FRED observation value is not numeric") from exc
        if not value.is_finite():
            raise SourceFetchError("FRED observation value must be finite")
    return FREDObservation(date=observation_date, value=value)


def parse_fred_release_page(payload: bytes) -> tuple[dict[str, Any], list[FREDSeries]]:
    data = _parse_page(payload)
    release = data["release"]
    release_id = release.get("release_id")
    if not isinstance(release_id, int) or release_id < 1:
        raise SourceFetchError("FRED release identifier is invalid")
    sources = release.get("sources") or []
    if not isinstance(sources, list):
        raise SourceFetchError("FRED release sources must be an array")

    series_list: list[FREDSeries] = []
    for raw_series in data["series"]:
        if not isinstance(raw_series, dict):
            raise SourceFetchError("FRED series entry must be an object")
        series_id = raw_series.get("series_id")
        if not isinstance(series_id, str) or not re.fullmatch(r"[A-Za-z0-9_]+", series_id):
            raise SourceFetchError("FRED series identifier is invalid")
        raw_observations = raw_series.get("observations")
        if not isinstance(raw_observations, list):
            raise SourceFetchError("FRED series observations must be an array")
        observations = tuple(
            _parse_observation(item)
            for item in raw_observations
            if isinstance(item, dict)
        )
        if len(observations) != len(raw_observations):
            raise SourceFetchError("FRED observation entry must be an object")
        series_list.append(
            FREDSeries(
                series_id=series_id,
                title=str(raw_series.get("title") or series_id),
                frequency=str(raw_series.get("frequency") or "Unknown"),
                units=str(raw_series.get("units") or "Unknown"),
                seasonal_adjustment=str(
                    raw_series.get("seasonal_adjustment") or "Unknown"
                ),
                last_updated=(
                    str(raw_series["last_updated"])
                    if raw_series.get("last_updated")
                    else None
                ),
                copyright_id=(
                    str(raw_series["copyright_id"])
                    if raw_series.get("copyright_id")
                    else None
                ),
                notes=str(raw_series.get("notes") or "") or None,
                observations=observations,
            )
        )

    return (
        {
            "release_id": release_id,
            "release_name": str(release.get("name") or f"FRED release {release_id}"),
            "release_url": release.get("url"),
            "sources": [
                {
                    key: str(value)
                    for key, value in source.items()
                    if key in {"name", "url", "notes"} and value is not None
                }
                for source in sources
                if isinstance(source, dict)
            ],
            "has_more": data.get("has_more") is True or data.get("has_more") == "true",
            "next_cursor": data.get("next_cursor"),
        },
        series_list,
    )


class FREDClient:
    """Fetch all observations in an FRED release using API v2 Bearer auth."""

    def __init__(
        self,
        api_token: str | None,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_page_bytes: int = MAX_PAGE_BYTES,
        max_total_bytes: int = MAX_TOTAL_BYTES,
        max_pages: int = 100,
        max_observations: int = 2_000_000,
    ) -> None:
        if api_token is not None and not re.fullmatch(r"[A-Za-z0-9]{32}", api_token):
            raise ValueError("FRED API v2 token must be 32 lowercase alphanumeric characters")
        if min(max_page_bytes, max_total_bytes, max_pages, max_observations) < 1:
            raise ValueError("FRED safety limits must be positive")
        self._api_token = api_token
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_page_bytes = max_page_bytes
        self._max_total_bytes = max_total_bytes
        self._max_pages = max_pages
        self._max_observations = max_observations

    async def fetch_release(self, release_id: int) -> FREDReleaseResult:
        if not isinstance(release_id, int) or release_id < 1:
            raise ValueError("FRED release_id must be a positive integer")
        if not self._api_token:
            raise ValueError("SATORY_FRED_API_TOKEN is required for FRED API v2")

        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(FRED_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "FRED API host failed public DNS validation",
                        retryable=False,
                    ) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(90.0, connect=5.0),
                )
                owns_request_client = True
            if request_client is None:
                request_client = httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(90.0, connect=5.0),
                )
                owns_request_client = True

            cursor: str | None = None
            seen_cursors: set[str] = set()
            raw_pages: list[bytes] = []
            series_map: dict[str, dict[str, Any]] = {}
            release_metadata: dict[str, Any] | None = None
            total_bytes = 0
            total_observations = 0
            fetched_at = None

            for _page_number in range(self._max_pages):
                params: dict[str, str | int] = {
                    "release_id": release_id,
                    "format": "json",
                    "limit": MAX_PAGE_OBSERVATIONS,
                }
                if cursor:
                    params["next_cursor"] = cursor

                async with request_client.stream(
                    "GET",
                    FRED_RELEASE_OBSERVATIONS_URL,
                    params=params,
                    headers={
                        "Authorization": f"Bearer {self._api_token}",
                        "Accept": "application/json",
                        "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                    },
                    follow_redirects=False,
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise SourceFetchError(
                            "FRED API redirects are disabled",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    try:
                        response.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        raise SourceFetchError(
                            f"FRED API returned HTTP {response.status_code}",
                            status_code=response.status_code,
                            retryable=response.status_code in {408, 425, 429}
                            or response.status_code >= 500,
                        ) from exc
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > self._max_page_bytes:
                            raise SourceFetchError(
                                "FRED page exceeds the configured byte limit",
                                status_code=response.status_code,
                                retryable=False,
                            )
                        body.extend(chunk)

                total_bytes += len(body)
                if total_bytes > self._max_total_bytes:
                    raise SourceFetchError(
                        "FRED release exceeds the configured total byte limit",
                        retryable=False,
                    )
                page_payload = bytes(body)
                page_metadata, page_series = parse_fred_release_page(page_payload)
                if page_metadata["release_id"] != release_id:
                    raise SourceFetchError("FRED response release ID does not match request")
                if release_metadata is None:
                    release_metadata = page_metadata
                raw_pages.append(page_payload)

                for series in page_series:
                    entry = series_map.setdefault(
                        series.series_id,
                        {
                            "metadata": series,
                            "observations": {},
                        },
                    )
                    entry["metadata"] = series
                    for observation in series.observations:
                        previous = entry["observations"].get(observation.date)
                        if previous is not None:
                            if previous != observation:
                                raise SourceFetchError(
                                    "FRED pagination returned conflicting duplicate observations"
                                )
                            continue
                        entry["observations"][observation.date] = observation
                        total_observations += 1
                        if total_observations > self._max_observations:
                            raise SourceFetchError(
                                "FRED release exceeds the configured observation limit",
                                retryable=False,
                            )

                if not page_metadata["has_more"]:
                    break
                next_cursor = page_metadata["next_cursor"]
                if not isinstance(next_cursor, str) or not next_cursor:
                    raise SourceFetchError("FRED pagination cursor is missing")
                if next_cursor in seen_cursors or next_cursor == cursor:
                    raise SourceFetchError("FRED pagination cursor repeated")
                seen_cursors.add(next_cursor)
                cursor = next_cursor
            else:
                raise SourceFetchError(
                    "FRED release exceeds the configured page limit",
                    retryable=False,
                )
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("FRED API request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        if release_metadata is None:
            raise SourceFetchError("FRED API returned no release page")
        fetched_at = datetime.now(UTC)
        series_results = tuple(
            FREDSeries(
                series_id=entry["metadata"].series_id,
                title=entry["metadata"].title,
                frequency=entry["metadata"].frequency,
                units=entry["metadata"].units,
                seasonal_adjustment=entry["metadata"].seasonal_adjustment,
                last_updated=entry["metadata"].last_updated,
                copyright_id=entry["metadata"].copyright_id,
                notes=entry["metadata"].notes,
                observations=tuple(
                    entry["observations"][observation_date]
                    for observation_date in sorted(entry["observations"])
                ),
            )
            for entry in sorted(series_map.values(), key=lambda item: item["metadata"].series_id)
        )
        return FREDReleaseResult(
            release_id=release_id,
            release_name=release_metadata["release_name"],
            release_url=release_metadata.get("release_url"),
            sources=tuple(release_metadata["sources"]),
            series=series_results,
            raw_pages=tuple(raw_pages),
            fetched_at=fetched_at,
        )
